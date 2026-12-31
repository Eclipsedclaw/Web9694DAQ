"""Settings of the web server and where it keeps its files, all in the account that runs it (the service
account, e.g. the owner of the raw data folder):

    ~/.config/xiaolab_daq_gui/web.json      the program settings (operators change them on the Settings page)
    ~/.local/state/xiaolab_daq_gui/          accounts, sign-ins, the current run, the ROOT queue, the activity log

XDG_CONFIG_HOME and XDG_STATE_HOME move them (the tests do). The program paths default to the projects in
XIAOLAB_DAQ_WORKSPACE (build.sh puts it in the service), else in the folder above this one
(ad9694daqtrigchain and SJTU_TOFmeter next to the source folder).
"""

from __future__ import annotations

import json
import math
import os
import stat
import tempfile
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[3]      # the source folder, or the build
WORKSPACE = Path(os.environ.get("XIAOLAB_DAQ_WORKSPACE") or PROJECT.parent)
DAQ_BUILD = WORKSPACE / "ad9694daqtrigchain" / "build"
DEFAULT_PORT = 8765
DEFAULT_RUNS = "XIAOLAB_DAQ_runs"                   # in the home folder, when no save folder is given


def config_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return Path(base) / "xiaolab_daq_gui"


def state_dir() -> Path:
    base = os.environ.get("XDG_STATE_HOME") or os.path.join(os.path.expanduser("~"), ".local", "state")
    return Path(base) / "xiaolab_daq_gui"


@dataclass
class ServerSettings:
    config_file: str = str(DAQ_BUILD / "testdaq.conf")     # loaded when the server starts
    conf_dir: str = ""              # the folder of the configuration files: Open… of the Configuration page starts
                                    # there; empty, missing or unreadable: at / (v1.0.38; v1.0.37 started in
                                    # the folder of the configuration loaded)
    testdaq: str = str(DAQ_BUILD / "testDAQ")
    use_simulator: bool = False
    simulator_options: str = "--short 0.05 --missing 0.01"
    raw2root: str = str(DAQ_BUILD / "raw2root_new")
    scripts_dir: str = str(WORKSPACE / "SJTU_TOFmeter" / "DAQ_YY" / "scripts")
    analysis_python: str = "/usr/bin/python3"
    root_setup: str = "/opt/root/root_install/bin/thisroot.sh"     # sourced before the analysis scripts (PyROOT)
    runs_dir: str = ""              # run records and users' outputs; empty: ~/XIAOLAB_DAQ_runs
    data_dirs: list[str] = field(default_factory=list)     # more folders whose data files users may open
    convert_to_root: bool = False   # after every run, its .dat files are converted to .root (off by default
                                    # since v1.0.34: the DAQ_YY analysis makes the reduced .root it needs)
    run_folders: bool = True        # every run in a folder of its own: <raw data folder>/runNNNNN/dat (.dat, .conf)
                                    # and runNNNNN/root (.root); off: every run's files in the raw data folder
    build_events: bool = False      # after every run, also NAME_events.root: every card's waveforms per trigger
    event_window_ns: int = 1000     # the window of an event (core/eventbuild.py)
    refresh_ms: int = 500           # how often the live view reads the data file (the counters; plots: once a second)
    finish_read_s: int = 10         # when a run ends, how long the live view may still read the data it has not read
                                    # (then the next run may start; its counters are marked incomplete; v1.0.35)
    guests: bool = True             # people who are not signed in may view and use the viewer tools

    def runs_folder(self) -> str:
        """The save folder: a relative path counts from the home folder of the service account."""
        return os.path.join(os.path.expanduser("~"), os.path.expanduser(self.runs_dir.strip()) or DEFAULT_RUNS)


# what each setting is, for the Settings page; "admin": only admins may change it
SETTING_KINDS = {"config_file": "file", "conf_dir": "folder", "testdaq": "file", "raw2root": "file", "scripts_dir": "folder",
                 "analysis_python": "file", "root_setup": "file", "runs_dir": "folder", "data_dirs": "folders", "use_simulator": "bool",
                 "simulator_options": "text", "convert_to_root": "bool", "run_folders": "bool", "build_events": "bool",
                 "event_window_ns": "int",
                 "refresh_ms": "int", "finish_read_s": "int", "guests": "admin"}
# The programs and scripts the service account runs: only admins choose them. An operator who could point testDAQ,
# raw2root_new, the analysis Python or scripts, or the ROOT setup at a program of their own ran it as the service
# account, could then give themselves any role, and any guest's analysis job ran it too (A15).
ADMIN_ONLY = {"guests", "testdaq", "raw2root", "analysis_python", "root_setup", "scripts_dir"}


def settings_path() -> Path:
    return config_dir() / "web.json"


def coerce(name: str, value, default):
    """value as the type of the setting's default; ValueError if it cannot be (A21: null became "None", a list its
    text, 2.9 became 2, 1e999 or null a 500)."""
    if isinstance(default, bool):
        if isinstance(value, bool):
            return value
        if isinstance(value, str) and value.lower() in ("1", "true", "yes", "on"):
            return True
        if isinstance(value, str) and value.lower() in ("0", "false", "no", "off"):
            return False
        raise ValueError(f"{name} must be true or false")
    if isinstance(default, int):
        if isinstance(value, bool) or not isinstance(value, (int, float, str)):
            raise ValueError(f"{name} must be a whole number")
        if isinstance(value, int):      # not through float(): an int too large for one (9**400) raised OverflowError,
            number = value              # a bare 500, and in web.json it stopped the server's start (O1; as whole())
        else:
            try:
                number = float(value)
            except ValueError:
                raise ValueError(f"{name} must be a whole number") from None
            if not math.isfinite(number) or number != int(number):
                raise ValueError(f"{name} must be a whole number")
            number = int(number)
        if name == "refresh_ms" and not 100 <= number <= 5000:
            raise ValueError("refresh_ms must be from 100 to 5000")
        if name == "finish_read_s" and not 0 <= number <= 600:
            raise ValueError("finish_read_s must be from 0 to 600")
        if name == "event_window_ns" and not 2 <= number <= 1_000_000:     # what Build events and the text export
            raise ValueError("event_window_ns must be from 2 to 1000000")   # take (D16: it took up to 1e9)
        return number
    if isinstance(default, list):
        if isinstance(value, str):
            value = [line for line in value.splitlines()]
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            raise ValueError(f"{name} must be folders, one per line")
        return [v.strip() for v in value if v.strip()]
    if not isinstance(value, str) or any(ord(ch) < 32 for ch in value):
        raise ValueError(f"{name} must be text on one line")
    return value.strip()


def load_settings(path: Path | None = None) -> ServerSettings:
    path = path or settings_path()
    out = ServerSettings()
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return out
    for f in fields(ServerSettings):
        if f.name in data:
            value = data[f.name]
            if f.name == "event_window_ns" and type(value) is int and value > 1_000_000:
                value = 1_000_000       # an older web.json (up to 1e9 before D16): the limit, not the default (S8)
            try:
                setattr(out, f.name, coerce(f.name, value, getattr(out, f.name)))
            except (TypeError, ValueError, OverflowError):
                pass                    # a broken value: the default stays
    return out


def save_settings(settings: ServerSettings, path: Path | None = None) -> None:
    """web.json, which only the service account may read, in a folder only it may write (B6: it was group-readable, in a
    folder made group-writable under UMask 0002, so a group member could set the programs the service runs)."""
    path = Path(path or settings_path())
    try:
        path.parent.mkdir(mode=0o700, parents=True)
    except FileExistsError:             # one that exists: no group or other write, if it is the service account's
        info = path.parent.stat()       # (another account's folder is left as it is)
        if stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and info.st_mode & 0o022:
            os.chmod(path.parent, stat.S_IMODE(info.st_mode) & ~0o022)
    write_atomic(path, json.dumps(asdict(settings), indent=2) + "\n", private=True, keep_folder=True)


def own_folders(path: str, exist_ok: bool = True) -> None:
    """os.makedirs for the server's own work folders (a run's folder, the users' folders in the save folder): a folder
    made here has no group or other write, whatever the umask (D2: under UMask 0002 a group member could put a link
    into them, which the service account then wrote through); a folder that exists keeps its mode."""
    head = os.path.dirname(os.path.abspath(path))
    if not os.path.isdir(head):
        own_folders(head)
    try:
        os.mkdir(path, 0o755)
    except FileExistsError:
        if not exist_ok or not os.path.isdir(path):
            raise


def write_atomic(path: Path | str, text: str, private: bool = True, keep_folder: bool = False) -> None:
    """Write a whole file at once (a reader sees the old or the new one); private: only its owner may read (and its
    folder is made 0700, unless keep_folder: the caller has seen to the folder)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if private and not keep_folder:
        os.chmod(path.parent, 0o700)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".part")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(tmp, 0o600 if private else 0o644)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
