"""The run: testDAQ (or the simulator), started by an operator and followed by everyone on the page.

testDAQ runs apart from the server (web/wrapper.py, in a session of its own) and prints into the run's
testdaq.log; the server follows that log the way `tail -f` does, and the .dat file the way the live view
always did. So a run goes on when the server stops or restarts: a new server finds it through
current_run.json and the wrapper's pid and exit files, reads the log and the data again from the start,
and carries on.

Every run gets its own folder in the save folder: testdaq.conf (the exact configuration, with the note),
testdaq.log (everything testDAQ printed), testdaq.pid / testdaq.exit (the wrapper's), and at the end run.json.
Next to every data file NAME.dat goes NAME.conf: the same configuration with the note and what is known of the
run, so that the settings stay with the data wherever they are copied (it is written when testDAQ opens the
file, again when the run's note is edited on the Run page, and at the end of the run).

The note of the run going and the note of the next runs are two notes (D1Q11, v1.0.40): the Configuration page's
note is for the runs started from now on; the run going keeps the note it started with until someone edits it on
the Run page. run.json keeps both the note at the start and every edit (when, who, the new note); NAME.conf has the
note as it is now and a line per edit; the run folder's testdaq.conf keeps the note at the start.

A run without the .dat file (writeRawFile = 0) is shown live all the same: testDAQ writes its parts into a folder
of the server's own (state folder/display_only/RUN), the live view reads them, each part is deleted once read (at
most DISPLAY_PARTS wait on the disk) and the folder when the run ends. Nothing of the data is kept. While no server
runs, the wrapper deletes the parts testDAQ has finished (C14); a server that comes back says which it could not read.
"""

from __future__ import annotations

import asyncio
import bisect
import codecs
import contextlib
import json
import math
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time
from collections import deque
from dataclasses import asdict, dataclass, field, replace

import numpy as np

from xiaolab_daq_gui import __version__
from xiaolab_daq_gui.core.daqconfig import (CHANNELS, SHELL_UNSAFE, ConfigError, DaqConfig, Problem, check_config,
                                             clean_note, load_config, new_run_folder, next_run_number, raw_folder,
                                             save_config)
from xiaolab_daq_gui.core.livestats import LiveStats
from xiaolab_daq_gui.core.rawstream import (RawFollower, StreamError, newest_in_tail, read_samples,
                                            read_samples_many)
from xiaolab_daq_gui.core.system import disk_free, running_programs
from xiaolab_daq_gui.core.testdaq_output import OutputParser, is_error_line
from xiaolab_daq_gui.web.files import (TTT_NS, channel_view, combined_view, reference_lines, sample_histogram, side_conf,
                                      spectrum_db, stats_view)
from xiaolab_daq_gui.web.settings import PROJECT, own_folders, write_atomic
from xiaolab_daq_gui.web.wrapper import DISPLAY_FOLDER, own_display_dir

KILL_AFTER_S = 15           # Kill is offered when testDAQ has not ended this long after Stop
OVERDUE_STOP_S = 120        # testDAQ still running this long after its run time (it hangs): the server sends Stop ...
OVERDUE_KILL_S = 300        # ... and Kill this long after a Stop it did not end with; the run is failed (1.12)
WATCHDOG = "server"         # who sent them, for the page and run.json
LOG_LINES = 20000           # the newest lines of testDAQ's output that a page gets when it opens
UNKNOWN_EXIT = -1000        # the wrapper ended without writing testDAQ's exit code
NO_DATA = '"Write the .dat file" is off: {what}; send display_only_ok: true to start it all the same'


def _span(s: float) -> str:
    return f"{s / 60:g} min" if s >= 60 else f"{s:g} s"


class RunError(RuntimeError):
    """A run cannot be started, stopped or killed now (the message says why)."""


class TestdaqBusy(RunError):
    """A testDAQ that this server did not start is running (a run sequence waits for it to end)."""


class NotConfirmed(RunError):
    """A start that keeps no data ("Write the .dat file" off, not the simulator) without the request saying that this
    was asked (display_only_ok): on 12-28 a sequence started so, and for minutes nobody saw that it recorded nothing
    (K1)."""


class NoteChanged(RunError):
    """A note edit for a run that is no longer the run going (what = "run"), or made on a note that someone else changed
    meanwhile (what = "note"): nothing is saved (1.10)."""

    def __init__(self, what: str, message: str):
        super().__init__(message)
        self.what = what


@dataclass
class Active:
    run_dir: str
    cfg: DaqConfig
    command: list[str]
    started: float
    started_by: str
    simulator: bool
    wrapper_pid: int
    parser: OutputParser
    stats: LiveStats
    proc: subprocess.Popen | None = None        # None after a server restart: the run is not our child
    log_file: object = None
    decoder: object = field(default_factory=lambda: codecs.getincrementaldecoder("utf-8")("replace"))
    partial: str = ""
    followers: list = field(default_factory=list)
    latest: dict = field(default_factory=dict)  # chid -> (record with samples, trigger number)
    recent: dict = field(default_factory=dict)  # chid -> deque of (data file, record header): the combined view
    bandwidth: list = field(default_factory=list)       # [run time s, MB/s]
    stop_sent_at: float | None = None
    stopped_by: str = ""
    killed_by: str = ""
    reattached: bool = False
    last_poll: float = 0.0
    problems: list = field(default_factory=list)
    note: str = ""                                      # the note of this run (it may be edited while it goes)
    note_at_start: str = ""                             # the note it started with (D1Q11)
    note_edits: list = field(default_factory=list)      # each edit on the Run page: {"at", "by", "note"}
    side_confs: list = field(default_factory=list)      # the data files that have their NAME.conf
    note_suffix: str = ""                               # a run of a sequence: the line after the note
    extra: dict = field(default_factory=dict)           # a run of a sequence: {"sequence": ...} for run.json
    display_dir: str = ""                               # a run without the .dat file: where testDAQ's parts go
    display_gone: list = field(default_factory=list)    # its parts deleted so far
    display_cleaned: int = 0                            # how many of them the combined view has forgotten
    complete: bool = True                               # at the end: the live view read all of the data (v1.0.35)
    bytes_read: int = 0                                 # at the end: the bytes of the data files it read,
    bytes_in_files: int = 0                             # of the bytes in them
    clock: tuple | None = None                          # (time, ttt) of the newest data file's first triggers: the
                                                        # trigger times on the clock, for the data's age (v1.0.39)
    running_at: float | None = None                     # when testDAQ said its boards run: its run time from then
    overdue: str = ""                                   # what the server did as it ran on past its run time (1.12)
    ending: bool = False                                # testDAQ has ended; its last data are read (C10)
    t0: float | None = None                             # the clock time of trigger time 0, at the latest: the
    newest_ttt: dict = field(default_factory=dict)      # smallest (time read - trigger time) of the newest records
                                                        # read so far, and each reader's newest trigger time (v1.0.42)

    def path(self, name: str) -> str:
        return os.path.join(self.run_dir, name)


def pid_runs(pid: int | None, marker: str = "") -> bool:
    """True if process pid exists and its command line contains marker (a pid can be reused)."""
    if not pid:
        return False
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            cmdline = f.read().replace(b"\0", b" ").decode(errors="replace")
    except OSError:
        return False
    return marker in cmdline


RECENT_PER_CHANNEL = 512      # record headers kept per channel for the combined view
LIVE_WINDOW_S = 1.0           # the live plot's means, FFT and histograms: the newest second of the board's data (v1.0.39)
TAIL_BYTES = 16 << 20         # the live plot of the newest records: the newest bytes of the data file testDAQ writes,
TAIL_EVERY_S = 0.5            # read when a page asks for it, at most this often (v1.0.42)
CLOCK_SLACK_S = 60.0          # a trigger time that puts trigger time 0 earlier than this before the run's start is
TTT_BACK_S = 10.0             # damaged; one this much before the newest: the boards began counting again
HIST_RECORDS = 512            # records of a channel in such a histogram, at most (the newest)
AGG_SAMPLES = 1 << 18         # samples of a channel in such a mean or spectrum, at most (long records: fewer records)
HIST_SAMPLES = 1 << 20        # and in such a histogram
DATA_NAME_TIME = re.compile(r"_(\d{8}_\d{6})\.dat$")     # testDAQ's data file names end with the time they were opened
RUN_FOLDER = re.compile(r"^\d{8}_\d{6}")      # a run folder's name: the date and time of its start
CHUNK = 5000                  # records counted between two looks at the server's other work (L3)
PART_BYTES = 2 << 30          # testDAQ's RAWFILESIZELIMIT: a new part after 2 GiB
DISPLAY_PARTS = 2             # such parts on the disk at most: the one testDAQ writes and the one being read
KEEP_SAMPLES = 4_000_000      # samples kept in memory when such a run ends, for the combined view of its end


def _near(times: list[int], ttt: int, window: int) -> int | None:
    """Index of the time in the sorted list nearest to ttt, if not more than window away."""
    if not times:
        return None
    j = bisect.bisect_left(times, ttt)
    best = None
    for k in (j - 1, j):
        if 0 <= k < len(times) and abs(times[k] - ttt) <= window and (best is None or abs(times[k] - ttt) < abs(times[best] - ttt)):
            best = k
    return best


def cards_of(cfg: DaqConfig) -> list[dict]:
    """The cards of a run's configuration, for the page (P1, P3: it took them from the configuration being edited,
    which may differ from the run's: other cards, another order)."""
    return [{"index": i, "brdID": b.brdID, "IP": b.IP, "channelenable": b.channelenable,
             "pulsePolarity": b.pulsePolarity, "thresholds": list(b.thresholds)} for i, b in enumerate(cfg.boards)]


def opened_time(path: str) -> float:
    """When testDAQ opened a data file, from the time in its name (to the second, so + 0.5 s); else now."""
    m = DATA_NAME_TIME.search(path)
    if m:
        try:
            return time.mktime(time.strptime(m.group(1), "%Y%m%d_%H%M%S")) + 0.5
        except (ValueError, OverflowError):
            pass
    return time.time()


def data_age(clock: tuple | None, ttt: int | None, now: float) -> float | None:
    """Seconds from a trigger to now (v1.0.39), the trigger times put on the clock by the newest data file: when
    testDAQ opened it, and its earliest first trigger (testDAQ writes the data within a second of the trigger,
    run00302-3 of 2026-12-24); None without them."""
    if clock is None or ttt is None:
        return None
    wall, ttt0 = clock
    return round(max(0.0, now - wall - (int(ttt) - int(ttt0)) * TTT_NS * 1e-9), 1)


def note_clock(a: Active, read_at: float, ttt: int, source: str = "reader") -> None:
    """Puts the trigger times on the clock by the records read (v1.0.42): a trigger that is in the file at read_at
    came at read_at or before, so trigger time 0 came at read_at - ttt or before; the smallest of these is kept. An
    age is then counted from when testDAQ had a trigger in the file at the soonest: it is never below 0, does not
    jump at a new file, and needs no time of the log (before, the time the server read the line of the new file,
    which came after its first triggers: too young, often 0.0). The few ms from the board to the file are not in it.
    `source` is the reader: "reader" (the counters' reader, which can be far behind, e.g. from file 0 again after a
    server restart) or "tail" (the end of the file). Each is compared only with its own newest trigger time: one
    behind the other is no new clock (the older records give later estimates, which min() leaves out)."""
    est = read_at - int(ttt) * TTT_NS * 1e-9
    if est < a.started - CLOCK_SLACK_S:
        return                              # no trigger of this run is that late: a damaged record
    last = a.newest_ttt.get(source, 0)
    if last and int(ttt) < last - TTT_BACK_S * 1e9 / TTT_NS:
        a.t0 = None                         # this reader's boards counted from 0 again: a new clock for every reader
        a.newest_ttt = {}
    a.newest_ttt[source] = max(a.newest_ttt.get(source, 0), int(ttt))
    if a.t0 is None or est < a.t0:
        a.t0 = est


def run_clock(a: Active | None) -> tuple | None:
    """The clock for data_age: (t0, 0) once records were read, before that the newest data file's (v1.0.39)."""
    if a is None:
        return None
    return (a.t0, 0) if a.t0 is not None else a.clock


def newest_within(entries: list, most: int, samples: int) -> list:
    """The first (newest) of entries (path, record): at most `most`, and at most `samples` samples in all (one at
    least), so that a second of long records costs the server no more than one of short records (v1.0.39)."""
    out, total = [], 0
    for e in entries[:most]:
        if out and total + e[1].nsamps > samples:
            break
        out.append(e)
        total += e[1].nsamps
    return out


def live_settings(cfg: DaqConfig, run_dir: str | None) -> dict:
    """What the live plot's records are compared with: the configuration of the run they come from."""
    return {"source": "live", "run_dir": run_dir, "run": os.path.basename(run_dir) if run_dir else None,
            "expected": cfg.window_samples, "trigmode": cfg.global_config.trigmode}


def _nan_none(x):
    return None if x is None or (isinstance(x, float) and math.isnan(x)) else x


def run_note(note: str, suffix: str) -> str:
    """The note of a run: the note, and for a run of a sequence the sequence's line after it."""
    if not suffix:
        return note
    return f"{note.rstrip()}\n{suffix}" if note.strip() else suffix


def note_without_suffix(note: str, suffix: str) -> str:
    """The part of a run's note that can be edited: the note without the sequence's line (run_note's inverse)."""
    if suffix and note == suffix:
        return ""
    return note[:-len(suffix) - 1] if suffix and note.endswith("\n" + suffix) else note


NOTE_EDITS_MAX = 100        # edits of one run's note


def remove_folder(path: str) -> str:
    """Deletes a folder of files: each file (a link itself, never what it points to), then the folder. Returns why
    it could not, else ""."""
    try:
        with os.scandir(path) as entries:
            for entry in entries:
                if not entry.is_dir(follow_symlinks=False):
                    with contextlib.suppress(FileNotFoundError):
                        os.unlink(entry.path)
        os.rmdir(path)
    except FileNotFoundError:
        return ""
    except OSError as err:
        return f"could not delete {path}: {err.strerror or err}"
    return ""


def drop_old_parts(folder: str) -> None:
    """Deletes the parts in folder but the newest, which testDAQ writes: those of a run without the .dat file that no
    server follows (2.4). No one reads them, and the live view, which would have deleted them, is not there."""
    with contextlib.suppress(OSError):
        with os.scandir(folder) as entries:
            parts = sorted((e.stat(follow_symlinks=False).st_mtime_ns, e.name, e.path) for e in entries
                           if e.name.endswith(".dat") and e.is_file(follow_symlinks=False))
        for _, _, path in parts[:-1]:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(path)


class RunManager:
    def __init__(self, station):
        self.station = station
        self.active: Active | None = None
        self.last: dict | None = None               # the snapshot of the run that ended last
        self.last_latest: dict = {}                 # and its newest waveforms
        self.last_recent: dict = {}                 # and its newest record headers (the combined view)
        self.last_cfg: DaqConfig | None = None
        self.lines: deque = deque(maxlen=LOG_LINES)  # [number, text, error]
        self.line_no = 0
        self.live_seq = 0                           # goes up with every new waveform
        self._tail: dict = {}                       # the newest records read from the end of the data file (v1.0.42)
        self._tail_lock: asyncio.Lock | None = None
        self.stats_seq = 0
        self._sent_stats_seq = -1
        self._last_publish = 0.0
        self._last_stats: dict | None = None
        self.unfollowed: dict | None = None         # the run of the server before, when it could not be followed (2.4)
        self._unfollowed_checked = 0.0

    # ---- before a run ----
    def preview(self, cfg: DaqConfig | None = None, simulator: bool | None = None) -> dict:
        """What the Start question shows, and why a start would be refused (cfg, simulator: a run of a sequence's)."""
        st = self.station
        s = st.settings
        cfg = cfg or st.cfg
        sim = s.use_simulator if simulator is None else simulator
        problems = check_config(cfg, check_paths=not sim, base=st.cfg_base())
        g = cfg.global_config
        raw = raw_folder(g.rawdataFileDir, st.cfg_base())
        if s.run_folders and g.writeRawFile and not sim and os.path.isdir(raw) and next_run_number(raw) == 0 \
                and next_run_number(os.path.dirname(raw)) > 0:   # e.g. still raw/ after its runs were moved up
            problems.append(Problem("error", "global.rawdataFileDir", f"{raw} holds no run, but the folder above it "
                                    f"does: the run numbers would start again at 0; take {os.path.dirname(raw)} as the "
                                    "raw data folder"))
        free = disk_free(raw) if g.writeRawFile and not sim and os.path.isdir(raw) else None
        need = cfg.bytes_per_trigger() * 1.3 * g.daqruntime if g.trigmode == 3 else None
        if not g.writeRawFile and not sim:      # shown only: testDAQ's parts go to the state folder, two at most
            room, want = disk_free(str(st.state_dir)), min(need or math.inf, (DISPLAY_PARTS + 1) * PART_BYTES)
            if room is not None and room < want:
                problems.append(Problem("error", "global.writeRawFile", f"the live view needs up to {want / 1e6:,.0f} MB "
                                        f"for testDAQ's parts in {st.state_dir}, and {room / 1e6:,.0f} MB are free"))
            if SHELL_UNSAFE.search(str(st.state_dir)):
                problems.append(Problem("error", "global.writeRawFile", f"the server's state folder {st.state_dir} has a "
                                        "character the shell would read: a run without the .dat file cannot be shown"))
        seq = getattr(st, "sequence", None)
        return {"errors": [asdict(p) for p in problems if p.level == "error"],
                "warnings": [asdict(p) for p in problems if p.level == "warning"],
                "others": [] if sim else [{"pid": p, "command": c} for p, c in running_programs(("testDAQ",))],
                "busy": self.active is not None, "simulator": sim, "runtime": g.daqruntime,
                "boards": len(cfg.boards), "runs_folder": s.runs_folder(),
                "raw_folder": None if sim or not g.writeRawFile else (
                    os.path.join(raw, f"run{next_run_number(raw):05d}", "dat") if s.run_folders and os.path.isdir(raw)
                    else raw), "display_only": not g.writeRawFile,
                "free_bytes": free, "need_bytes": need, "converting": st.converter.left(),
                "sequence": bool(seq and seq.running())}

    def start(self, user: str, note: str | None = None, cfg: DaqConfig | None = None, note_suffix: str = "",
              extra: dict | None = None, simulator: bool | None = None, simulator_options: str | None = None,
              from_sequence: bool = False, display_only_ok: bool = False) -> str:
        """Start a run; note: the note for it (and for the next runs), as edited in the Start question.
        A run sequence passes its run's configuration, the line for the note, its entry for run.json and the
        simulator setting the sequence started with (its start asked about the .dat file for all its runs).
        display_only_ok: the page asked whether a run that keeps no data is meant (K1)."""
        st, s = self.station, self.station.settings
        p = self.preview(cfg, simulator)
        if p["sequence"] and not from_sequence:
            raise RunError("a run sequence is going: stop it first (Stop, or Stop after this run)")
        if p["busy"]:
            raise RunError("a run is going already")
        if p["errors"]:
            raise RunError("the configuration has errors: " + "; ".join(f"{e['where']}: {e['message']}"
                                                                         for e in p["errors"]))
        if p["others"]:
            raise TestdaqBusy("testDAQ is running already (pid " + ", ".join(str(o["pid"]) for o in p["others"]) + ")")
        sim = p["simulator"]
        if p["display_only"] and not sim and not (display_only_ok or from_sequence):
            raise NotConfirmed(NO_DATA.format(what="this run would keep no data, it would only be shown live"))
        options = s.simulator_options if simulator_options is None else simulator_options
        if not sim and not os.access(s.testdaq, os.X_OK):
            raise RunError(f"testDAQ not found or not executable: {s.testdaq}")
        if note is not None:
            st.set_note(note, user)
        cfg = (cfg or st.cfg).copy()
        note_text = run_note(st.run_note, note_suffix)
        base = os.path.join(s.runs_folder(), time.strftime("%Y%m%d_%H%M%S") + ("_simulator" if sim else ""))
        run_dir, n = base, 1
        while os.path.exists(run_dir):
            run_dir, n = f"{base}_{n}", n + 1
        own_folders(run_dir, exist_ok=False)    # the run's own folder, its logs in it: no group write (D2)
        made, proc = [], None       # the folders this start makes: gone again if it fails before testDAQ runs (C16)
        try:
            display_dir, run_number = "", None
            if not cfg.global_config.writeRawFile:  # shown only: the parts go to a folder of the server's, deleted once read
                display_dir = os.path.join(st.state_dir, DISPLAY_FOLDER, os.path.basename(run_dir))
                os.makedirs(display_dir, mode=0o700, exist_ok=True)
                made.append(display_dir)
                cfg.global_config.rawdataFileDir, cfg.global_config.writeRawFile = display_dir, 1
            elif sim:                   # fake data stay in the run folder, never in a real raw data folder
                cfg.global_config.rawdataFileDir, cfg.global_config.writeRawFile = os.path.join(run_dir, "raw"), 1
                os.makedirs(cfg.global_config.rawdataFileDir)
                made.append(cfg.global_config.rawdataFileDir)
            else:                       # testDAQ runs in the run folder: it gets the folder as the page shows it (C9)
                cfg.global_config.rawdataFileDir = raw_folder(cfg.global_config.rawdataFileDir, st.cfg_base())
                if s.run_folders:       # a folder of its own: <raw data folder>/runNNNNN/dat, testDAQ told the number
                    run_number, cfg.global_config.rawdataFileDir = new_run_folder(cfg.global_config.rawdataFileDir)
                    made += [os.path.dirname(cfg.global_config.rawdataFileDir), cfg.global_config.rawdataFileDir]
            conf = os.path.join(run_dir, "testdaq.conf")
            header = [f"run folder {run_dir}", f"started by {user} at {time.strftime('%Y-%m-%d %H:%M:%S')}"]
            if display_dir:
                header.append(f"without the .dat file: testDAQ writes it to {display_dir} for the live view, which deletes it")
            save_config(cfg, conf, note=note_text, origin=f"XIAOLAB DAQ v{__version__}", header=header,
                        run_number=run_number)
            if sim:
                daq = [sys.executable, "-m", "xiaolab_daq_gui.testing.fake_testdaq", "-c", conf]
                daq += shlex.split(options)
            else:
                daq = [s.testdaq, "-c", conf]
                if shutil.which("stdbuf"):          # line by line into the log, so the page sees every line at once
                    daq = ["stdbuf", "-oL", "-eL"] + daq
            cmd = [sys.executable, "-m", "xiaolab_daq_gui.web.wrapper", "--pid-file", os.path.join(run_dir, "testdaq.pid"),
                   "--exit-file", os.path.join(run_dir, "testdaq.exit")]
            if display_dir:             # the wrapper deletes its finished parts while no server runs (C14)
                cmd += ["--state-dir", str(st.state_dir), "--display-dir", display_dir]
            cmd += ["--"] + daq
            env = dict(os.environ, PYTHONPATH=str(PROJECT / "src"), PYTHONUNBUFFERED="1", OMP_NUM_THREADS="1",
                       OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS="1")
            with open(os.path.join(run_dir, "testdaq.log"), "w", encoding="utf-8") as log:
                log.write("$ " + " ".join(shlex.quote(c) for c in daq) + "\n")
                log.flush()
                proc = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, cwd=run_dir,
                                        env=env, start_new_session=True)
        except BaseException:
            if proc is None:                # testDAQ runs (an error at closing the log): nothing of it is removed
                self._unmake(run_dir, made)
            raise
        self._begin(Active(run_dir, cfg, daq, time.time(), user, sim, proc.pid, OutputParser(cfg),
                           LiveStats(cfg), proc=proc, note=note_text, note_at_start=note_text, note_suffix=note_suffix,
                           extra=dict(extra or {}),
                           display_dir=display_dir))
        self._write_current(self.active)    # testDAQ runs already: not written, it is a problem of the run (2.5)
        st.activity(user, "started a run", run_dir + (f" ({note_suffix})" if note_suffix else "")
                    + (" (shown live, nothing kept)" if display_dir else ""))
        return run_dir

    @staticmethod
    def _unmake(run_dir: str, made: list) -> None:
        """A start that failed before testDAQ ran (a full disk, a program that cannot start): the run folder, the files
        the start wrote in it and the folders it made go again, so that no empty run folder stays behind and the next
        run gets the same run number (C16: it took the next one). Only empty folders are removed."""
        for name in ("testdaq.conf", "testdaq.log"):
            with contextlib.suppress(OSError):
                os.remove(os.path.join(run_dir, name))
        for path in made[::-1] + [run_dir]:
            with contextlib.suppress(OSError):
                os.rmdir(path)

    def _begin(self, a: Active) -> None:
        self.active = a
        self.lines.clear()
        self.line_no = 0
        self.live_seq += 1
        self.stats_seq += 1
        a.log_file = open(a.path("testdaq.log"), "rb")
        self.station.publish({"type": "log_reset"})
        self.publish_state()

    def _current_file(self) -> str:
        return str(self.station.state_dir / "current_run.json")

    def _write_current(self, a: Active, lost: str = "a server restarted during this run could not follow it") -> None:
        """current_run.json, what a restarted server follows. It is written once Start, Stop or a note edit has done its
        work, so a record that cannot be written (a full state disk) is a problem of the run, saying what a restart
        would lose (lost), never an error of theirs (2.5, C8: Start answered 500 for a run that was going, and Stop
        for a stop that had been sent)."""
        try:
            write_atomic(self._current_file(), json.dumps({"run_dir": a.run_dir, "wrapper_pid": a.wrapper_pid,
                                                           "started": a.started, "started_by": a.started_by,
                                                           "simulator": a.simulator, "command": a.command,
                                                           "note": a.note, "note_at_start": a.note_at_start,
                                                           "note_edits": a.note_edits,
                                                           "note_suffix": a.note_suffix, "extra": a.extra,
                                                           "stop_sent_at": a.stop_sent_at, "stopped_by": a.stopped_by,
                                                           "display_dir": a.display_dir, "running_at": a.running_at,
                                                           "overdue": a.overdue}))
        except OSError as err:
            problem = f"could not write {self._current_file()} ({err.strerror or err}): {lost}"
            if problem not in a.problems:
                a.problems.append(problem)

    # ---- the configuration next to the data ----
    def _write_side_conf(self, a: Active, data_path: str, end: str = "") -> None:
        """NAME.conf next to the data file: the run's configuration, the note, and what is known of the run."""
        name = os.path.basename(data_path)
        header = [f"the settings of {name} (and of its .root file), kept next to the data",
                  f"run folder {a.run_dir}",
                  f"started by {a.started_by} at {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(a.started))}"
                  + (" (simulator)" if a.simulator else "")]
        if end:
            header.append(end)
        if a.note_edits:                    # the note below is the edited one: what it was, and who changed it when
            header.append("the note at the start: " + (a.note_at_start.replace("\n", " · ") or "(none)"))
            header += [f"note edited {e['at']} by {e['by']}" for e in a.note_edits]
        path = side_conf(data_path)
        try:
            save_config(a.cfg, path, note=a.note, header=header, origin=f"XIAOLAB DAQ v{__version__}")
        except OSError as err:
            problem = f"could not write {path}: {err}"
            if problem not in a.problems:
                a.problems.append(problem)
            return
        if data_path not in a.side_confs:
            a.side_confs.append(data_path)

    def edit_note(self, user: str, note: str, run_dir: str | None = None, base: str | None = None) -> str:
        """The note of the run going, edited on the Run page (D1Q11): this run takes it (a run of a sequence keeps
        its sequence line after it), its NAME.conf files follow, and the edit is kept (run.json, NAME.conf). The
        note of the next runs (the Configuration page's) stays as it is. Returns the run's note.
        run_dir, base: the run the edit is for, and the note (without the sequence's line) it started from. An edit
        for a run that has ended, or made on a note someone else changed meanwhile, is refused (NoteChanged): one saved
        after the next run of a sequence had begun went into that run, and two operators overwrote each other (1.10, C2)."""
        a = self.active
        if run_dir is not None and (a is None or a.run_dir != run_dir):
            raise NoteChanged("run", "the run changed: the run this note was for has ended"
                              + (f"; {os.path.basename(a.run_dir)} is going now" if a else ""))
        a = self._need_active()
        text = run_note(clean_note(note), a.note_suffix)
        if text == a.note:
            return a.note
        if base is not None and clean_note(base) != note_without_suffix(a.note, a.note_suffix):
            raise NoteChanged("note", "the note changed meanwhile: someone else edited the note of this run; yours was "
                                      "not saved")
        if len(a.note_edits) >= NOTE_EDITS_MAX:
            raise RunError(f"the note of this run was edited {NOTE_EDITS_MAX} times already")
        a.note = text
        a.note_edits.append({"at": time.strftime("%Y-%m-%d %H:%M:%S"), "by": user, "note": text})
        for data_path in list(a.side_confs):
            self._write_side_conf(a, data_path)
        self._write_current(a, "a server restarted during this run would not have this note")
        self.station.activity(user, "edited the note of the run going", a.run_dir)
        self.publish_state()
        return a.note

    # ---- during a run ----
    def stop(self, user: str) -> None:
        """SIGTERM to testDAQ, once: testDAQ ends the run at its next check. A second SIGTERM would end testDAQ at
        once, without closing the data file (L5): a Stop that was sent already is not sent again (Kill is there for a
        testDAQ that does not react)."""
        a = self._need_active()
        if a.stop_sent_at is not None or a.ending:      # (C10) testDAQ has ended: the run ends by itself
            return
        if not self._signal(a, signal.SIGTERM):
            raise RunError("testDAQ has ended already")
        a.stop_sent_at, a.stopped_by = time.time(), user
        self._write_current(a, "a server restarted during this run would not know that Stop was sent")   # (L5)
        self.station.activity(user, "stopped the run", a.run_dir)
        self.publish_state()

    def kill(self, user: str) -> None:
        a = self._need_active()
        if a.ending:                                    # its last data are read (C10)
            raise RunError("testDAQ has ended already")
        if a.stop_sent_at is None or time.time() - a.stop_sent_at < KILL_AFTER_S:
            raise RunError(f"Kill is possible {KILL_AFTER_S} s after Stop")
        child = self._read_int(a.path("testdaq.pid"))
        # testDAQ itself, so that the wrapper writes down how it ended; the wrapper only if testDAQ is unknown, and only
        # if it is still this run's wrapper (C15: its pid may belong to another program by now)
        targets = [child] if child and pid_runs(child, a.path("testdaq.conf")) else \
            [a.wrapper_pid] if pid_runs(a.wrapper_pid, a.path("testdaq.pid")) else []
        killed = False
        for pid in targets:
            try:
                os.kill(pid, signal.SIGKILL)
                killed = True
            except (ProcessLookupError, TypeError):
                pass
        if not killed:
            raise RunError("testDAQ has ended already")
        a.killed_by = user
        self.station.activity(user, "killed testDAQ", a.run_dir)
        self.publish_state()

    def _need_active(self) -> Active:
        if self.active is None:
            raise RunError("no run is going")
        return self.active

    def _signal(self, a: Active, sig: int) -> bool:
        """Through the wrapper, which passes it on; straight to testDAQ if the wrapper has gone. Only to processes
        that are this run's (their command line says so: a pid can be reused, L5; the wrapper's names this run's
        testdaq.pid, as Kill looks for it: any wrapper's name let another run's wrapper pass, S7)."""
        for pid, marker in ((a.wrapper_pid, a.path("testdaq.pid")),
                            (self._read_int(a.path("testdaq.pid")), a.path("testdaq.conf"))):
            if pid and pid_runs(pid, marker):
                try:
                    os.kill(pid, sig)
                    return True
                except (ProcessLookupError, PermissionError):
                    continue
        return False

    @staticmethod
    def _read_int(path: str) -> int | None:
        try:
            with open(path) as f:
                return int(f.read().strip())
        except (OSError, ValueError):
            return None

    async def tick(self) -> None:
        """Called every 0.2 s: new lines of the log, new waveforms, the end of the run."""
        a = self.active
        if a is None:
            if self.unfollowed is not None and time.monotonic() - self._unfollowed_checked >= 1.0:
                await self._watch_unfollowed()
            return
        self._read_log(a)
        now = time.time()
        if now - a.last_poll >= self.station.settings.refresh_ms / 1000:
            a.last_poll = now
            await self._poll_data(a)
        code = self._ended(a)
        if code is not None:
            await self._finish(a, code)
            return
        self._overdue(a, now)
        if now - self._last_publish >= 1.0:
            self.publish_state()

    def _overdue(self, a: Active, now: float) -> None:
        """testDAQ still running OVERDUE_STOP_S after its run time: it hangs (in v1.0.41 nothing watched, and a
        sequence waited for ever: 1.12, C13). The server sends Stop, and Kill OVERDUE_KILL_S after a Stop it did not
        end with (the server's or someone's); the run is marked failed with the reason. The run time counts from when
        the boards run (configuring them takes a while), from the start if they never did: a run that ends on time
        is never touched."""
        if a.running_at is None and a.parser.state.phase in ("running", "stopping"):
            a.running_at = now
            self._write_current(a, "a server restarted during this run would count its run time from the start")
        runtime = a.cfg.global_config.daqruntime
        if a.killed_by or now - (a.running_at or a.started) - runtime < OVERDUE_STOP_S:
            return
        late = f"testDAQ was still running {_span(OVERDUE_STOP_S)} after its run time of {runtime} s"
        try:
            if a.stop_sent_at is None:
                self.stop(WATCHDOG)
                a.overdue = f"{late}: the server sent Stop"
            elif now - a.stop_sent_at >= OVERDUE_KILL_S:
                self.kill(WATCHDOG)
                a.overdue = (f"{a.overdue}, and Kill {_span(OVERDUE_KILL_S)} later" if a.overdue
                             else f"{late} and {_span(OVERDUE_KILL_S)} after Stop: the server sent Kill")
            else:
                return
        except RunError:                    # it has ended meanwhile
            return
        self._write_current(a, "a server restarted during this run would not have the reason it was stopped")
        self.station.activity(WATCHDOG, "run overdue", a.overdue)

    def _read_log(self, a: Active, final: bool = False) -> None:
        """New lines of testdaq.log; final: also the last line, if it has no line end."""
        data = a.log_file.read()
        if not data and not (final and a.partial):
            return
        text = a.partial + a.decoder.decode(data, final=final)
        lines = text.split("\n")
        a.partial = "" if final else lines.pop()
        if final and lines and lines[-1] == "":
            lines.pop()
        new = []
        for line in lines:
            line = line.rstrip("\r")
            name = a.parser.feed(line)
            if name == "data_file":
                path = a.parser.state.data_files[-1]
                if not os.path.isabs(path):     # testDAQ runs in the run folder
                    path = os.path.join(a.run_dir, path)
                    a.parser.state.data_files[-1] = path
                follower = RawFollower(path, with_samples="newest")   # every record counted; the plots
                # show only each channel's newest, so only its samples are read (the file itself is not touched)
                follower.opened_at = opened_time(path) if a.reattached else time.time()     # the data's age
                a.followers.append(follower)
                if not a.display_dir:           # a part of a run without the .dat file is not kept
                    self._write_side_conf(a, path)
            elif name == "progress" and a.parser.state.t and not math.isnan(a.parser.state.bandwidth):
                if not a.bandwidth or a.parser.state.t > a.bandwidth[-1][0]:
                    a.bandwidth.append([a.parser.state.t, a.parser.state.bandwidth])
            self.line_no += 1
            entry = [self.line_no, line, is_error_line(line)]
            self.lines.append(entry)
            new.append(entry)
        if new:
            self.station.publish({"type": "log", "lines": new})
            self.publish_state()

    async def _poll_data(self, a: Active, rounds: int = 1, until: float | None = None) -> bool:
        """Read what testDAQ wrote since the last time (in a thread: 64 MB per round at most); until: no round
        after the first begins later than this time.monotonic() (the end of a run)."""
        got = False
        for i in range(rounds):
            if i and until is not None and time.monotonic() >= until:
                break
            records = await asyncio.to_thread(self._poll_followers, a)
            if not records:
                break
            note_clock(a, time.time(), max(r.ttt for _, r in records[-1024:]), "reader")    # newest of all boards
            got = True
            for k in range(0, len(records), CHUNK):
                for path, rec in records[k:k + CHUNK]:
                    trigger = a.stats.add(rec)
                    a.latest[rec.chid] = (rec, trigger)
                    ring = a.recent.get(rec.chid)
                    if ring is None:
                        ring = a.recent[rec.chid] = deque(maxlen=RECENT_PER_CHANNEL)
                    ring.append((path, rec if rec.samples is None else replace(rec, samples=None)))  # the header only
                if k + CHUNK < len(records):
                    await asyncio.sleep(0)      # the server answers the pages (and Stop) between two chunks (L3)
        if len(a.display_gone) > a.display_cleaned:     # parts deleted: the combined view forgets their records, but
            gone, a.display_cleaned = set(a.display_gone[a.display_cleaned:]), len(a.display_gone)
            for chid, ring in list(a.recent.items()):   # a channel's newest stays: the live view has it in memory
                newest = bool(ring) and ring[-1][0] in gone and chid in a.latest
                ring = deque((e for e in ring if e[0] not in gone and (e[0] or not newest)), maxlen=RECENT_PER_CHANNEL)
                if newest:                              # one such record a channel at most
                    ring.append(("", a.latest[chid][0]))
                a.recent[chid] = ring
        if got:
            self.live_seq += 1
            self.stats_seq += 1
            self.publish_stats()
        return got

    @staticmethod
    def _poll_followers(a: Active) -> list:
        """(data file, record) of every record completed since the last poll, the files in the order testDAQ wrote
        them: a newer file only once the older ones are read to their end (C15: the records of two files came mixed),
        and an older file is closed once read to its end after a newer one began (L16). A read that fails (an NFS
        error) is tried again at the next poll from where it stopped; a damaged file is said once and not read
        further (C1/L2: both started the file again from byte 0). A run without the .dat file deletes each part once
        read, and skips the oldest when testDAQ is DISPLAY_PARTS ahead of it (the disk holds two parts at most); a part
        deleted before it read it (while no server ran) is said (C14)."""
        out = []
        last = len(a.followers) - 1
        for i, f in enumerate(a.followers):
            if f.damaged or f.finished:
                continue
            try:
                got = f.poll()
            except StreamError as err:
                out += [(f.path, r) for r in err.records]   # the good records of that read, before the damage (A2)
                note = f"{os.path.basename(f.path)} is damaged ({err}): the live view does not read it further"
                if note not in a.problems:
                    a.problems.append(note)
                continue
            except OSError as err:
                note = f"cannot read {os.path.basename(f.path)} ({err.strerror or err}): it is tried again"
                if note not in a.problems:
                    a.problems.append(note)
                f.close()
                break                       # the newer files wait: their records come later
            out += [(f.path, r) for r in got]
            if got and getattr(f, "anchor", None) is None and hasattr(f, "opened_at"):
                f.anchor = (f.opened_at, min(r.ttt for r in got[:256]))     # its first triggers: when it was opened
                a.clock = f.anchor                  # the newest file's: the files come in order (v1.0.39)
            try:
                f.size = os.path.getsize(f.path)     # for the page, here in the thread (not in the event loop, L4)
                more = f.size > f.bytes_read
            except OSError:
                more = False
            if more:
                break                       # this file has more: the newer ones wait
            if i < last and not got:        # read to its end, and testDAQ writes a newer file: done with it
                f.finished = True
                f.close()
        behind = [f for f in a.followers[:-1] if not (f.finished or f.damaged) and (f.size is None or f.bytes_read < f.size)
                  ] if a.display_dir else []        # older parts with bytes not read yet (as far as known)
        for f in behind[:max(0, len(behind) - DISPLAY_PARTS + 1)]:
            f.finished = True
            f.close()
            a.problems.append(f"the live view fell behind testDAQ: the rest of {os.path.basename(f.path)} was skipped")
        missed = []
        for f in a.followers[:-1] if a.display_dir else []:     # not the part testDAQ writes
            if (f.finished or f.damaged) and f.path not in a.display_gone:
                a.display_gone.append(f.path)
                try:
                    os.remove(f.path)
                except FileNotFoundError:   # deleted while this server was away (by the one before or the wrapper)
                    if f.size is None or f.bytes_read < f.size:     # and not read to its end: not counted (C14)
                        missed.append(os.path.basename(f.path))
                except OSError as err:
                    a.problems.append(f"could not delete {f.path}: {err.strerror or err}")
        if missed:                          # the run goes on; its counts say what they lack
            a.problems.append(f"{len(missed)} part(s) of the data were deleted while this server was away, before it "
                              f"read them ({missed[0]}{' to ' + missed[-1] if len(missed) > 1 else ''}): their "
                              "waveforms are not in the counts")
        return out

    @staticmethod
    def _keep_samples(a: Active) -> None:
        """Each channel's newest records with their samples (KEEP_SAMPLES in all at most), so that the combined view
        still shows the end of a run whose parts are deleted."""
        chids = [chid for chid, ring in a.recent.items() if ring]
        per = max(1, min(64, KEEP_SAMPLES // (max(1, len(chids)) * max(1, a.cfg.window_samples))))
        for chid in chids:
            kept = deque(maxlen=RECENT_PER_CHANNEL)
            for path, rec in list(a.recent[chid])[-per:]:
                with contextlib.suppress(OSError):
                    kept.append((path, rec if rec.samples is not None else replace(rec, samples=read_samples(path, rec))))
            a.recent[chid] = kept

    @staticmethod
    def _read_share(a: Active) -> tuple[int, int, bool]:
        """At the end of a run: (bytes of its data files the live view read, bytes in them, True if it read all
        it would read). A file it does not read further (damaged) or a part skipped and deleted (a run without the
        .dat file) does not make the count incomplete: those are said in the run's errors. In a thread (L4)."""
        done = total = 0
        complete = True
        for f in a.followers:
            try:
                size = os.path.getsize(f.path)
            except OSError:             # a part deleted, or a file testDAQ named but never wrote
                size = max(f.bytes_read, f.size or 0)
            done += min(f.bytes_read, size)
            total += size
            if f.bytes_read < size and not (f.damaged or f.finished):
                complete = False
        return done, total, complete

    @staticmethod
    def _share(a: Active) -> str:
        """The part of the data the live view read, rounded down ("99 %", never "100 %" for a part)."""
        return f"{100 * a.bytes_read // a.bytes_in_files} %" if a.bytes_in_files else "0 %"

    @staticmethod
    def _counts(a: Active) -> dict:
        """The run's waveforms for run.json and the page: the total when the live view read all of the data, else
        none (null: not known) and what it read (v1.0.35: it read on until the last byte, and the next run waited)."""
        n = a.stats.totals()["waveforms"]
        if a.complete:
            return {"waveforms_in_files": n, "live_stats_complete": True}
        return {"waveforms_in_files": None, "live_stats_complete": False, "waveforms_read": n,
                "bytes_read": a.bytes_read, "bytes_in_files": a.bytes_in_files}

    @staticmethod
    def _missing_waveforms(a: Active, state) -> str:
        """At the end of a run: why its data files hold fewer waveforms than testDAQ counted, else "" (1.6, C3: testDAQ
        does not check its writes, testDAQ.cpp processBlock, and ends with 0, so a full disk lost the rest of a run that
        was then 'finished'). In a run that wrote everything the two are equal: testDAQ counts a block's records as it
        writes the block (nEvtTot, and each channel's), the board library hands over complete records only, and its last
        "t N s ... nEvtTot" line comes after the last write, before "daq run time". Compared only where the live view's
        count is all the files hold: testDAQ ended with 0 after that last count; the data are kept (a run shown live only
        deletes its parts, and skips some when it falls behind); the live view read every data file of the run to its
        end, and none is missing or was not followed (its "data file" line not recognised, A4). The channels' lines
        (rate x evtTime_max, 6 digits each) must show the loss too, beyond their rounding, so that a total that counts
        otherwise never fails a run. A data file the live view found damaged is named as the reason: it stopped reading
        there, so the waveforms after the damage were not counted, not shown to be unwritten (S6). In a thread: it looks
        at the files."""
        if a.display_dir or state.phase != "finished" or state.run_time is None or not a.complete:
            return ""
        if not all(os.path.isfile(p) for p in state.data_files):
            return ""
        followed = {os.path.realpath(f.path) for f in a.followers}
        for folder, prefix in {(os.path.dirname(p), m[1]) for p in state.data_files
                               if (m := re.match(r"(run\d+_file)\d+_", os.path.basename(p)))}:
            if any(name.startswith(prefix) and name.endswith(".dat")
                   and os.path.realpath(os.path.join(folder, name)) not in followed for name in os.listdir(folder)):
                return ""
        n, counted = a.stats.totals()["waveforms"], state.events
        tmax = state.evt_time_max if state.evt_time_max is not None and math.isfinite(state.evt_time_max) else 0.0
        per_channel = sum(rate * tmax for rate, _, _ in state.channel_rates.values() if math.isfinite(rate))
        if counted <= n or per_channel - n < 1 + 2e-5 * per_channel:
            return ""
        damaged = next((f for f in a.followers if f.damaged), None)
        if damaged is not None:             # (S6) it said "a full disk?" (_read_share counts such a file as read)
            return (f"{os.path.basename(damaged.path)} is damaged ({damaged.damaged}): testDAQ counted {counted} "
                    f"waveforms, the live view could read {n} of them")
        return (f"testDAQ counted {counted} waveforms, the data files hold {n}: {counted - n} were not written "
                "(a full disk? testDAQ does not check its writes)")

    def _ended(self, a: Active) -> int | None:
        """testDAQ's exit code once the wrapper has ended, None while it runs."""
        if a.proc is not None:
            if a.proc.poll() is None:
                return None
        elif pid_runs(a.wrapper_pid, a.path("testdaq.pid")):     # this run's wrapper, not any (S7)
            return None
        code = self._read_int(a.path("testdaq.exit"))
        if code is not None:
            return code
        # the wrapper has gone without saying how testDAQ ended: the run is over only when testDAQ is gone too
        if pid_runs(self._read_int(a.path("testdaq.pid")), a.path("testdaq.conf")):
            return None
        return UNKNOWN_EXIT

    async def _finish(self, a: Active, code: int) -> None:
        """The run has ended: its last lines and data, its records (NAME.conf, run.json), then the next runs may start.
        Whatever cannot be read or written is said in the run's errors; the run always ends (S10: a run.json that
        could not be written, on a full disk or a folder that became read-only, left the run 'active' for ever).
        The data not read yet is read for finish_read_s at most (v1.0.35: every byte, and a run that wrote faster
        than the live view reads kept the next run waiting for minutes); the rest is not counted, and the run's
        counts say so (run.json: waveforms_in_files null, live_stats_complete false)."""
        a.ending = True                     # the page shows it, without Stop and Kill (C10: it showed "Running")
        self.publish_state()
        try:
            self._read_log(a, final=True)
            until = time.monotonic() + self.station.settings.finish_read_s
            while await self._poll_data(a, rounds=50, until=until) and time.monotonic() < until:
                pass
        except (OSError, ValueError) as err:
            a.problems.append(f"could not read the end of the run: {err}")
        try:
            a.bytes_read, a.bytes_in_files, a.complete = await asyncio.to_thread(self._read_share, a)
        except Exception as err:        # the run ends all the same
            a.problems.append(f"could not measure how much of the data the live view read: {err!r}")
        for f in a.followers:
            f.close()
        if a.display_dir:               # shown only: the newest samples stay in memory, the parts are deleted
            try:
                await asyncio.to_thread(self._keep_samples, a)
            except Exception as err:    # the run ends all the same
                a.problems.append(f"could not keep the last waveforms for the combined view: {err!r}")
            problem = await asyncio.to_thread(remove_folder, a.display_dir)
            if problem:
                a.problems.append(problem)
        try:
            a.log_file.close()
        except OSError:
            pass
        if a.complete:                  # the newest triggers counted too; not with the rest unread, where their
            a.stats.finish()            # waveforms are: those would count as missing
        errors = a.parser.state.errors      # said before finish(), which then adds no "exit code 1" next to them (C6)
        if code == UNKNOWN_EXIT:
            errors.append("the run ended while the web server was not watching; testDAQ's exit code is unknown")
        elif code < 0:
            errors.insert(0, f"testDAQ was ended by signal {-code}" + (" (Kill)" if a.killed_by else ""))
        state = a.parser.finish(code if code >= 0 else 1)
        state.exit_code = None if code == UNKNOWN_EXIT else code
        try:                                # fewer waveforms written than testDAQ counted: failed (1.6)
            lost = await asyncio.to_thread(self._missing_waveforms, a, state)
        except Exception as err:            # the run ends all the same
            lost = ""
            a.problems.append(f"could not compare the data files with testDAQ's count: {err!r}")
        if lost:
            state.phase = "failed"
            state.errors.insert(0, lost)
        if a.overdue:                       # it ran on past its run time: failed, whatever its exit code (1.12)
            state.phase = "failed"          # (after 1.6's check, so that its reason comes first)
            state.errors.insert(0, a.overdue)
        ended_at = time.time()              # when testDAQ ended, as the wrapper wrote it: not when the reading of the
        try:                                # last data ended (C9), nor when a server came back (L15)
            ended_at = min(ended_at, os.path.getmtime(a.path("testdaq.exit")))
        except OSError:
            pass
        n = a.stats.totals()["waveforms"]
        count = (f", {n} waveforms in the run's data files" if a.complete else
                 f", {n} waveforms in the first {self._share(a)} of the run's data (the live view's count is incomplete: "
                 f"it reads for {self.station.settings.finish_read_s} s at most after a run; the data files are complete)")
        stopped = ""                        # a stopped run says so, and after how long of its run time (C9)
        if a.stop_sent_at is not None or state.stop_requested:
            took = state.run_time if state.run_time is not None else state.t
            stopped = (f", stopped{' by ' + a.stopped_by if a.stopped_by else ''} after {took} s of "
                       f"{a.cfg.global_config.daqruntime} s")
        end = f"ended {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(ended_at))}: {state.phase}{stopped}" + (
            count if state.phase == "finished" else f": {lost}" if lost else "")
        for data_path in list(a.side_confs):
            self._write_side_conf(a, data_path, end)
        summary = {"run_folder": a.run_dir, "gui_version": __version__, "command": a.command, "note": a.note,
                   "note_at_start": a.note_at_start, "note_edits": a.note_edits,
                   "config_files": [side_conf(p) for p in a.side_confs],
                   "started": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(a.started)),
                   "ended": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ended_at)),
                   "run_time_s": state.run_time,    # testDAQ's own "daq run time", in s; null if it did not say (C9)
                   "started_by": a.started_by,
                   "stopped_by": a.stopped_by or None, "killed_by": a.killed_by or None, "simulator": a.simulator,
                   "exit_code": state.exit_code, "phase": state.phase, "stop_requested": state.stop_requested,
                   "data_files": [] if a.display_dir else state.data_files, "display_only": bool(a.display_dir),
                   "events": state.events, **self._counts(a), "errors": state.errors + a.problems,
                   **{k: v for k, v in a.extra.items() if k == "sequence"}}
        try:
            write_atomic(a.path("run.json"), json.dumps(summary, indent=2) + "\n", private=False)
        except OSError as err:
            kept = self.station.state_dir / "unsaved_runs" / (os.path.basename(a.run_dir.rstrip("/")) + ".json")
            problem = f"could not write run.json in {a.run_dir}: {err.strerror or err}"
            summary["errors"].append(problem)
            try:
                write_atomic(kept, json.dumps(summary, indent=2) + "\n", private=False)
                problem += f"; it is kept in {kept}"
            except OSError:
                pass
            state.errors.append(problem)
            self.station.activity("server", "could not write the run's record", problem)
        try:
            os.remove(self._current_file())
        except OSError:
            pass
        self.last = self._snapshot(a, final=True)
        self.last_latest, self.last_recent, self.last_cfg = a.latest, a.recent, a.cfg
        self.active = None
        self.stats_seq += 1
        self.publish_stats(a)
        self.publish_state()
        self.station.activity(a.started_by, f"run ended: {state.phase}", a.run_dir)
        files = [] if a.display_dir else [f for f in state.data_files if os.path.isfile(f) and os.path.getsize(f) > 0]
        s = self.station.settings
        if files and s.convert_to_root:
            self.station.converter.add(files, a.run_dir, s.raw2root, run_json=a.path("run.json"), by=a.started_by)
        if files and s.build_events:        # after the conversions: every card per trigger in NAME_events.root
            self.station.converter.add_builds(files, a.run_dir, s.event_window_ns, config=a.path("testdaq.conf"),
                                              run_json=a.path("run.json"), by=a.started_by)
        seq = getattr(self.station, "sequence", None)
        if seq is not None:             # a run of a sequence: the next one, or the end of the sequence
            try:
                seq.run_ended(a.run_dir, state.phase)
            except Exception as err:    # the run has ended properly; only the sequence stops
                self.station.activity("server", "error in the run sequence", repr(err))
                seq.abort(f"stopped: an error in the server ({err!r})")

    # ---- after a server restart ----
    def load_last(self) -> None:
        """The result of the newest run in the save folder, so that the page shows it after a restart. Nothing in
        the run records can stop the server from starting (L10)."""
        try:
            self._load_last()
        except Exception as err:
            self.station.activity("server", "could not read the last run's record", repr(err)[:300])

    def _load_last(self) -> None:
        try:
            folders = [os.path.join(self.station.settings.runs_folder(), d)
                       for d in os.listdir(self.station.settings.runs_folder())]
            runs = [f for f in folders if os.path.isfile(os.path.join(f, "run.json"))]
            # the newest by its name (date_time of its start): a run.json changes later too, when the ROOT
            # conversion of its files ends, and so an older run looked like the last one (L7)
            dated = [f for f in runs if RUN_FOLDER.match(os.path.basename(f))]
            newest = (max(dated, key=lambda f: os.path.basename(f)[:15]) if dated else
                      max(runs, key=lambda f: os.path.getmtime(os.path.join(f, "run.json"))))
            with open(os.path.join(newest, "run.json"), encoding="utf-8") as f:
                s = json.load(f)
            cfg, _ = load_config(os.path.join(newest, "testdaq.conf"))
        except (OSError, ValueError, ConfigError):
            return
        try:                            # its output as the page showed it (the newest LOG_LINES lines)
            with open(os.path.join(newest, "testdaq.log"), encoding="utf-8", errors="replace") as f:
                tail = deque(f, maxlen=LOG_LINES)
            self.lines.clear()
            for k, line in enumerate(tail, 1):
                line = line.rstrip("\r\n")
                self.lines.append([k, line, is_error_line(line)])
            self.line_no = len(tail)
        except OSError:
            pass
        try:
            started = time.mktime(time.strptime(str(s.get("started")), "%Y-%m-%d %H:%M:%S")) if s.get("started") else None
        except (ValueError, OverflowError):             # an odd record: no start time, but the server starts (L10)
            started = None
        files = [{"path": p, "size": os.path.getsize(p) if os.path.exists(p) else None} for p in s.get("data_files", [])]
        part = s.get("live_stats_complete") is False        # v1.0.35: the live view read only a part of the data
        counts = {k: s.get(k) for k in ("waveforms_read", "bytes_read", "bytes_in_files")} if part else {}
        # the cards' states are not kept; after a restart each card of the run is "closed" (P1: none were shown)
        boards = [{"index": i, "brdID": b.brdID, "address": b.address, "master": i == 0, "state": "closed",
                   "message": "", "fw": ""} for i, b in enumerate(cfg.boards)]
        self.last = {"active": False, "run_dir": newest, "started": started, "started_by": s.get("started_by") or "?",
                     "note": s.get("note") or "", "note_at_start": s["note_at_start"] if isinstance(s.get("note_at_start"), str)
                     else s.get("note") or "",
                     "note_edits": len(s["note_edits"]) if isinstance(s.get("note_edits"), list) else 0,
                     "cards": cards_of(cfg),
                     "simulator": bool(s.get("simulator")), "phase": s.get("phase", "finished"), "boards": boards,
                     "t": cfg.global_config.daqruntime if s.get("phase") == "finished" and not s.get("stop_requested") else 0,
                     "runtime": cfg.global_config.daqruntime, "bandwidth": None, "events": s.get("events", 0),
                     "data_files": files, "write_raw": bool(files), "display_only": bool(s.get("display_only")),
                     "stop_requested": s.get("stop_requested", False),
                     "stopped_by": s.get("stopped_by"), "killed_by": s.get("killed_by"), "exit_code": s.get("exit_code"),
                     "waveforms_in_files": s.get("waveforms_in_files", 0), "live_stats_complete": not part, **counts,
                     "errors": s.get("errors", []),
                     "bandwidth_series": [], "from_record": True}
        self.last_cfg = cfg

    def reattach(self) -> None:
        """Follow the run a server before this one started, if there is one. Nothing in its records can stop the
        server from starting (L10: systemd started it again and again); a run that cannot be followed is said (2.4)."""
        try:
            self._reattach()
        except Exception as err:            # its folder or records are not what they should be: said, and left
            self.active = None
            self._not_followed(str(err) if isinstance(err, RunError) else repr(err)[:300])

    def _reattach(self) -> None:
        try:
            with open(self._current_file(), encoding="utf-8") as f:
                info = json.load(f)
        except FileNotFoundError:           # no run was going (a record that cannot be read: reattach() says so)
            return
        run_dir = info["run_dir"]
        if os.path.exists(os.path.join(run_dir, "run.json")):     # it has ended, and has its record
            os.remove(self._current_file())
            return
        conf = os.path.join(run_dir, "testdaq.conf")
        try:
            cfg, _ = load_config(conf)
        except (OSError, ConfigError) as err:   # this was given up without a word (2.4, C11)
            raise RunError(f"{conf} cannot be read: {getattr(err, 'strerror', None) or err}") from err
        a = Active(run_dir, cfg, info.get("command", []), info.get("started", time.time()), info.get("started_by", ""),
                   bool(info.get("simulator")), int(info.get("wrapper_pid") or 0), OutputParser(cfg), LiveStats(cfg),
                   reattached=True, note=info.get("note") or "", note_suffix=str(info.get("note_suffix") or ""),
                   note_at_start=str(info["note_at_start"]) if isinstance(info.get("note_at_start"), str)
                   else info.get("note") or "",       # a run started before v1.0.40: its note then
                   note_edits=[e for e in info.get("note_edits") or [] if isinstance(e, dict)]
                   if isinstance(info.get("note_edits"), list) else [],
                   extra=info["extra"] if isinstance(info.get("extra"), dict) else {},
                   display_dir=self._display_dir_of(info))
        if isinstance(info.get("stop_sent_at"), (int, float)):
            a.stop_sent_at, a.stopped_by = float(info["stop_sent_at"]), str(info.get("stopped_by") or "")
        if isinstance(info.get("running_at"), (int, float)):
            a.running_at = float(info["running_at"])
        a.overdue = str(info.get("overdue") or "")
        self._begin(a)
        self.station.activity("server", "found a run going after a restart and follows it again", run_dir)

    def _display_dir_of(self, info: dict) -> str:
        """The folder current_run.json names for the parts of a run without the .dat file, only when it is one of the
        server's own (its parent is the state folder's display_only): the server deletes the parts in it and then the
        folder, so a record that names another folder (a data folder) must not make it delete anything (2.4)."""
        return own_display_dir(self.station.state_dir, info.get("display_dir"))     # the wrapper's test too (C14)

    def _not_followed(self, why: str) -> None:
        """The run of the server before cannot be followed: said in the activity and, while its testDAQ goes, on the
        Run page; the folder its parts go to (a run without the .dat file) stays until it ends (2.4, C11: it was given
        up without a word, the page showed no run while Start was refused, and the start-up cleanup deleted that
        folder)."""
        try:
            with open(self._current_file(), encoding="utf-8") as f:
                info = json.load(f)
        except (OSError, ValueError):
            info = None
        run_dir = info.get("run_dir") if isinstance(info, dict) else None
        if isinstance(run_dir, str) and run_dir:
            wrapper = info.get("wrapper_pid")
            self.unfollowed = {"run_dir": run_dir, "display_dir": self._display_dir_of(info),
                               "wrapper_pid": wrapper if isinstance(wrapper, int) else 0, "why": why,
                               "pid": self._read_int(os.path.join(run_dir, "testdaq.pid"))}
        self.station.activity("server", "could not follow the run of the server before",
                              f"{run_dir if isinstance(run_dir, str) else '?'}: {why}")

    async def _watch_unfollowed(self) -> None:
        """A testDAQ of the server before that this one cannot follow (2.4): while it goes, the parts it has finished
        are deleted (no one reads them, and they would fill the disk); once it has ended, its folder and record go."""
        self._unfollowed_checked = time.monotonic()
        u = self.unfollowed
        run_dir = u["run_dir"]
        if (pid_runs(u["wrapper_pid"], os.path.join(run_dir, "testdaq.pid"))
                or pid_runs(self._read_int(os.path.join(run_dir, "testdaq.pid")), os.path.join(run_dir, "testdaq.conf"))):
            if u["display_dir"]:
                await asyncio.to_thread(drop_old_parts, u["display_dir"])
            return
        self.unfollowed = None
        problem = await asyncio.to_thread(remove_folder, u["display_dir"]) if u["display_dir"] else ""
        try:                                # its record, unless a run started since has put its own there
            with open(self._current_file(), encoding="utf-8") as f:
                named = json.load(f).get("run_dir")
            if named == run_dir:
                os.remove(self._current_file())
        except (OSError, ValueError, AttributeError):
            pass
        self.station.activity("server", "the run the server could not follow has ended",
                              run_dir + (f"; {problem}" if problem else ""))
        self.publish_state()

    def clean_display_dirs(self) -> None:
        """Deletes the parts of runs without the .dat file that ended while no server watched: not those of the run
        going or of a run whose testDAQ goes on unfollowed (2.4), and none while the record of the run going cannot
        be read (the folder it names is not known)."""
        if self.active is None and self.unfollowed is None and os.path.exists(self._current_file()):
            return
        root = os.path.join(self.station.state_dir, DISPLAY_FOLDER)
        keep = {self.active.display_dir if self.active else "", self.unfollowed["display_dir"] if self.unfollowed else ""}
        with contextlib.suppress(OSError):
            for name in os.listdir(root):
                path = os.path.join(root, name)
                problem = "" if path in keep else remove_folder(path)
                if problem:
                    self.station.activity("server", "could not delete the parts of a run shown live only", problem)

    # ---- for the page ----
    def _snapshot(self, a: Active, final: bool = False) -> dict:
        s = a.parser.state
        files = []
        sizes = {f.path: f.size for f in a.followers}     # measured in the polling thread (L4: not in the event loop)
        for path in s.data_files:
            size = sizes.get(path)
            if size is None and final:
                try:
                    size = os.path.getsize(path)
                except OSError:
                    size = None
            files.append({"path": path, "size": size})
        out = {"active": not final, "run_dir": a.run_dir, "started": a.started, "started_by": a.started_by, "note": a.note,
               "note_editable": note_without_suffix(a.note, a.note_suffix), "note_at_start": a.note_at_start,
               "note_edits": len(a.note_edits), "simulator": a.simulator,
               "phase": "ending" if a.ending and not final else s.phase, "boards": [asdict(b) for b in s.boards], "t": s.t,
               "runtime": a.cfg.global_config.daqruntime, "bandwidth": _nan_none(s.bandwidth),
               "bandwidth_point": a.bandwidth[-1] if a.bandwidth else None, "events": s.events,
               "data_files": [] if a.display_dir else files, "display_only": bool(a.display_dir),
               "has_data_file": bool(a.followers),  # before testDAQ's first data file (or part) it sets up the boards (D7Q8)
               "write_raw": bool(a.cfg.global_config.writeRawFile) and not a.display_dir,
               "stop_sent_at": a.stop_sent_at, "stopped_by": a.stopped_by, "kill_after_s": KILL_AFTER_S,
               "now": time.time(), "reattached": a.reattached, "errors": (s.errors + a.problems)[-5:],
               "cards": cards_of(a.cfg)}
        if final:
            out.update(exit_code=s.exit_code, stop_requested=s.stop_requested, killed_by=a.killed_by,
                       **self._counts(a), ended=time.time(), bandwidth_series=a.bandwidth)
        return out

    def snapshot(self, full: bool = False) -> dict:
        """The run for the page: the one going, or else the last one (and a testDAQ of the server before that this one
        cannot follow, 2.4). full: with the whole bandwidth series."""
        a = self.active
        if a is None:
            u = self.unfollowed
            return {"active": False, "last": self.last,
                    "unfollowed": {k: u[k] for k in ("run_dir", "why", "pid")} if u else None}
        out = self._snapshot(a)
        if full:
            out["bandwidth_series"] = a.bandwidth
        return out

    def publish_state(self) -> None:
        self._last_publish = time.time()
        self.station.publish({"type": "run", "run": self.snapshot()})

    def publish_stats(self, a: Active | None = None) -> None:
        if self.stats_seq != self._sent_stats_seq:
            self._sent_stats_seq = self.stats_seq
            self.station.publish({"type": "stats", "stats": self.live_stats(a)})

    def live_stats(self, a: Active | None = None) -> dict | None:
        a = a or self.active
        if a is None:
            return self._last_stats
        part = {} if a.complete else {"read_percent": 100 * a.bytes_read // a.bytes_in_files if a.bytes_in_files else 0}
        view = stats_view(a.stats, live=True, source="live", run_dir=a.run_dir, seq=self.stats_seq, **part)
        self._last_stats = view
        return view

    # ---- the combined view: channels of several boards in one plot, from one moment ----
    def combined_snapshot(self, traces: list[tuple[int, int]]) -> dict:
        """What live_combined needs, copied in the event loop (the polls change the record lists meanwhile)."""
        a = self.active
        recent, cfg = (a.recent, a.cfg) if a else (self.last_recent, self.last_cfg or self.station.cfg)
        chids = {10000 + 10 * b + c for b, c in traces}
        return {"recent": {chid: list(recent.get(chid, ())) for chid in chids}, "cfg": cfg, "running": a is not None,
                "seq": self.live_seq}

    @staticmethod
    def live_combined(snap: dict, traces: list[tuple[int, int]], t_lo: float | None, t_hi: float | None, bins: int,
                      yunit: str, align: str, window: int, full: bool = False, want: int | None = None) -> dict:
        """The combined plot of the run going (else the last run): of the newest 64 records of the first trace's
        channel the newest that the most other traces share (a record of theirs within window ticks), and of every
        trace that record; the samples are read from the data file (in a thread: this may read a network folder).
        The live view's Pause (E2): want = the time tag of the reference record of the event the page shows: that
        event, sought among all the records kept (RECENT_PER_CHANNEL a channel); when it is no longer kept, an answer
        that says so ("gone") and holds no other event. full: every sample of each trace (files.trace_view)."""
        recent, cfg = snap["recent"], snap["cfg"]
        pre = 2 * cfg.global_config.pulse_pre
        chids = [10000 + 10 * b + c for b, c in traces]
        times = {chid: [r.ttt for _, r in recent.get(chid, [])] for chid in set(chids)}
        ref = recent.get(chids[0], []) if chids else []
        best = None                                         # (traces matched, index of the reference record)
        if want is not None:                                # that record, the newest one with this time tag
            i = next((i for i in range(len(ref) - 1, -1, -1) if ref[i][1].ttt == want), None)
            if i is None:
                return {"gone": True, "source": "live", "seq": snap["seq"], "running": snap["running"], "ref_ttt": want}
            best = (sum(1 for chid in chids[1:] if _near(times[chid], want, window) is not None), i)
        else:
            for i in range(len(ref) - 1, max(-1, len(ref) - 65), -1):
                n = sum(1 for chid in chids[1:] if _near(times[chid], ref[i][1].ttt, window) is not None)
                if best is None or n > best[0]:
                    best = (n, i)
                if n == len(chids) - 1:
                    break
        ref_ttt = ref[best[1]][1].ttt if best else None
        picks = []
        for (b, c), chid in zip(traces, chids):
            board = cfg.board_by_id(b)
            enabled = bool(board.channelenable >> c & 1) if board is not None else False
            j = _near(times[chid], ref_ttt, window) if ref_ttt is not None else None
            if j is None:
                why = ("no waveform of the first channel yet" if ref_ttt is None else
                       "nothing within the matching window" if times[chid] else "no waveform yet")
                picks.append((None, None, enabled, why))
                continue
            path, rec = recent[chid][j]
            try:
                samples = rec.samples if rec.samples is not None else read_samples(path, rec)  # kept: deleted parts
                picks.append((rec, samples, enabled, ""))
            except OSError as err:
                picks.append((None, None, enabled, str(err)))
        out = combined_view(picks, traces, pre, ref_ttt, t_lo, t_hi, bins, "raw" if full else yunit, align, full)
        out.update(source="live", seq=snap["seq"], running=snap["running"], window_ns=window * TTT_NS,
                   matched=best[0] + 1 if best else 0, full=full)
        return out

    async def refresh_tail(self) -> None:
        """The newest record of each channel in the newest TAIL_BYTES of the data file testDAQ writes now, read at
        most every TAIL_EVERY_S, when a page asks for the live plot (v1.0.42): the plot shows the newest triggers also
        when the counters' reader is behind (a noisy run writes more than one thread reads). The bytes were just
        written: they come from the memory (page cache), not the disk, and testDAQ does not wait for them (ext4 reads
        take no lock of the file). In a thread, one read at a time; nothing when no page asks."""
        a = self.active
        if a is None or not a.followers or a.display_dir:
            return                          # a run without the .dat file: its parts are deleted once read
        if self._tail_lock is None:
            self._tail_lock = asyncio.Lock()
        async with self._tail_lock:
            if self._tail.get("active") is a and time.monotonic() - self._tail["at"] < TAIL_EVERY_S:
                return                      # read just now (for another page or board)
            path = a.followers[-1].path
            chids = {b.channel_id(c) for b in a.cfg.boards for c in b.enabled_channels()} or None
            try:
                recs, _ = await asyncio.to_thread(newest_in_tail, path, TAIL_BYTES, chids)
            except (OSError, ValueError):
                recs = {}                   # not there yet, or not readable: the counters' reader says why
            read_at = time.time()
            old = self._tail.get("records", {}) if self._tail.get("active") is a else {}
            newer = any(c not in old or r.ttt > old[c].ttt for c, r in recs.items())
            self._tail = {"active": a, "at": time.monotonic(), "records": {**old, **recs}}
            if recs:
                note_clock(a, read_at, max(r.ttt for r in recs.values()), "tail")
            if newer:
                self.live_seq += 1

    def live_waveforms(self, brd_id: int, x0: int, x1: int | None, bins: int, since: int | None,
                       span: tuple[int, int] | None = None, chans: list[int] | None = None,
                       full: bool = False) -> dict:
        if since is not None and since == self.live_seq:
            return {"same": True, "seq": self.live_seq}
        a = self.active
        latest, cfg = (a.latest, a.cfg) if a else (self.last_latest, self.last_cfg or self.station.cfg)
        tail = self._tail.get("records", {}) if a is not None and self._tail.get("active") is a else {}
        board = cfg.board_by_id(brd_id)
        channels, now, clock = [], time.time(), run_clock(a)
        for c in range(CHANNELS) if chans is None else chans:
            chid = 10000 + 10 * brd_id + c
            rec, trigger = latest.get(chid, (None, None))
            newest = tail.get(chid)
            if newest is not None and (rec is None or newest.ttt > rec.ttt):
                rec, trigger = newest, None     # newer than the counters' reader: its trigger number is not known yet
            view = channel_view(rec, rec.samples if rec is not None else None,
                                bool(board.channelenable >> c & 1) if board else True, chid, trigger,
                                cfg.window_samples, x0, x1, bins, reference_lines(cfg, brd_id, c), span, full)
            view["age_s"] = data_age(clock, rec.ttt if rec is not None else None, now)
            channels.append(view)
        run_dir = a.run_dir if a else (self.last or {}).get("run_dir")
        ages = [ch["age_s"] for ch in channels if ch["age_s"] is not None]
        return {"source": "live", "board": brd_id, "seq": self.live_seq, "running": a is not None,
                "settings": live_settings(cfg, run_dir), "channels": channels, "server_time": now,
                "data_age_s": min(ages) if ages else None}

    # ---- the live plot of the newest second: its means, FFT and histograms, made here (v1.0.39) ----
    def live_snapshot(self, brd_id: int, chans: list[int] | None) -> dict:
        """What live_aggregate needs, copied in the event loop (the polls change the record lists meanwhile)."""
        a = self.active
        recent, latest, cfg = ((a.recent, a.latest, a.cfg) if a else
                               (self.last_recent, self.last_latest, self.last_cfg or self.station.cfg))
        mine = [entry[0].ttt for chid, entry in list(latest.items())
                if (chid - 10000) // 10 == brd_id and entry[0] is not None]
        return {"recent": {c: list(recent.get(10000 + 10 * brd_id + c, ()))
                           for c in (range(CHANNELS) if chans is None else chans)},
                "newest": max(mine, default=None), "cfg": cfg, "clock": run_clock(a),
                "seq": self.live_seq, "running": a is not None,
                "run_dir": a.run_dir if a else (self.last or {}).get("run_dir")}

    @staticmethod
    def live_aggregate(snap: dict, brd_id: int, chans: list[int] | None, kind: str, n: int, x0: int,
                       x1: int | None, bins: int, span: tuple[int, int] | None = None, full: bool = False) -> dict:
        """The live plot of the newest second (v1.0.39; before, the page took one record of each channel a second,
        so a mean of 64 spanned a minute and a histogram every second since Restart): of each channel the records of
        the last LIVE_WINDOW_S of the board's data (up to its newest trigger), newest first; a channel without one there
        (a slow TOF channel; its plot was empty) its own newest second instead, its records held within LIVE_WINDOW_S
        before its newest one (D7Q8: agg "own", and "behind_s" how much older its newest is than the board's newest;
        the page marks the plot with the age); kind "mean": the mean of
        the newest n of the newest one's length, "fft": the mean power spectrum of the newest n, "hist": the
        histogram of the sample values of at most HIST_RECORDS (fewer when long: AGG_SAMPLES, HIST_SAMPLES). full: every sample of the mean (the copy kept at
        Pause). In a thread: the samples are read from the files."""
        cfg, newest, now = snap["cfg"], snap["newest"], time.time()
        board = cfg.board_by_id(brd_id)
        window = int(LIVE_WINDOW_S * 1e9 / TTT_NS)
        lo = None if newest is None else newest - window
        channels = []
        for c in range(CHANNELS) if chans is None else chans:
            chid = 10000 + 10 * brd_id + c
            enabled = bool(board.channelenable >> c & 1) if board is not None else True
            held = [e for e in reversed(snap["recent"].get(c, ())) if e[1].nsamps]     # newest first
            ring = [e for e in held if lo is not None and e[1].ttt >= lo]
            own = bool(held) and not ring
            if own:                         # none in the board's newest second: the channel's own (D7Q8)
                ring = [e for e in held if e[1].ttt >= held[0][1].ttt - window]
            if kind == "hist":
                picked = newest_within(ring, HIST_RECORDS, HIST_SAMPLES)
            elif ring:                      # a mean: one record length; a spectrum: one length of the FFT (dsp.js)
                key = (lambda r: r.nsamps) if kind == "mean" else (lambda r: 1 << max(1, r.nsamps - 1).bit_length())
                picked = newest_within([e for e in ring if key(e[1]) == key(ring[0][1])], n, AGG_SAMPLES)
            else:
                picked = []
            got = [(e[1], s) for e, s in zip(picked, read_samples_many(picked)) if s is not None]
            agg = {"kind": kind, "count": len(got), "of": HIST_RECORDS if kind == "hist" else n,
                   "window_s": LIVE_WINDOW_S, "own": own}
            if not got:
                channels.append({"chid": chid, "ch": c, "enabled": enabled, "present": False, "trigger": None,
                                 "agg": agg, "age_s": None, **reference_lines(cfg, brd_id, c)})
                continue
            rec, first = got[0]
            if kind == "mean":
                mean = np.zeros(len(first))
                for _, s in got:            # one record at a time (np.stack of 64 long records: 16 MB a channel)
                    mean += s
                mean /= len(got)
                view = channel_view(rec, mean, enabled, chid, None, cfg.window_samples, x0, x1, bins,
                                    reference_lines(cfg, brd_id, c), span, full, decimals=2)
            else:
                view = channel_view(rec, first, enabled, chid, None, cfg.window_samples, x0, x1, bins,
                                    reference_lines(cfg, brd_id, c))
                view.pop("data", None)      # the page draws the spectrum or the histogram, not the waveform
                view[kind] = (spectrum_db if kind == "fft" else sample_histogram)([s for _, s in got])
            if own and newest is not None:  # the mark without a clock (no run going, Pause): older than the board's
                agg["behind_s"] = round((newest - rec.ttt) * TTT_NS * 1e-9, 1)
            view.update(agg=agg, age_s=data_age(snap["clock"], rec.ttt, now))
            channels.append(view)
        ages = [ch["age_s"] for ch in channels if ch["age_s"] is not None]
        return {"source": "live", "board": brd_id, "seq": snap["seq"], "running": snap["running"],
                "settings": live_settings(cfg, snap["run_dir"]), "channels": channels, "server_time": now,
                "data_age_s": min(ages) if ages else None}
