"""Runs testDAQ (or the simulator) for the web server, apart from it, so that a run goes on when the
server stops or restarts:

    python -m xiaolab_daq_gui.web.wrapper --pid-file P --exit-file E -- testDAQ -c testdaq.conf

The server starts this in a session of its own, with its output going to the run's testdaq.log. It
starts the command (which prints into the same log), writes the command's pid to P, passes SIGTERM, SIGINT
and SIGHUP on to it, waits, and writes the exit code to E (a negative code: ended by that signal). A server
that starts later finds the run through these two files.
"""

from __future__ import annotations

import argparse
import os
import signal
import subprocess
import sys


def write(path: str, text: str) -> None:
    tmp = f"{path}.part"
    with open(tmp, "w") as f:
        f.write(text + "\n")
    os.replace(tmp, path)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pid-file", required=True)
    ap.add_argument("--exit-file", required=True)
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
    code = proc.wait()
    sys.stdout.flush()
    write(args.exit_file, str(code))
    return 0 if code == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
