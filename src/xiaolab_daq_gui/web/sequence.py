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
BUSY_WAIT_S, and so it does START_TRIES times after a file-system error (1.11). A run whose raw data folder lacks the
room for it waits, looking again every ROOM_RETRY_S, until there is room (1.6; the first run, started by a person, is
refused instead). A run that fails stops the sequence (unless asked not to); Stop on the Run page stops the run and the
sequence, Stop after this run lets the run going finish. No other run starts while a sequence goes.

The sequence is kept in the state folder, with the configuration its runs are copies of and the computer's boot ID.
After a server restart (an install, a crash) it goes on by itself (the user's choice in card D7Q6): the run going is
followed to its end by the new server, then the next run starts as planned. Not after a restart of the computer (the
boot ID changed, or is not known): the setup may be off then, and the sequence ends as interrupted (1.1).
"""

from __future__ import annotations

import json
import math
import os
import time

from xiaolab_daq_gui import __version__
from xiaolab_daq_gui.core.daqconfig import (GLOBAL_SPECS, ConfigError, DaqConfig, check_config, config_from_text,
                                            config_to_text, raw_folder)
from xiaolab_daq_gui.core.system import disk_free
from xiaolab_daq_gui.web.runs import NO_DATA, NotConfirmed, RunError, TestdaqBusy
from xiaolab_daq_gui.web.settings import write_atomic

PAUSE_S = 3.0               # between two runs
BUSY_RETRY_S = 5.0          # a run that finds testDAQ still running is tried again this often ...
BUSY_WAIT_S = 120.0         # ... for this long, then the sequence stops
START_TRIES = 4             # a run that cannot start for a file-system error is tried again this often ...
START_RETRY_S = 30.0        # ... this long apart (2 minutes in all, as for a busy testDAQ), then the sequence stops
# room a run of a sequence needs in its raw data folder before it starts (1.6): testDAQ does not check its writes, and
# a run on a full disk loses the rest of its data. SPACE_KEEP is always left (the other programs on that disk, the
# conversions; a few minutes of a fast run), and the next run is taken to write what the one before it wrote, plus
# 20 % (the runs of a sequence are alike; a higher rate, a scan's lower threshold). Without that room the run waits,
# looked at again every ROOM_RETRY_S (the cleanup every 6 hours frees about 1 TB: an ended sequence would lose the night)
SPACE_KEEP = 10e9
SPACE_GROWTH = 1.2
ROOM_RETRY_S = 60.0
MAX_STEPS = 1000
MAX_VALUES = 200
GLOBAL_TARGETS = ("pulse_pre", "pulse_post", "trig_pre", "trig_post")
TARGETS = ("threshold",) + GLOBAL_TARGETS
BOOT_ID = "/proc/sys/kernel/random/boot_id"     # new at every start of the computer
RESUMED_KEPT = 100          # "resumed after a server restart" lines kept in a sequence's record
NOT_SHOWN = ("config", "boot_id")               # kept for a restart, not sent to the pages


def boot_id() -> str | None:
    """This start of the computer (the kernel's boot ID); None when it cannot be read."""
    try:
        with open(BOOT_ID, encoding="ascii") as f:
            return f.read().strip() or None
    except (OSError, ValueError):
        return None


def passing(err: Exception) -> bool:
    """A start error that a moment later may be gone (1.11, C12): the file system (a network folder or the disk away
    for a moment), or a raw data folder that is missing or not writable now (seen by the configuration check; the
    sequence's configurations passed it at its start, so the folder changed since)."""
    return isinstance(err, OSError) or (isinstance(err, RunError) and "global.rawdataFileDir: " in str(err))


def _size(path) -> int:
    try:
        return os.path.getsize(path)
    except (OSError, TypeError):
        return 0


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
    if isinstance(v, int):          # any size (its range is checked by the caller): float() of one too large for a
        return v                    # float raised OverflowError, a bare 500 (O3; server.py whole() since v1.0.118)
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
        self._tries = 0                             # of the run that could not start for a file-system error (1.11)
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

    def base(self, spec: dict) -> DaqConfig:
        """The configuration every run of a sequence (spec: cleaned) is a copy of: the one being edited, with the
        sequence's run time."""
        base = self.station.cfg.copy()
        base.global_config.daqruntime = spec["duration_s"]
        g = base.global_config          # a relative raw data folder counts from the file loaded now, at the start: it
        g.rawdataFileDir = raw_folder(g.rawdataFileDir, self.station.cfg_base())   # counted anew at every run (B8)
        return base

    def plan(self, spec: dict, base: DaqConfig | None = None,
             check: bool = True) -> tuple[list[str], list[DaqConfig], list[dict]]:
        """Label, configuration and step (the label's parts, for the page's languages) of every run of a sequence
        (spec: cleaned); the configurations are copies of base (default: the one being edited; after a server
        restart the sequence's own, 1.1). check: refuse a configuration with errors."""
        st = self.station
        base = self.base(spec) if base is None else base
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
                   if p.level == "error"] if check else []
            if bad:
                raise ConfigError(f"run {len(labels) + 1} ({runs[0][0]}): {bad[0].where}: {bad[0].message}")
            labels += [name for name, _ in runs]
            parts += [part for _, part in runs]
            cfgs += [cfg] * len(runs)       # the runs of one value share it: RunManager.start copies it
        return labels, cfgs, parts

    # ---- going ----
    def start(self, user: str, spec: dict, display_only_ok: bool = False) -> dict:
        """display_only_ok: the page asked whether runs that keep no data are meant (K1); asked once for all of them."""
        st = self.station
        if self.running():
            raise RunError("a sequence is going already")
        if st.runs.active is not None:
            raise RunError("a run is going: let it end first")
        spec = self.clean(spec)
        base = self.base(spec)
        labels, cfgs, parts = self.plan(spec, base)
        s = st.settings
        if not base.global_config.writeRawFile and not s.use_simulator and not display_only_ok:
            raise NotConfirmed(NO_DATA.format(what="the runs of this sequence would keep no data, they would only be "
                                                   "shown live"))
        self.seq = {"id": time.strftime("%Y%m%d_%H%M%S"), "by": user or "?", "started": time.time(), "spec": spec,
                    "labels": labels, "steps": parts, "index": 0, "state": "running", "runs": [], "message": "",
                    "simulator": s.use_simulator, "simulator_options": s.simulator_options,
                    # for a server restart (1.1): the start of the computer it runs in, and the configuration its runs
                    # are copies of (a new server reads the configuration file again, which may differ)
                    "boot_id": boot_id(), "config": config_to_text(base, origin=f"XIAOLAB DAQ v{__version__}")}
        self._cfgs = cfgs
        st.activity(user, "started a run sequence", f"{len(labels)} runs: {labels[0]} …")
        self._start_step(asked=True)
        if not self.running():              # its first run did not start: say why
            raise RunError(self.seq["state"])
        return self.view()

    def _start_step(self, asked: bool = False) -> None:
        """asked: the first run, started by a person (told at once when it cannot start; the others wait for room)."""
        s = self.seq
        k, n = s["index"], len(s["labels"])
        short = self._short_of_room(k)
        if short and asked:                 # not started: the person is told why (1.6)
            self._end(f"stopped: run {k + 1} not started: {short}")
            return
        if short:                           # waits for room, still running, and says why (1.6, the senior)
            if not str(s.get("message") or "").startswith("no room: "):
                self.station.activity(s["by"], "run sequence", f"run {k + 1} waits for room: {short}")
            s["message"] = f"no room: {short}; looking again every {ROOM_RETRY_S:g} s"
            self._next_at = time.monotonic() + ROOM_RETRY_S
            self._save()
            self.publish()
            return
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
            if s["runs"] and passing(err) and self._tries < START_TRIES:      # may be gone in a moment (1.11)
                self._tries += 1
                s["message"] = f"retrying {self._tries} of {START_TRIES} in {START_RETRY_S:.0f} s: {err}"
                self._next_at = time.monotonic() + START_RETRY_S
                self.station.activity(s["by"], "run sequence", f"run {k + 1} could not start ({err}): trying again in "
                                      f"{START_RETRY_S:.0f} s ({self._tries} of {START_TRIES})")
                self._save()
                self.publish()
                return
            self._end(f"stopped: run {k + 1} could not start ({err})")
            return
        self._waiting_since = None
        self._tries = 0
        s["message"] = ""
        s["runs"].append({"index": k, "label": s["labels"][k], "run_dir": run_dir, "phase": "running"})
        self._save()
        self.publish()

    def _short_of_room(self, k: int) -> str | None:
        """Why run k may not start yet: its raw data folder has less free space than SPACE_KEEP plus SPACE_GROWTH
        times what the run before wrote (1.6); None when it may. Not asked for the simulator (its data stay in the run
        folder), a run without the .dat file, or a folder whose free space is not known (its start says what is
        wrong)."""
        s = self.seq
        g = self._cfgs[k].global_config
        if s.get("simulator") or not g.writeRawFile:
            return None
        folder = raw_folder(g.rawdataFileDir, self.station.cfg_base())     # as RunManager.start takes it
        free = disk_free(folder)
        before = s["runs"][-1].get("bytes") if s["runs"] else None
        need = SPACE_KEEP + SPACE_GROWTH * (before if isinstance(before, (int, float)) else 0)
        if free is None or free >= need:
            return None
        return f"{free / 1e9:.1f} GB free in {folder}, {need / 1e9:.1f} GB needed"

    def run_ended(self, run_dir: str, phase: str) -> None:
        """RunManager calls this when a run ends; only the sequence's own run counts. A sequence stopped meanwhile (Stop
        after this run) keeps how its last run ended, and starts no other (C5: it stayed "running" in the record)."""
        s = self.seq
        if not s or not s["runs"] or s["runs"][-1]["run_dir"] != run_dir or s["runs"][-1]["phase"] != "running":
            return
        s["runs"][-1]["phase"] = phase
        last = self.station.runs.last or {}
        if last.get("run_dir") == run_dir:  # what it wrote: the room the next run needs (1.6)
            s["runs"][-1]["bytes"] = sum(_size(f.get("path")) for f in last.get("data_files") or [])
        if not self.running():
            self._save()
            self.publish()
            return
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
        self._tries = 0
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
        return {**{k: v for k, v in s.items() if k not in NOT_SHOWN}, "count": len(s["labels"]),
                "next_at": None if wait is None else time.time() + wait, "now": time.time()}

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
        # a sequence found "running": the server stopped during it; resume() decides, once the run going is found

    def resume(self) -> None:
        """After a server restart (Station.start, once the run going was found again): a sequence that was going
        goes on by itself (1.1, F1/C1; the user's choice in card D7Q6). The run it waits for is followed to its end by
        the new server, then the next run starts as planned; a run that ended while no server ran is taken from its
        record. Not after a restart of the computer (the setup may be off then), nor when that is not known (a
        sequence of v1.0.41): then the sequence ends as interrupted, with an end time and an activity line (before,
        it was marked interrupted without either, and the page never showed it). Nothing in the record can stop
        the server from starting."""
        if not self.running():
            try:                            # (S9) stopped "after this run": how that run ended, if no server follows it
                self._stopped_run_end()
            except Exception:               # an odd record: nothing in it stops the server from starting
                pass
            return
        try:
            self._resume()
        except Exception as err:            # an odd record: said, and the sequence ends
            self._end(f"interrupted: the server restarted, and the sequence could not go on ({err!r})"[:300])

    def _resume(self) -> None:
        s, runs = self.seq, self.station.runs
        then, now = s.get("boot_id"), boot_id()
        if not then or not now:
            self._end("interrupted: the server restarted, and it is not known whether the computer restarted")
            return
        if then != now:
            self._end("interrupted: the computer restarted")
            return
        base, _ = config_from_text(s["config"])     # the configuration of its runs, not the file read at this start
        self._cfgs = self.plan(s["spec"], base, check=False)[1]
        if len(self._cfgs) != len(s["labels"]) or not 0 <= s["index"] < len(s["labels"]):
            raise ValueError("the sequence's record does not match its plan")
        text = f"resumed after a server restart at {time.strftime('%Y-%m-%d %H:%M:%S')}"
        before = s.get("resumed") if isinstance(s.get("resumed"), list) else []
        s["resumed"] = [str(x) for x in before][-(RESUMED_KEPT - 1):] + [text]
        self.station.activity("server", "run sequence", text)
        a, last = runs.active, (s["runs"][-1] if s["runs"] else None)
        info = a.extra.get("sequence") if a is not None else None
        info = info if isinstance(info, dict) else {}
        if info.get("id") == s["id"] and (last is None or last["run_dir"] != a.run_dir):
            # its next run had started, but the server stopped before the sequence's record said so: that run is its
            # run (a run of the sequence's started without it would be the next one), not started a second time
            if info.get("run") != s["index"] + 1:
                raise ValueError(f"the run going ({a.run_dir}) is not the sequence's next run")
            s["runs"].append({"index": s["index"], "label": s["labels"][s["index"]], "run_dir": a.run_dir,
                              "phase": "running"})
        elif last is not None and last["phase"] == "running" and (a is None or a.run_dir != last["run_dir"]):
            # the run it waits for is not followed: it ended while no server ran, and its record was written then
            phase = self._recorded_phase(last["run_dir"])
            if phase is None:
                self._end(f"interrupted: run {s['index'] + 1} could not be followed after the server restarted")
                return
            self.run_ended(last["run_dir"], phase)        # the next run, or the end of the sequence (saved there)
            return
        elif last is None or last["phase"] != "running":  # between two runs: the next one starts as planned
            self._next_at = time.monotonic() + PAUSE_S
        self._save()

    def _stopped_run_end(self) -> None:
        """A sequence stopped "after this run" keeps how that run ended (C5). When the server after a restart does not
        follow that run (it ended while no server ran, and has its run.json), its end comes from that record, as for a
        sequence that goes on (S9: it stayed "running" in the sequence's record). A run followed ends in run_ended."""
        s, a = self.seq, self.station.runs.active
        last = s["runs"][-1] if s and s.get("runs") else None
        if last and last.get("phase") == "running" and (a is None or a.run_dir != last.get("run_dir")):
            phase = self._recorded_phase(last["run_dir"])
            if phase is not None:
                self.run_ended(last["run_dir"], phase)

    @staticmethod
    def _recorded_phase(run_dir: str) -> str | None:
        """How a run ended, from its run.json; None when it has none (or not one that says)."""
        try:
            with open(os.path.join(run_dir, "run.json"), encoding="utf-8") as f:
                phase = json.load(f).get("phase")
        except (OSError, ValueError, AttributeError):
            return None
        return phase if phase in ("finished", "failed") else None
