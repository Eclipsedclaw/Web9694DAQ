"""Runs testDAQ (or the simulator) for the web server, apart from it, so that a run goes on when the
server stops or restarts:

    python -m xiaolab_daq_gui.web.wrapper --pid-file P --exit-file E -- testDAQ -c testdaq.conf

The server starts this in a session of its own, with its output going to the run's testdaq.log. It
starts the command (which prints into the same log), writes the command's pid to P, passes SIGTERM, SIGINT
and SIGHUP on to it, waits, and writes the exit code to E (a negative code: ended by that signal). A server
that starts later finds the run through these two files.

A run without the .dat file also gets --state-dir S --display-dir D: testDAQ writes its parts into D, the server's
own folder for them, and the server deletes each part once read. While no server runs (none holds S's server.lock,
which a server holds from its start to its stop) nobody would, and the state disk filled (C14): every CHECK_S this
then deletes the parts testDAQ has finished in D, holding that lock for one part at a time and leaving it free GAP_S
between two (a server that starts waits for it and gets it).
"""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import os
import re
import signal
import subprocess
import sys
import threading
import time

DISPLAY_FOLDER = "display_only"     # in the state folder: the parts of the runs without the .dat file
LOCK_FILE = "server.lock"           # in the state folder, locked by the server that uses it: one server per state folder
PART = re.compile(r"run(\d{5,})_file(\d{4,})_\d{8}_\d{6}\.dat")    # testDAQ's parts (testDAQ.cpp openFile)
CHECK_S = 5.0                       # how often the parts are looked at, while testDAQ runs
GAP_S = 0.3                         # the lock free at least this long between two parts deleted


def write(path: str, text: str) -> None:
    tmp = f"{path}.part"
    with open(tmp, "w") as f:
        f.write(text + "\n")
    os.replace(tmp, path)


def own_display_dir(state_dir, path) -> str:
    """path if it is a folder of the server's own for the parts of a run without the .dat file (its real path is in
    the state folder's display_only), else "": parts are deleted only there, never in a folder that a record or
    anything else names (2.4: a record that named a data folder). The server and this wrapper both ask here (C14)."""
    if not isinstance(path, str) or not path:
        return ""
    own = os.path.realpath(os.path.join(state_dir, DISPLAY_FOLDER))
    return path if os.path.dirname(os.path.realpath(path)) == own else ""


def finished_parts(folder: str) -> list[str]:
    """The parts testDAQ has finished in folder: each file named as its parts are, but the newest (the highest file
    number), which it writes. testDAQ closes a part before it opens the next (testDAQ.cpp closeFile, openFile)."""
    with os.scandir(folder) as entries:
        parts = sorted((int(m[1]), int(m[2]), e.path) for e in entries
                       if (m := PART.fullmatch(e.name)) and e.is_file(follow_symlinks=False))
    return [path for _, _, path in parts[:-1]]


def drop_finished_parts(state_dir: str, folder: str) -> list[str]:
    """(C14) Only while no server runs (the server's lock is free): deletes the parts testDAQ has finished in folder,
    if that is a folder of the server's own (own_display_dir), each while it holds the lock, which is free GAP_S
    between two. Returns the names deleted. A server that runs reads the parts and deletes them itself; a part gone
    already is no error."""
    if not own_display_dir(state_dir, folder):
        return []
    gone = []
    for i, path in enumerate(finished_parts(folder)):
        if i:                           # the lock free between two parts, so that a server that starts gets it (reader
            time.sleep(GAP_S)           # 3, finding 1: held for all parts, 7.6 s for 68 small ones on a busy disk)
        fd = os.open(os.path.join(state_dir, LOCK_FILE), os.O_RDWR)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:     # a server runs (or has started meanwhile): it deletes the rest itself
                break
            with contextlib.suppress(FileNotFoundError):
                os.unlink(path)
                gone.append(os.path.basename(path))
        finally:
            os.close(fd)                # and the lock with it
    return gone


def watch_parts(state_dir: str, folder: str, done: threading.Event) -> None:
    """Every CHECK_S until done: drop_finished_parts, said in the run's log. A look that fails (or a log that cannot
    be written) is tried again at the next."""
    while not done.wait(CHECK_S):
        with contextlib.suppress(OSError):
            gone = drop_finished_parts(state_dir, folder)
            if gone:
                print(f"no web server runs: deleted {', '.join(gone)} (parts testDAQ has finished, of a run shown live "
                      "only)", flush=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pid-file", required=True)
    ap.add_argument("--exit-file", required=True)
    ap.add_argument("--state-dir", help="the server's state folder (a run without the .dat file)")
    ap.add_argument("--display-dir", help="the server's folder for that run's parts, in the state folder")
    ap.add_argument("command", nargs=argparse.REMAINDER)
    args = ap.parse_args(argv)
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command:
        ap.error("no command after --")
    # the signals are passed on from the start: a Stop that comes before the command has started is passed on once
    # it has (L12: it ended the wrapper and left testDAQ running, followed by nobody)
    proc, pending = None, []

    def forward(number, _frame):
        if proc is None:
            pending.append(number)
            return
        try:
            proc.send_signal(number)
        except ProcessLookupError:
            pass

    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(sig, forward)
    try:
        proc = subprocess.Popen(command, stdin=subprocess.DEVNULL)
    except OSError as err:
        print(f"ERROR: cannot start {command[0]}: {err}", flush=True)
        write(args.exit_file, "127")
        return 127
    for number in pending:
        forward(number, None)
    try:
        write(args.pid_file, str(proc.pid))
    except OSError as err:              # the run goes on; the server finds testDAQ through this wrapper's pid
        print(f"WARNING: cannot write {args.pid_file}: {err}", flush=True)
    done = threading.Event()
    if args.state_dir and args.display_dir:     # a run without the .dat file: its parts while no server runs (C14)
        threading.Thread(target=watch_parts, args=(args.state_dir, args.display_dir, done), daemon=True).start()
    code = proc.wait()
    done.set()
    sys.stdout.flush()
    write(args.exit_file, str(code))
    return 0 if code == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
