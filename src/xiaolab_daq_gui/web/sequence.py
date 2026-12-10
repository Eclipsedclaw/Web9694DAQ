"""Run sequences (as in Vx27webDAQ, after WaveDump2's settings scripts): runs taken one after the other without
anyone at the page.

    repeat   N runs of the configuration, each of T seconds
    scan     one setting over a list of values, each value for R runs of T seconds:
             threshold   every read-out channel's threshold (of one board, or of every board), in ADC counts from
                         the channel's baseline in the direction of its pulses (as testdaq.conf has them)
             pulse_pre, pulse_post, trig_pre, trig_post   that global setting
Each run is an ordinary run of a copy of the configuration with the step's change (the configuration being edited
stays as it is); its note gets "sequence ID: run k of N · the change" after the note, and its run.json a "sequence"
entry. The simulator setting is the one the sequence started with. The next run starts a few seconds after one
ends; when testDAQ is still running then (the run before is closing its boards) it waits and tries again for up to
BUSY_WAIT_S. A run that fails stops the sequence (unless asked not to); Stop on the Run page stops the run and the
sequence, Stop after this run lets the run going finish. No other run starts while a sequence goes. The sequence is
kept in the state folder; after a server restart it is marked interrupted, not resumed.
"""

from __future__ import annotations

import json
import math
import time

from xiaolab_daq_gui.core.daqconfig import GLOBAL_SPECS, ConfigError, DaqConfig, check_config
from xiaolab_daq_gui.web.runs import RunError, TestdaqBusy
from xiaolab_daq_gui.web.settings import write_atomic

PAUSE_S = 3.0               # between two runs
BUSY_RETRY_S = 5.0          # a run that finds testDAQ still running is tried again this often ...
BUSY_WAIT_S = 120.0         # ... for this long, then the sequence stops
MAX_STEPS = 1000
MAX_VALUES = 200
GLOBAL_TARGETS = ("pulse_pre", "pulse_post", "trig_pre", "trig_post")
TARGETS = ("threshold",) + GLOBAL_TARGETS


def _values(raw) -> list[int]:
    """The values of a scan: whole numbers, as a list or as text with commas."""
    if isinstance(raw, str):
        raw = raw.replace(";", ",").split(",")
    if not isinstance(raw, list):
        raise ValueError("values: a list, or text with commas")
    out = []
    for x in raw:
        if isinstance(x, bool) or not isinstance(x, (str, int, float)):
            raise ValueError("values: whole numbers, one per step")
        x = str(x).strip()
        if not x:
            continue
        try:
            v = float(x)
        except ValueError:
            raise ValueError(f"values: {x[:20]} is not a number") from None
        if not math.isfinite(v) or v != int(v):
            raise ValueError(f"values: {x[:20]} is not a whole number")
        out.append(int(v))
    if not out:
        raise ValueError("give at least one value")
    if len(out) > MAX_VALUES:
        raise ValueError(f"at most {MAX_VALUES} values")
    return out


def _whole(spec: dict, key: str, default: int = 0) -> int:
    """spec[key] as a whole number (absent: default); any other type is refused."""
    v = spec.get(key)
    if v is None or v == "":
        return default
    if isinstance(v, bool) or not isinstance(v, (int, float, str)):
        raise ValueError(f"{key} must be a whole number")
    try:
        x = float(v)
    except ValueError:
        raise ValueError(f"{key} must be a whole number") from None
    if not math.isfinite(x) or x != int(x):
        raise ValueError(f"{key} must be a whole number")
    return int(x)


class SequenceManager:
    def __init__(self, station):
        self.station = station
        self.seq: dict | None = None
        self._cfgs: list[DaqConfig] = []
        self._next_at: float | None = None          # time.monotonic() of the next run's start (L18)
        self._waiting_since: float | None = None
        self._load()

    # ---- the steps ----
    @staticmethod
    def clean(spec: dict) -> dict:
        """The sequence as asked for, checked and with only what it needs (that is what is kept and shown)."""
        if not isinstance(spec, dict):
            raise ValueError("a sequence is a JSON object")
        kind = spec.get("kind")
        duration = _whole(spec, "duration_s")
        lo, hi = GLOBAL_SPECS["daqruntime"].lo, GLOBAL_SPECS["daqruntime"].hi
        if not lo <= duration <= hi:
            raise ValueError(f"each run of a sequence needs a run time from {lo} to {hi} s")
        stop = spec.get("stop_on_failure", True)
        if not isinstance(stop, bool):
            raise ValueError("stop_on_failure is true or false")
        out = {"kind": kind, "duration_s": duration, "stop_on_failure": stop}
        if kind == "repeat":
            n = _whole(spec, "count")
            if not 1 <= n <= MAX_STEPS:
                raise ValueError(f"from 1 to {MAX_STEPS} runs")
            out["count"] = n
        elif kind == "scan":
            target = spec.get("target")
            if target not in TARGETS:
                raise ValueError(f"the scan changes one of {', '.join(TARGETS)}")
            per = _whole(spec, "runs_per_value", 1)
            values = _values(spec.get("values"))
            if not 1 <= per <= 100 or len(values) * per > MAX_STEPS:
                raise ValueError(f"from 1 to 100 runs per value, at most {MAX_STEPS} runs in all")
            board = spec.get("board")
            board = None if board in (None, "", "all") or target != "threshold" else _whole(spec, "board")
            out.update(target=target, values=values, runs_per_value=per, board=board)
        else:
            raise ValueError("the kind of sequence is repeat or scan")
        return out

    def plan(self, spec: dict) -> tuple[list[str], list[DaqConfig], list[dict]]:
        """Label, configuration and step (the label's parts, for the page's languages) of every run of a sequence
        (spec: cleaned); the configurations are copies of the one being edited."""
        st = self.station
        base = st.cfg.copy()
        base.global_config.daqruntime = spec["duration_s"]
        steps: list[tuple[DaqConfig, list[tuple[str, dict]]]] = []    # each distinct configuration, and its runs
        if spec["kind"] == "repeat":
            n = spec["count"]
            steps = [(base, [(f"repeat {k + 1} of {n}", {"repeat": k + 1, "of": n}) for k in range(n)])]
        else:
            target, per, board, values = spec["target"], spec["runs_per_value"], spec["board"], spec["values"]
            if target == "threshold":
                boards = [b for b in base.boards if board is None or b.brdID == board]
                if not boards:
                    raise ValueError(f"there is no board with brdID {board} in the configuration")
                where = "every board" if board is None else f"brdID {board}"
            for v in values:
                cfg = base.copy()
                if target == "threshold":
                    for b in [x for x in cfg.boards if board is None or x.brdID == board]:
                        for c in b.enabled_channels():      # the channels not read out keep theirs
                            b.thresholds[c] = v
                    label = f"threshold = {v} on {where}"
                else:
                    setattr(cfg.global_config, target, v)
                    label = f"{target} = {v}"
                part = {"target": target, "value": v, "board": board if target == "threshold" else None}
                steps.append((cfg, [(label + (f" ({r + 1} of {per})" if per > 1 else ""),
                                     {**part, **({"r": r + 1, "per": per} if per > 1 else {})}) for r in range(per)]))
        labels, cfgs, parts = [], [], []
        for cfg, runs in steps:             # each distinct configuration is checked once, not once per run
            bad = [p for p in check_config(cfg, check_paths=not st.settings.use_simulator, base=st.cfg_base())
                   if p.level == "error"]
            if bad:
                raise ConfigError(f"run {len(labels) + 1} ({runs[0][0]}): {bad[0].where}: {bad[0].message}")
            labels += [name for name, _ in runs]
            parts += [part for _, part in runs]
            cfgs += [cfg] * len(runs)       # the runs of one value share it: RunManager.start copies it
        return labels, cfgs, parts

    # ---- going ----
    def start(self, user: str, spec: dict) -> dict:
        st = self.station
        if self.running():
            raise RunError("a sequence is going already")
        if st.runs.active is not None:
            raise RunError("a run is going: let it end first")
        spec = self.clean(spec)
        labels, cfgs, parts = self.plan(spec)
        s = st.settings
        self.seq = {"id": time.strftime("%Y%m%d_%H%M%S"), "by": user or "?", "started": time.time(), "spec": spec,
                    "labels": labels, "steps": parts, "index": 0, "state": "running", "runs": [], "message": "",
                    "simulator": s.use_simulator, "simulator_options": s.simulator_options}
        self._cfgs = cfgs
        st.activity(user, "started a run sequence", f"{len(labels)} runs: {labels[0]} …")
        self._start_step()
        if not self.running():              # its first run did not start: say why
            raise RunError(self.seq["state"])
        return self.view()

    def _start_step(self) -> None:
        s = self.seq
        k, n = s["index"], len(s["labels"])
        suffix = f"sequence {s['id']}: run {k + 1} of {n} · {s['labels'][k]}"
        info = {"id": s["id"], "run": k + 1, "of": n, "step": s["labels"][k]}
        try:
            run_dir = self.station.runs.start(s["by"], cfg=self._cfgs[k], note_suffix=suffix, extra={"sequence": info},
                                              simulator=s.get("simulator"), simulator_options=s.get("simulator_options"),
                                              from_sequence=True)
        except TestdaqBusy as err:          # the run before is still closing its boards: wait and try again
            if self._waiting_since is None:
                self._waiting_since = time.monotonic()
            if s["runs"] and time.monotonic() - self._waiting_since < BUSY_WAIT_S:
                s["message"] = f"waiting: {err}"
                self._next_at = time.monotonic() + BUSY_RETRY_S
                self._save()
                self.publish()
                return
            self._end(f"stopped: run {k + 1} could not start ({err})")
            return
        except Exception as err:        # any reason (L11: a quote typo in the simulator options left it "running")
            self._end(f"stopped: run {k + 1} could not start ({err})")
            return
        self._waiting_since = None
        s["message"] = ""
        s["runs"].append({"index": k, "label": s["labels"][k], "run_dir": run_dir, "phase": "running"})
        self._save()
        self.publish()

    def run_ended(self, run_dir: str, phase: str) -> None:
        """RunManager calls this when a run ends; only the sequence's own run counts."""
        s = self.seq
        if not self.running() or not s["runs"] or s["runs"][-1]["run_dir"] != run_dir \
                or s["runs"][-1]["phase"] != "running":
            return
        s["runs"][-1]["phase"] = phase
        if phase != "finished" and s["spec"].get("stop_on_failure", True):
            self._end(f"stopped: run {s['index'] + 1} failed")
            return
        s["index"] += 1
        if s["index"] >= len(s["labels"]):
            self._end("finished")
            return
        self._next_at = time.monotonic() + PAUSE_S
        self._save()
        self.publish()

    async def tick(self) -> None:
        if self._next_at is not None and time.monotonic() >= self._next_at and self.station.runs.active is None:
            self._next_at = None
            if self.running():
                self._start_step()

    def stop(self, user: str, now: bool = False) -> None:
        """Stop after this run (now: the run going is stopped too)."""
        if not self.running():
            raise RunError("no sequence is going")
        self._end(f"stopped by {user or '?'}")
        if now and self.station.runs.active is not None:
            self.station.runs.stop(user)

    def abort(self, state: str) -> None:
        """Something went wrong in the server: the sequence ends (the run going, if any, goes on)."""
        if self.running():
            self._end(state)

    def _end(self, state: str) -> None:
        self.seq["state"] = state
        self.seq["ended"] = time.time()
        self.seq["message"] = ""
        self._waiting_since = None
        self._next_at = None
        self.station.activity(self.seq["by"], "run sequence", state)
        self._save()
        self.publish()

    def running(self) -> bool:
        return bool(self.seq and self.seq.get("state") == "running")

    # ---- for the page, and over a restart ----
    def view(self) -> dict | None:
        if not self.seq:
            return None
        s = self.seq
        wait = None if self._next_at is None else max(0.0, self._next_at - time.monotonic())
        return {**s, "count": len(s["labels"]), "next_at": None if wait is None else time.time() + wait,
                "now": time.time()}

    def publish(self) -> None:
        self.station.publish({"type": "sequence", "sequence": self.view()})

    def _file(self):
        return self.station.state_dir / "sequence.json"

    def _save(self) -> None:
        try:
            write_atomic(str(self._file()), json.dumps(self.seq))
        except OSError:
            pass

    def _load(self) -> None:
        try:
            with open(self._file(), encoding="utf-8") as f:
                self.seq = json.load(f)
        except (OSError, ValueError):
            self.seq = None
            return
        if not isinstance(self.seq, dict) or not isinstance(self.seq.get("labels"), list):
            self.seq = None
            return
        if self.seq.get("state") == "running":     # the server stopped during the sequence
            self.seq["state"] = "interrupted: the server restarted"
            self._save()
