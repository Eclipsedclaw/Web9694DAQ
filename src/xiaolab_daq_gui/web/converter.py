"""Converting .dat files to ROOT in the background, one after the other: after every run (all its files)
and when a user asks on the Tools page.

raw2root_new writes NAME.root.part next to NAME.dat, at the lowest priority (nice 19) and with one thread;
the file is checked against the .dat (the same waveforms per channel: python -m xiaolab_daq_gui.core.rootfile)
and only then renamed NAME.root, so a NAME.root is always complete. The .dat stays, and an existing NAME.root
is never written over. What raw2root_new prints goes to raw2root.log in the work folder (the run folder, or
the user's folder), its info.txt to NAME.info.txt there, and an after-run result into the run's run.json.
The queue is kept in root_queue.json, so a server restart goes on with it.

The same queue builds NAME_events.root (every card per trigger, core/eventbuild.py; after a run when the setting
build_events is on, after its conversions, or when asked on the Tools page): written as NAME_events.root.part,
renamed when the builder's own check (every waveform of the .dat file is in one event) has run.

Neither is asked for or begins unless its disk has room for its file and a margin kept free for the data (no_room).
"""

from __future__ import annotations

import asyncio
import errno
import json
import os
import re
import secrets
import shlex
import shutil
import stat
import sys
import time
from collections import deque

from xiaolab_daq_gui.core.daqconfig import data_folders
from xiaolab_daq_gui.web.settings import PROJECT, own_folders, write_atomic

PROGRESS = re.compile(r"processed\s+([0-9.]+)\s*%")
CHECK = re.compile(r"check: (\d+) waveforms in the \.dat file, (\d+) in the ROOT file")
BUILD_CHECK = re.compile(r"check: (\d+) waveforms in the \.dat file, (\d+) in the events")
BUILT = re.compile(r"built .*?: (\d+) events")


def _root_base(dat: str) -> str:
    """NAME (no extension) in the folder of NAME.dat's ROOT files: runNNNNN/root for a run folder, else next to it."""
    name = os.path.basename(dat[:-4] if dat.lower().endswith(".dat") else dat)
    return os.path.join(data_folders(dat)[1], name)


def root_names(dat: str) -> tuple[str, str]:
    """(NAME.root, NAME.root.part): in the run folder's root folder, or next to NAME.dat."""
    base = _root_base(dat)
    return base + ".root", base + ".root.part"


def events_names(dat: str) -> tuple[str, str]:
    """(NAME_events.root, NAME_events.root.part): where NAME.root goes."""
    base = _root_base(dat)
    return base + "_events.root", base + "_events.root.part"


MAX_WAITING = 64            # jobs waiting at most (A20: one guest queued 2000), and per user
MAX_WAITING_PER_USER = 16

# Room on the disk (1.13, D5): a conversion or event build is asked for, and begins, only when the disk it writes on
# has room for its file and a margin that stays free for the data being taken (testDAQ does not check its writes: a
# full disk loses data unseen, 1.6). Its file is taken as ROOM_FACTOR x its .dat: raw2root_new wrote 0.41-1.03 x the
# .dat on simulated noise (1.03 with 3990-sample records), 0.84 x on the lab's runs, the event builder 0.32-0.40 x.
# The margin: testDAQ writes up to about 100 MB/s (180 GB in 30 minutes) and a 30-minute lab run is 70-120 GB, so
# 200 GB keep room for more than one whole run at its highest rate; on a small disk 10 % of it (a 256 GB disk: 26 GB).
ROOM_FACTOR = 1.1
ROOM_MARGIN = 200e9
ROOM_MARGIN_SHARE = 0.10


def _size(n: float) -> str:
    return f"{n / 1e9:,.1f} GB" if n >= 1e8 else f"{n / 1e6:,.1f} MB"


def no_room(dat: str, out: str) -> str:
    """Why the disk of out has no room for the file made from dat and the margin, or "" when it has. A disk that
    cannot be asked counts as having room: the writing then says what is wrong."""
    folder = os.path.dirname(os.path.abspath(out))
    while not os.path.isdir(folder) and os.path.dirname(folder) != folder:     # a run's root folder: made with its
        folder = os.path.dirname(folder)                                       # first file
    try:
        disk = shutil.disk_usage(folder)
        need = ROOM_FACTOR * os.path.getsize(dat)
    except OSError:
        return ""
    margin = min(ROOM_MARGIN, ROOM_MARGIN_SHARE * disk.total)
    if disk.free >= need + margin:
        return ""
    return (f"not enough free space for {os.path.basename(out)}: {_size(disk.free)} free on its disk; it needs about "
            f"{_size(need)}, and {_size(margin)} stay free for the data being taken")


def part_name(final: str) -> str:
    """A name for the file being written, next to the final one, that no one can guess (A2: NAME.root.part could
    be made a link beforehand in the raw folder, which the whole group may write, and the service account then
    wrote through it)."""
    folder, base = os.path.split(final)
    return os.path.join(folder, f".{base}.{secrets.token_hex(8)}.part")


def new_part(final: str) -> tuple[str, tuple[int, int]]:
    """part_name() made into a new empty file by this call (never through a link), and its identity."""
    for _ in range(8):
        path = part_name(final)
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o644)
        except FileExistsError:
            continue
        st = os.fstat(fd)
        os.close(fd)
        return path, (st.st_dev, st.st_ino)
    raise OSError(f"cannot make a new file next to {final}")


def own_file(path: str, ident: tuple[int, int] | None = None) -> bool:
    """path is still a regular file of this account (the one made by new_part, when ident is given), not a link."""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISREG(st.st_mode) and st.st_uid == os.getuid() and (ident is None or (st.st_dev, st.st_ino) == ident)


def open_log(path: str):
    """A log of the server's in a work folder (raw2root.log, eventbuild.log) opened to append, never through a link
    (D2: under UMask 0002 a group member could put a link there, and the service account appended through it to a
    file of its own); a new one gets the mode it had (0666 less the umask). None, and the file is left as it is, when
    a link or anything but a regular file is there (a named pipe: opened without waiting for a reader)."""
    try:
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, 0o666)
    except OSError as err:
        if err.errno in (errno.ELOOP, errno.ENXIO, errno.EISDIR):   # a link; a named pipe no one reads; a folder
            return None
        raise
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        return None
    os.set_blocking(fd, True)
    return os.fdopen(fd, "a", encoding="utf-8")


# a link, or a file that is not a plain one or not this account's (own_file; reader 3, finding 5: a plain info.txt of
# another account was called "a link or not a plain file")
NOT_THROUGH = ("{path} is a link, not a plain file, or a file of another account: the server never writes through "
               "one, so this job did not run")


class ConvertError(ValueError):
    """A file that cannot be added to the queue (the message says why)."""


class RootConverter:
    def __init__(self, station):
        self.station = station
        self.queue: list[dict] = []         # {dat, workdir, program, run_json, by[, kind "build", window_ns, config]}
        self.current: dict | None = None
        self.percent = 0.0
        self.number = 0                     # of the file being converted, from 1
        self.total = 0                      # files of this round
        self.history: deque = deque(maxlen=40)  # results, newest last
        self._proc: asyncio.subprocess.Process | None = None
        self._cancelled = False
        self._wake = asyncio.Event()
        self._last_publish = 0.0

    # ---- the queue ----
    def busy(self) -> bool:
        return self.current is not None or bool(self.queue)

    def left(self) -> int:
        return len(self.queue) + (self.current is not None)

    def queued(self, dat: str, kind: str = "convert") -> bool:
        return any(j["dat"] == dat and j.get("kind", "convert") == kind
                   for j in self.queue + ([self.current] if self.current is not None else []))

    def add(self, files, workdir: str, program: str, run_json: str | None = None, by: str = "") -> None:
        for dat in files:
            if not self.queued(dat):
                self.queue.append({"dat": dat, "workdir": workdir, "program": program, "run_json": run_json, "by": by})
                self.total += 1
        self._save()
        self._wake.set()
        self.publish(force=True)

    def add_builds(self, files, workdir: str, window_ns: float, config: str | None = None,
                   run_json: str | None = None, by: str = "") -> None:
        """NAME_events.root of each file, after the conversions queued before."""
        for dat in files:
            if not self.queued(dat, "build"):
                self.queue.append({"kind": "build", "dat": dat, "workdir": workdir, "window_ns": float(window_ns),
                                   "config": config, "run_json": run_json, "by": by, "program": ""})
                self.total += 1
        self._save()
        self._wake.set()
        self.publish(force=True)

    def request_build(self, dat: str, workdir: str, window_ns: float, config: str | None, by: str) -> str:
        """Events asked for on the Tools page: never over an existing file, never of a file still being written."""
        out, _ = events_names(dat)
        if not dat.lower().endswith(".dat") or not os.path.isfile(dat):
            raise ConvertError(f"{dat} is not a .dat file")
        if os.path.exists(out):
            raise ConvertError(f"{os.path.basename(out)} exists already; it is never written over")
        if self.queued(dat, "build"):
            raise ConvertError(f"the events of {os.path.basename(dat)} are being built already")
        self._check_request(dat, by)
        why = no_room(dat, out)             # (1.13)
        if why:
            raise ConvertError(why)
        own_folders(workdir)
        self.add_builds([dat], workdir, window_ns, config, by=by)
        return out

    def _check_request(self, dat: str, by: str) -> None:
        """Not a file testDAQ is still writing (by its real path: a raw folder given with a trailing / or through a
        link made the guard miss it, L6/A12), and not more jobs than the queue takes (A20)."""
        active = self.station.runs.active
        if active is not None and os.path.realpath(dat) in {os.path.realpath(p) for p in active.parser.state.data_files}:
            raise ConvertError(f"{os.path.basename(dat)} is still being written by testDAQ")
        if len(self.queue) >= MAX_WAITING:
            raise ConvertError(f"{len(self.queue)} jobs are waiting already: try again when some are done")
        if sum(j.get("by") == by for j in self.queue) >= MAX_WAITING_PER_USER:
            raise ConvertError(f"you have {MAX_WAITING_PER_USER} jobs waiting already")

    def request(self, dat: str, workdir: str, program: str, by: str) -> None:
        """A conversion asked for on the Tools page: never over an existing ROOT file, never of a file still
        being written."""
        root, part = root_names(dat)
        if not dat.lower().endswith(".dat") or not os.path.isfile(dat):
            raise ConvertError(f"{dat} is not a .dat file")
        if os.path.exists(root):
            raise ConvertError(f"{os.path.basename(root)} exists already; it is never written over")
        if self.queued(dat):
            raise ConvertError(f"{os.path.basename(dat)} is being converted already")
        self._check_request(dat, by)
        why = no_room(dat, root)            # (1.13)
        if why:
            raise ConvertError(why)
        own_folders(workdir)
        self.add([dat], workdir, program, by=by)

    def cancel(self) -> None:
        """Stop now: the file being converted gets no ROOT file, the files waiting are not converted."""
        dropped = self.queue
        self.queue = []
        for job in dropped:
            self._record(job, "", "cancelled", -1, -1, "stopped before it began")
        if self.current is not None:        # also a job whose program is just being started (L17)
            self._cancelled = True
        if self._proc is not None and self._proc.returncode is None:
            self._proc.kill()
        self._save()
        self.publish(force=True)

    def _save(self) -> None:
        jobs = ([self.current] if self.current else []) + self.queue
        try:
            write_atomic(self.station.state_dir / "root_queue.json", json.dumps(jobs))
        except OSError:
            pass

    def restore(self) -> None:
        """The queue a server before this one left (its file being converted starts again)."""
        try:
            with open(self.station.state_dir / "root_queue.json", encoding="utf-8") as f:
                jobs = [j for j in json.load(f) if isinstance(j, dict) and "dat" in j]
        except (OSError, ValueError):
            return
        for j in jobs:
            if j.get("part") and own_file(j["part"]):          # the file it was writing when the server stopped
                self._remove(j["part"])
            if j.get("kind") == "build":
                self.add_builds([j["dat"]], j.get("workdir") or os.path.dirname(j["dat"]), j.get("window_ns") or 1000,
                                j.get("config"), j.get("run_json"), j.get("by", ""))
            else:
                self.add([j["dat"]], j.get("workdir") or os.path.dirname(j["dat"]), j.get("program") or "",
                         j.get("run_json"), j.get("by", ""))

    # ---- converting ----
    async def run(self) -> None:
        """The converter's loop, for as long as the server runs."""
        while True:
            await self._wake.wait()
            self._wake.clear()
            while self.queue:
                self.current = self.queue.pop(0)
                self.number += 1
                self.percent, self._cancelled = 0.0, False
                self._save()
                self.publish(force=True)
                try:
                    if self.current.get("kind") == "build":
                        await self._build(self.current)
                    else:
                        await self._convert(self.current)
                except asyncio.CancelledError:         # the server stops: this file again after the restart
                    await self._stop_process()
                    self.queue.insert(0, self.current)
                    raise
                except Exception as err:            # a converter that breaks must not stop the server; its program
                    await self._stop_process()      # does not go on unread, its file is not left (L8)
                    self._record(self.current, "", "failed", -1, -1, f"internal error: {err}")
                finally:
                    self.current = None
                    self._proc = None
                    self._save()
            self.number = self.total = 0
            self.publish(force=True)

    async def _stop_process(self) -> None:
        if self._proc is not None and self._proc.returncode is None:
            self._proc.kill()
            await self._proc.wait()
        part = self.current.get("part") if self.current is not None else None
        if part and own_file(part):
            self._remove(part)

    async def _convert(self, job: dict) -> None:
        dat, workdir = job["dat"], job["workdir"]
        root, _ = root_names(dat)
        if os.path.lexists(root):
            self._record(job, root, "exists", -1, -1, "a ROOT file of this name exists already")
            return
        own_folders(workdir)
        log = open_log(os.path.join(workdir, "raw2root.log"))
        info = os.path.join(workdir, "info.txt")                # raw2root_new writes it where it runs
        if log is None or os.path.lexists(info) and not own_file(info):     # a link put there: not written through (D2)
            self._record(job, "", "failed", -1, -1, NOT_THROUGH.format(
                path=os.path.join(workdir, "raw2root.log") if log is None else info), log)
            if log is not None:
                log.close()
            return
        why = no_room(dat, root)            # again when it begins, after a run too: other files took room meanwhile
        if why:                             # (1.13, D5)
            self._record(job, "", "failed", -1, -1, why, log)
            log.close()
            return
        try:
            os.makedirs(os.path.dirname(root), exist_ok=True)      # a run folder's root folder, made with its first file
        except OSError as err:
            self._record(job, "", "failed", -1, -1, f"cannot make {os.path.dirname(root)}: {err}", log)
            log.close()
            return
        try:
            try:
                part, _ = new_part(root)            # reserves the name: made here, as a new file
            except OSError as err:
                self._record(job, "", "failed", -1, -1, f"cannot write next to {os.path.basename(dat)}: {err}", log)
                return
            job["part"] = part
            self._save()
            cmd = [job["program"], dat, part]
            if shutil.which("nice"):
                cmd = ["nice", "-n", "19"] + cmd
            code, output = await self._run(cmd, workdir, log, progress=True)
            if os.path.exists(info):
                os.replace(info, os.path.join(workdir, os.path.basename(root)[:-5] + ".info.txt"))
            if self._cancelled:
                self._remove(part)
                self._record(job, "", "cancelled", -1, -1, "stopped", log)
                return
            if code != 0 or not os.path.exists(part):
                self._remove(part)
                self._record(job, "", "failed", -1, -1, "cannot start raw2root_new" if code == 127 else
                             f"raw2root_new: exit code {code}", log)
                return
            env = {"PYTHONPATH": str(PROJECT / "src")}
            code, output = await self._run([sys.executable, "-m", "xiaolab_daq_gui.core.rootfile", dat, part], workdir,
                                           log, extra_env=env)
            if self._cancelled:
                self._remove(part)
                self._record(job, "", "cancelled", -1, -1, "stopped", log)
                return
            m = CHECK.search(output)
            lines = [line for line in output.strip().splitlines() if line.strip()]
            n_dat, n_root = (int(m[1]), int(m[2])) if m else (-1, -1)
            # raw2root_new's TFile "recreate" deletes the file and makes it anew (another inode): what is checked is that
            # it is a regular file of this account, not a link or someone else's file (A2)
            if not own_file(part):
                self._record(job, "", "failed", -1, -1, "the file being written was replaced by another one: not used",
                             log)
                return
            if code in (0, 1, 3) and m:
                os.replace(part, root)                  # complete and read back: now it is NAME.root
                status = {0: "ok", 1: "mismatch", 3: "damaged"}[code]
                self._record(job, root, status, n_dat, n_root, lines[0], log)
            elif code == 2:                             # the check read the ROOT file and found it damaged
                self._remove(part)
                self._record(job, "", "unreadable", n_dat, n_root, lines[0] if lines else "", log)
            else:                       # the check itself could not run (a read error): the file is kept, unchecked
                os.replace(part, root)                  # (C6: it was deleted, though raw2root_new had written it)
                self._record(job, root, "unchecked", n_dat, n_root, lines[-1] if lines else f"exit code {code}", log)
        finally:
            log.close()

    async def _build(self, job: dict) -> None:
        dat, workdir = job["dat"], job["workdir"]
        out, _ = events_names(dat)
        if os.path.lexists(out):
            self._record(job, out, "exists", -1, -1, "an events file of this name exists already")
            return
        own_folders(workdir)
        log = open_log(os.path.join(workdir, "eventbuild.log"))
        if log is None:                     # a link put there: not written through (D2)
            self._record(job, "", "failed", -1, -1, NOT_THROUGH.format(path=os.path.join(workdir, "eventbuild.log")))
            return
        why = no_room(dat, out)             # (1.13, D5), as a conversion
        if why:
            self._record(job, "", "failed", -1, -1, why, log)
            log.close()
            return
        try:
            os.makedirs(os.path.dirname(out), exist_ok=True)       # where the run's ROOT files go
        except OSError as err:
            self._record(job, "", "failed", -1, -1, f"cannot make {os.path.dirname(out)}: {err}", log)
            log.close()
            return
        part = job["part"] = part_name(out)     # the builder makes it, as a new file (never through a link, A2)
        self._save()
        try:
            cmd = [sys.executable, "-m", "xiaolab_daq_gui.core.eventbuild", dat, part, "--window", f"{job['window_ns']:g}"]
            if job.get("config"):
                cmd += ["--config", job["config"]]
            if shutil.which("nice"):
                cmd = ["nice", "-n", "19"] + cmd
            code, output = await self._run(cmd, workdir, log, progress=True, extra_env={"PYTHONPATH": str(PROJECT / "src")})
            if self._cancelled:
                self._remove(part)
                self._record(job, "", "cancelled", -1, -1, "stopped", log)
                return
            m, built = BUILD_CHECK.search(output), BUILT.search(output)
            lines = [line for line in output.strip().splitlines() if line.strip() and not PROGRESS.search(line)]
            n_dat, n_events = (int(m[1]), int(m[2])) if m else (-1, -1)
            if code in (0, 1) and m and own_file(part):
                os.replace(part, out)
                said = next((line for line in lines if line.startswith("built ")), lines[-1])
                self._record(job, out, "ok" if code == 0 else "mismatch", n_dat, n_events, said, log,
                             events=int(built[1]) if built else None)
            else:
                self._remove(part)
                self._record(job, "", "failed", -1, -1, lines[-1] if lines else f"exit code {code}", log)
        finally:
            log.close()

    async def _run(self, cmd, cwd, log, progress=False, extra_env=None) -> tuple[int, str]:
        log.write("$ " + " ".join(shlex.quote(c) for c in cmd) + "\n")
        log.flush()
        env = dict(os.environ, ROOT_HIST="0", OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS="1",
                   **(extra_env or {}))
        try:
            self._proc = await asyncio.create_subprocess_exec(*cmd, cwd=cwd, env=env, stdin=asyncio.subprocess.DEVNULL,
                                                              stdout=asyncio.subprocess.PIPE,
                                                              stderr=asyncio.subprocess.STDOUT)
        except OSError as err:
            log.write(f"ERROR: cannot start {cmd[0]}: {err}\n")
            return 127, ""
        if self._cancelled:                 # Stop came while it was being started (L17)
            self._proc.kill()
        out = []
        while True:
            line = await self._proc.stdout.readline()
            if not line:
                break
            text = line.decode("utf-8", "replace")
            out.append(text)
            log.write(text)
            m = PROGRESS.search(text) if progress else None
            if m:
                self.percent = float(m[1])
                self.publish()
        code = await self._proc.wait()
        log.flush()
        return code, "".join(out)

    def _record(self, job: dict, root: str, status: str, n_dat: int, n_root: int, message: str, log=None,
                events: int | None = None) -> None:
        dat, kind = job["dat"], job.get("kind", "convert")
        result = {"dat": dat, "root": root, "status": status, "waveforms_dat": n_dat, "waveforms_root": n_root,
                  "message": message, "by": job.get("by", ""), "time": time.time(), "kind": kind, "events": events}
        self.history.append(result)
        if log is not None:
            log.write(f"--- {os.path.basename(dat)}: {status} {message}\n")
        if job.get("run_json"):
            self._add_to_run_json(job["run_json"], dat, root, status, message,
                                  "event_files" if kind == "build" else "root_files")
        self.station.publish({"type": "root_done", "result": result})
        self.publish(force=True)

    @staticmethod
    def _add_to_run_json(path: str, dat: str, root: str, status: str, message: str, key: str = "root_files") -> None:
        try:
            with open(path, encoding="utf-8") as f:
                summary = json.load(f)
        except (OSError, ValueError):       # gone or not readable: left as it is (L9: it was replaced, or the
            return                          # deleted run folder made again)
        if not isinstance(summary, dict):
            return
        summary.setdefault(key, {})[os.path.basename(dat)] = {"root": root, "status": status, "check": message}
        try:
            write_atomic(path, json.dumps(summary, indent=2) + "\n", private=False)
        except OSError:
            pass

    @staticmethod
    def _remove(path: str) -> None:
        try:
            os.remove(path)
        except OSError:
            pass

    # ---- for the page ----
    def status(self) -> dict:
        return {"busy": self.busy(), "left": self.left(), "number": self.number, "total": self.total,
                "percent": self.percent, "current": self.current["dat"] if self.current else None,
                "current_kind": self.current.get("kind", "convert") if self.current else None,
                "history": list(self.history)[-12:]}

    def publish(self, force: bool = False) -> None:
        now = time.time()
        if force or now - self._last_publish >= 0.5:
            self._last_publish = now
            self.station.publish({"type": "root", "root": self.status()})
