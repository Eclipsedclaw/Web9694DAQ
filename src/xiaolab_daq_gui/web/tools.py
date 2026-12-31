"""Tools anyone on the page may use: the DAQ_YY analysis scripts on ROOT files, and the card link check.

Analysis jobs run one after the other (one thread each; queued, so many users cannot load the server at
once). Their outputs go to a folder of each user's own, <save folder>/users/<name>/ (guests: users/guest/),
where the page lists them and shows the plots.
"""

from __future__ import annotations

import asyncio
import itertools
import os
import re
import shlex
import time
from collections import deque

from xiaolab_daq_gui.core.system import ping
from xiaolab_daq_gui.web.converter import MAX_WAITING, MAX_WAITING_PER_USER
from xiaolab_daq_gui.web.settings import own_folders

OUTPUT_SUFFIXES = (".png", ".pdf", ".svg", ".txt", ".csv", ".json", ".log", ".root")
TRIGGERS = re.compile(r"^(short|all|\d+(-\d+)?(,\d+(-\d+)?)*)$")


class ToolError(ValueError):
    """A job that cannot be started (the message says why)."""


def user_folder(runs_folder: str, user: str | None) -> str:
    return os.path.join(runs_folder, "users", user or "guest")


class ToolJobs:
    def __init__(self, station):
        self.station = station
        self.jobs: dict[int, dict] = {}         # id -> job (the newest 30)
        self.queue: list[int] = []
        self._ids = itertools.count(1)
        self._proc: asyncio.subprocess.Process | None = None
        self._running: int | None = None
        self._wake = asyncio.Event()

    def submit(self, kind: str, root: str, user: str | None, board: int = 1, channel: int = 0,
               triggers: str = "short") -> dict:
        s = self.station.settings
        if not root.lower().endswith(".root") or not os.path.isfile(root):
            raise ToolError("the analysis scripts read ROOT files: choose a .root file (or convert the .dat first)")
        stem = os.path.basename(root)[:-5]
        folder = user_folder(s.runs_folder(), user)
        if kind == "baseline":
            out = os.path.join(folder, f"{stem}_baseline")
            cmd = [s.analysis_python, os.path.join(s.scripts_dir, "analyze_baseline.py"), root, "--out", out]
            title = f"Baseline analysis of {os.path.basename(root)}"
        elif kind == "waveforms":
            triggers = (triggers or "short").replace(" ", "")
            if not TRIGGERS.match(triggers):
                raise ToolError('triggers are "short", "all", or numbers such as 0,2,5-7')
            if not (1 <= int(board) <= 999 and 0 <= int(channel) <= 7):
                raise ToolError("board is 1-999 and channel 0-7")
            out = os.path.join(folder, f"{stem}_waveforms")
            cmd = [s.analysis_python, os.path.join(s.scripts_dir, "plot_waveforms.py"), root, "--board", str(int(board)),
                   "--channel", str(int(channel)), "--triggers", triggers, "--out", out]
            title = f"Waveforms of board {int(board)} channel {int(channel)} of {os.path.basename(root)}"
        else:
            raise ToolError(f"unknown tool {kind}")
        # the same limits as the ROOT conversions, per user and in all (2.2, D4: a guest queued 2000 jobs in 4 s)
        waiting = [self.jobs[i]["user"] for i in self.queue]
        if len(waiting) >= MAX_WAITING:
            raise ToolError(f"{len(waiting)} jobs are waiting already: try again when some are done")
        if waiting.count(user or "guest") >= MAX_WAITING_PER_USER:
            raise ToolError(f"you have {MAX_WAITING_PER_USER} jobs waiting already")
        job = {"id": next(self._ids), "kind": kind, "title": title, "user": user or "guest", "command": cmd,
               "out": out, "status": "queued", "exit_code": None, "created": time.time(), "started": None,
               "ended": None, "output": deque(maxlen=3000)}
        self.jobs[job["id"]] = job
        # the newest 30 are kept, and every job not ended: the ended ones go, oldest first, also those after a job
        # that runs (2.2, D4: jobs cancelled while another one ran stayed, and the list grew without end)
        ended = [i for i, j in self.jobs.items() if j["status"] not in ("queued", "running", "cancelling")]
        for i in ended[:max(0, len(self.jobs) - 30)]:
            del self.jobs[i]
        self.queue.append(job["id"])
        self._wake.set()
        self.station.activity(user, "started a tool", title)      # the title as the detail: the action is translated (P16)
        self._publish(job)
        return self.view(job)

    def cancel(self, job_id: int, user: str | None, may_cancel_any: bool) -> None:
        job = self.jobs.get(job_id)
        if job is None:
            raise ToolError("no such job")
        if job["user"] != (user or "guest") and not may_cancel_any:
            raise PermissionError("only the user who started it, or an operator, can stop this job")
        if job["status"] == "queued":
            self.queue.remove(job_id)
            job["status"], job["ended"] = "cancelled", time.time()
        elif job["status"] == "running" and self._proc is not None and self._proc.returncode is None:
            job["status"] = "cancelling"
            self._proc.kill()
        self._publish(job)

    async def run(self) -> None:
        while True:
            await self._wake.wait()
            self._wake.clear()
            while self.queue:
                job = self.jobs[self.queue.pop(0)]
                self._running = job["id"]
                try:
                    await self._run(job)
                except asyncio.CancelledError:
                    if self._proc is not None and self._proc.returncode is None:
                        self._proc.kill()
                    job["status"] = "cancelled"
                    raise
                except Exception as err:
                    job["status"] = "failed"
                    job["output"].append(f"ERROR: {err}")
                finally:
                    job["ended"] = job["ended"] or time.time()
                    self._running, self._proc = None, None
                    self._publish(job)

    async def _run(self, job: dict) -> None:
        own_folders(job["out"])         # no group write: the scripts write their outputs into it (D2)
        job["status"], job["started"] = "running", time.time()
        job["output"].append("$ " + " ".join(shlex.quote(c) for c in job["command"]))
        self._publish(job)
        env = dict(os.environ, ROOT_HIST="0", MPLBACKEND="Agg", OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1",
                   MKL_NUM_THREADS="1")
        env.pop("PYTHONPATH", None)             # the server's; ROOT's own comes from thisroot.sh
        command = job["command"]
        setup = self.station.settings.root_setup
        if setup and os.path.isfile(setup):     # PyROOT needs ROOT's environment, which a service does not have
            command = ["bash", "-c", 'source "$1" && shift && exec "$@"', "bash", setup] + command
        try:
            self._proc = await asyncio.create_subprocess_exec(*command, cwd=job["out"], env=env,
                                                              stdin=asyncio.subprocess.DEVNULL,
                                                              stdout=asyncio.subprocess.PIPE,
                                                              stderr=asyncio.subprocess.STDOUT)
        except OSError as err:
            job["output"].append(f"ERROR: cannot start {job['command'][0]}: {err}")
            job["status"], job["exit_code"] = "failed", 127
            return
        last = 0.0
        partial = ""
        while True:
            chunk = await self._proc.stdout.read(4096)
            if not chunk:
                break
            text = partial + chunk.decode("utf-8", "replace").replace("\r", "\n")
            lines = text.split("\n")
            partial = lines.pop()
            job["output"].extend(line for line in lines if line.strip())
            if time.time() - last > 0.5:
                last = time.time()
                self._publish(job)
        if partial.strip():
            job["output"].append(partial)
        code = await self._proc.wait()
        job["exit_code"] = code
        job["status"] = "cancelled" if job["status"] == "cancelling" else ("done" if code == 0 else "failed")
        job["ended"] = time.time()

    def stop_all(self) -> None:
        if self._proc is not None and self._proc.returncode is None:
            self._proc.kill()

    # ---- for the page ----
    @staticmethod
    def view(job: dict, with_output: bool = False) -> dict:
        out = {k: v for k, v in job.items() if k not in ("output", "command")}
        out["command"] = " ".join(shlex.quote(c) for c in job["command"])
        out["lines"] = len(job["output"])
        if with_output:
            out["output"] = list(job["output"])
        return out

    def listing(self) -> list[dict]:
        return [self.view(j) for j in reversed(self.jobs.values())]

    def _publish(self, job: dict) -> None:
        self.station.publish({"type": "job", "job": self.view(job, with_output=True)})

    # ---- a user's outputs ----
    def outputs(self, user: str | None) -> dict:
        folder = user_folder(self.station.settings.runs_folder(), user)
        files = []
        if os.path.isdir(folder):
            for base, dirs, names in os.walk(folder):
                dirs.sort()
                for name in sorted(names):
                    if name.lower().endswith(OUTPUT_SUFFIXES):
                        path = os.path.join(base, name)
                        try:
                            st = os.stat(path)
                        except OSError:
                            continue
                        files.append({"path": os.path.relpath(path, folder), "size": st.st_size, "mtime": st.st_mtime})
        files.sort(key=lambda f: -f["mtime"])
        return {"folder": folder, "files": files[:500]}

    def output_path(self, user: str | None, rel: str) -> str:
        """The real path of one of this user's outputs; PermissionError for anything else."""
        users = os.path.realpath(os.path.join(self.station.settings.runs_folder(), "users"))
        mine = user_folder(self.station.settings.runs_folder(), user)
        folder = os.path.realpath(mine)
        # the user's folder itself is never a link (A16: users/guest made a link to the state folder let guests
        # download users.json), and the output lies inside it
        if os.path.islink(mine) or os.path.dirname(folder) != users:
            raise PermissionError("not one of your outputs")
        path = os.path.realpath(os.path.join(folder, rel or ""))
        if not path.startswith(folder + "/") or not path.lower().endswith(OUTPUT_SUFFIXES) or not os.path.isfile(path):
            raise PermissionError("not one of your outputs")
        return path


class LinkCheck:
    """Pings every card, 4 at a time; one check at a time for the whole page."""

    def __init__(self, station):
        self.station = station
        self.results: list[dict] = []
        self.running = False
        self.checked_at: float | None = None
        self.by: str = ""

    async def check(self, user: str | None) -> None:
        if self.running:
            return
        cfg = self.station.cfg
        self.running, self.by = True, user or "guest"
        self.results = [{"index": n, "address": b.address, "ok": None, "text": ""} for n, b in enumerate(cfg.boards)]
        self._publish()
        limit = asyncio.Semaphore(4)

        async def one(entry):
            async with limit:
                ok, _, text = await asyncio.to_thread(ping, entry["address"])
            entry["ok"], entry["text"] = ok, text
            self._publish()

        try:
            await asyncio.gather(*(one(e) for e in self.results))
        finally:
            self.running, self.checked_at = False, time.time()
            self._publish()

    def view(self) -> dict:
        return {"running": self.running, "results": self.results, "checked_at": self.checked_at, "by": self.by}

    def _publish(self) -> None:
        self.station.publish({"type": "links", "links": self.view()})
