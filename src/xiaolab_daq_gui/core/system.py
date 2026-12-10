"""Small facts about the server: memory, card links (ping), running programs, free disk space, writable folders."""

from __future__ import annotations

import os
import re
import shutil
import subprocess


def memory() -> dict[str, float]:
    """Memory in use as 1 - MemAvailable/MemTotal (the rule used for jobs on the DAQ computer)."""
    info = {}
    with open("/proc/meminfo") as f:
        for line in f:
            key, value = line.split(":", 1)
            info[key] = int(value.split()[0])          # kB
    total, avail = info["MemTotal"], info["MemAvailable"]
    return {"used_percent": 100.0 * (total - avail) / total,
            "available_gib": avail / 1048576,
            "swap_used_mib": (info.get("SwapTotal", 0) - info.get("SwapFree", 0)) / 1024}


_RTT = re.compile(r"time[=<]([\d.]+) ms")


def ping(address: str, timeout_s: float = 1.0) -> tuple[bool, float | None, str]:
    """One ICMP echo, as in the link runbook (DAQ_YY/README.md): (answered, round trip ms, text)."""
    try:
        res = subprocess.run(["ping", "-n", "-c", "1", "-W", str(max(1, round(timeout_s))), address],
                             capture_output=True, text=True, timeout=timeout_s + 2)
    except (OSError, subprocess.TimeoutExpired) as err:
        return False, None, str(err)
    m = _RTT.search(res.stdout)
    if res.returncode == 0 and m:
        return True, float(m.group(1)), f"{float(m.group(1)):.2f} ms"
    return False, None, "no reply"


def running_programs(names: tuple[str, ...] = ("testDAQ",)) -> list[tuple[int, str]]:
    """(pid, command line) of every process whose program name is in names, except this one."""
    found = []
    for entry in os.listdir("/proc"):
        if not entry.isdigit() or int(entry) == os.getpid():
            continue
        try:
            with open(f"/proc/{entry}/cmdline", "rb") as f:
                argv = f.read().split(b"\0")
        except OSError:
            continue
        if argv and argv[0] and os.path.basename(argv[0].decode(errors="replace")) in names:
            found.append((int(entry), " ".join(a.decode(errors="replace") for a in argv if a)))
    return found


def disk_free(path: str) -> int | None:
    try:
        return shutil.disk_usage(path).free
    except OSError:
        return None


def folder_writable(path: str) -> bool:
    """True if path is a folder this user can write in, or one that can be made: its first existing parent
    is a writable folder."""
    path = os.path.abspath(path)
    while not os.path.exists(path):
        parent = os.path.dirname(path)
        if parent == path:
            return False
        path = parent
    return os.path.isdir(path) and os.access(path, os.W_OK | os.X_OK)
