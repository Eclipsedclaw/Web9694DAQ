"""The DAQ station behind the web page: one for the whole server, shared by every page that is open.

It holds the configuration of the next run (operators edit it, everyone sees it), the run, the ROOT
conversion queue, the analysis jobs, the card link check, the data files that are open, the settings,
the accounts, and the activity log (who did what). Everything that changes is pushed to every open page
as a small JSON message (publish); a page that opens gets the whole state first (state).
"""

from __future__ import annotations

import asyncio
import fcntl
import json
import math
import os
import re
import time
from collections import deque
from dataclasses import asdict, fields

from xiaolab_daq_gui import __version__
from xiaolab_daq_gui.core.daqconfig import (CHANNELS, CTRL_MODES, GLOBAL_SPECS, IP_PREFIX, MODE_USES, PULSE_LIM_SPEC,
                                            THRESHOLD_SPEC, TRIG_MODES, BoardConfig, ConfigError, DaqConfig,
                                            GlobalConfig, check_config, clean_note, config_from_text, config_to_text, note_from_text,
                                            pulse_lim_value, raw_folder, read_config_text, run_folder_of, save_config)
from xiaolab_daq_gui.core.system import memory
from xiaolab_daq_gui.web.accounts import Accounts, Sessions
from xiaolab_daq_gui.web.converter import RootConverter
from xiaolab_daq_gui.web.files import DataFiles, RunRecords, whole_computer
from xiaolab_daq_gui.web.runs import RunManager
from xiaolab_daq_gui.web.sequence import SequenceManager
from xiaolab_daq_gui.web.settings import (ADMIN_ONLY, SETTING_KINDS, ServerSettings, coerce, config_dir, load_settings,
                                          save_settings, state_dir, write_atomic)
from xiaolab_daq_gui.web.tools import LinkCheck, ToolJobs
from xiaolab_daq_gui.web.wrapper import LOCK_FILE    # the server's lock in the state folder; the wrapper tries it (C14)

MAX_BOARDS = 16
CLIENT_QUEUE = 400          # messages waiting for one page; a page that falls this far behind reloads
LOCK_WAIT_S = 4.0           # a new server waits this long for LOCK_FILE (at a restart the old one may still be stopping;
                            # systemctl stop has waited for it already). Below build.sh's 6 s look whether the new
                            # server stays up: a server refused later would end after build.sh removed the old build


def _lives(pid: str) -> bool:
    """Whether the text pid names a process that lives now (one of another account too)."""
    try:
        number = int(pid)
        if number > 0:
            os.kill(number, 0)
            return True
    except PermissionError:             # it lives, as another account's process
        return True
    except (ValueError, OverflowError, OSError):
        pass
    return False


class StateFolderBusy(RuntimeError):
    """Another server uses this state folder (the same account on another port, a trial server "as yourself"): both
    would follow the run and the sequence, and each next run would start twice (the senior's check of the resume)."""


def default_config() -> DaqConfig:
    """Eight boards, as in testdaq.conf, for when no configuration file can be read."""
    ips = ["63.19", "59.19", "110.19", "109.19", "60.19", "92.19", "65.19", "107.19"]
    cfg = DaqConfig(boards=[BoardConfig(n + 1, ip) for n, ip in enumerate(ips)])
    cfg.global_config.ctrlmode, cfg.global_config.trigmode = 3, 3
    return cfg


def config_to_dict(cfg: DaqConfig) -> dict:
    return {"global": asdict(cfg.global_config), "boards": [asdict(b) for b in cfg.boards]}


def _whole(value, where: str) -> int:
    """A setting's value as a whole number: an int, or a float or text that is one (true, 3.7, "x" are not)."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ConfigError(f"{where} must be a whole number")
    if isinstance(value, int):          # not through float(): an int too large for one (9**400) raised OverflowError,
        number = value                  # a bare 500 on a configuration edit (O2; as server.whole)
    else:
        try:
            number = float(value)
        except ValueError:
            raise ConfigError(f"{where} must be a whole number, not {str(value)[:20]!r}") from None
        if not math.isfinite(number) or number != int(number):
            raise ConfigError(f"{where} must be a whole number, not {str(value)[:20]}")
    if abs(number) > 2 ** 62:
        raise ConfigError(f"{where} must be a whole number, not {str(value)[:20]}")
    return int(number)


def config_from_dict(data: dict) -> DaqConfig:
    """The configuration a page sends; ConfigError for anything that is not one."""
    try:
        g_in, boards_in = data["global"], data["boards"]
        if not isinstance(g_in, dict) or not isinstance(boards_in, list):
            raise ConfigError("not a configuration: global is an object, boards a list")
        if len(boards_in) > MAX_BOARDS:
            raise ConfigError(f"at most {MAX_BOARDS} boards")
        g = GlobalConfig()
        for f in fields(GlobalConfig):
            if f.name in g_in:
                value = g_in[f.name]
                if isinstance(getattr(g, f.name), str):
                    if not isinstance(value, str) or re.search(r"[\x00-\x1f\x7f]", value):
                        raise ConfigError(f"global.{f.name} must be text on one line")
                    setattr(g, f.name, value)
                else:
                    setattr(g, f.name, _whole(value, f"global.{f.name}"))
        boards = []
        for i, b in enumerate(boards_in):
            where = f"boards[{i}]"
            if not isinstance(b, dict):
                raise ConfigError(f"{where} is not a board")
            raw = b.get("thresholds", [100] * CHANNELS)
            if not isinstance(raw, list) or len(raw) > CHANNELS:
                raise ConfigError(f"{where}.thresholds: a list of at most {CHANNELS} numbers")
            thresholds = [_whole(t, f"{where}.thresholds[{c}]") for c, t in enumerate(raw)]
            thresholds += [100] * (CHANNELS - len(thresholds))
            if not isinstance(b.get("IP"), (str, int, float)) or isinstance(b.get("IP"), bool) \
                    or re.search(r"[\x00-\x1f\x7f]", str(b.get("IP"))):
                raise ConfigError(f"{where}.IP must be text such as 63.19")
            boards.append(BoardConfig(_whole(b["brdID"], f"{where}.brdID"), str(b["IP"]).strip(),
                                      _whole(b.get("channelenable", 0xFF), f"{where}.channelenable"),
                                      _whole(b.get("pulsePolarity", 0), f"{where}.pulsePolarity"), thresholds,
                                      pulse_lim_value(b.get("pulse_lim"), f"{where}.pulse_lim")))   # null: not set
    except KeyError as err:
        raise ConfigError(f"not a configuration: {err} is missing") from err
    except (TypeError, AttributeError) as err:
        raise ConfigError(f"not a configuration: {err}") from err
    return DaqConfig(global_config=g, boards=boards)


class Client:
    def __init__(self, user: str | None, role: str | None, token: str | None = None):
        self.user, self.role = user, role
        self.token = token          # its sign-in (None for guests): closed when that ends (D15)
        self.queue: asyncio.Queue = asyncio.Queue(maxsize=CLIENT_QUEUE)
        self.overflow = False
        self.closing = False        # its rights changed: the connection is closed


class Station:
    def __init__(self):
        self.settings: ServerSettings = load_settings()
        self.state_dir = state_dir()
        self.state_dir.mkdir(parents=True, exist_ok=True)
        os.chmod(self.state_dir, 0o700)
        self.accounts = Accounts(self.state_dir / "users.json")
        self.sessions = Sessions(self.state_dir / "sessions.json")
        self.clients: set[Client] = set()
        self.activity_log: deque = deque(maxlen=500)
        self._load_activity()
        self.cfg, self.cfg_path, self.cfg_notes = default_config(), "", []
        self.run_note = ""          # the user's note, kept with the configuration and with every run
        self.raw_moved = None       # {was, now}: the file opened held a run's own folder as its raw data folder (1.4)
        self.cfg_load_error = None  # {path, why}: the file of the settings could not be loaded at start (2.1, 1.7)
        # the version starts at a number of this start (A19: it restarted at 1, so an edit of a page of the server
        # before could pass as made on this version and undo a change made in the file meanwhile)
        self.cfg_dirty, self.cfg_version = False, int(time.time() * 1000) % 2 ** 40
        self._load_start_config()
        self.runs = RunManager(self)
        self.sequence = SequenceManager(self)
        self.converter = RootConverter(self)
        self.tools = ToolJobs(self)
        self.links = LinkCheck(self)
        self.run_records = RunRecords(lambda: self.settings.runs_folder())
        self.files = DataFiles(self.data_roots, self.find_run)
        self._tasks: list[asyncio.Task] = []
        self._edit_logged: dict[str, float] = {}
        self._lock_fd: int | None = None            # the state folder's lock, held from start() to stop()

    # ---- life ----
    async def start(self) -> None:
        await self._lock_state()        # first: a second server touches nothing of the run or the sequence
        self.runs.load_last()
        self.runs.reattach()
        self.runs.clean_display_dirs()
        self.sequence.resume()          # a sequence that was going goes on, now that its run is found again (1.1)
        self.converter.restore()
        self._tasks = [asyncio.create_task(self._run_loop()), asyncio.create_task(self.converter.run()),
                       asyncio.create_task(self.tools.run()), asyncio.create_task(self._memory_loop())]

    async def stop(self) -> None:
        """The server stops: testDAQ goes on (a new server follows it), the rest is stopped."""
        for t in self._tasks:
            t.cancel()
        for t in self._tasks:
            try:
                await t
            except (asyncio.CancelledError, Exception):
                pass
        try:
            self.tools.stop_all()
            self.files.close_all()
        finally:
            if self._lock_fd is not None:   # last: the state folder is free for the next server
                os.close(self._lock_fd)
                self._lock_fd = None

    async def _lock_state(self) -> None:
        """The state folder for this server alone (flock on LOCK_FILE, until stop()), waited for up to LOCK_WAIT_S;
        else StateFolderBusy, naming the folder and the pid of the server that has it."""
        fd = os.open(self.state_dir / LOCK_FILE, os.O_RDWR | os.O_CREAT, 0o600)
        end = time.monotonic() + LOCK_WAIT_S
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() < end:
                    await asyncio.sleep(0.2)
                    continue
                pid = os.pread(fd, 20, 0).decode("ascii", "replace").strip()
                os.close(fd)
                if not _lives(pid):     # a server long gone (reader 3, finding 1): someone else holds the lock now
                    pid = ""
                raise StateFolderBusy(f"another XIAOLAB DAQ server{f' (pid {pid})' if pid else ''} uses the state "
                                      f"folder {self.state_dir}, so this one does not start: one server per state "
                                      "folder (a trial server needs its own XDG_STATE_HOME)") from None
            except OSError as err:      # a file system without locks: the server starts unguarded, as before
                os.close(fd)
                self.activity("server", "could not lock the state folder", f"{self.state_dir}: {err}")
                return
        os.ftruncate(fd, 0)
        os.pwrite(fd, f"{os.getpid()}\n".encode(), 0)
        self._lock_fd = fd

    async def _run_loop(self) -> None:
        while True:
            await asyncio.sleep(0.2)
            try:
                await self.runs.tick()
            except Exception as err:       # following the run must never stop
                self.activity("server", "error while following the run", repr(err))
                await asyncio.sleep(2)
            try:
                await self.sequence.tick()
            except Exception as err:       # a sequence that goes wrong ends; the server goes on
                self.activity("server", "error in the run sequence", repr(err))
                self.sequence.abort(f"stopped: an error in the server ({err!r})")

    async def _memory_loop(self) -> None:
        while True:
            try:
                self.publish({"type": "memory", "memory": memory()})
            except OSError:
                pass
            await asyncio.sleep(5)

    # ---- pages ----
    def add_client(self, user: str | None, role: str | None, token: str | None = None) -> Client:
        c = Client(user, role, token)
        self.clients.add(c)
        return c

    def remove_client(self, c: Client) -> None:
        self.clients.discard(c)

    def drop_clients(self, which) -> None:
        """Close the live connections for which(client) is true: their pages connect again and are checked again
        (A10: after guests were turned off, or an account removed or demoted, they went on getting everything)."""
        for c in list(self.clients):
            if which(c):
                c.closing = True
                try:
                    c.queue.put_nowait({"type": "_close"})
                except asyncio.QueueFull:
                    c.overflow = True

    def publish(self, message: dict) -> None:
        for c in list(self.clients):
            try:
                c.queue.put_nowait(message)
            except asyncio.QueueFull:           # a page that cannot keep up: it gets the whole state anew
                c.overflow = True

    def state(self) -> dict:
        """Everything a page shows, when it opens (afterwards it follows the published changes)."""
        try:
            mem = memory()
        except OSError:
            mem = None
        return {"version": __version__, "run": self.runs.snapshot(full=True), "log": list(self.runs.lines)[-3000:],
                "stats": self.runs.live_stats(), "config": self.config_payload(), "settings": self.settings_payload(),
                "links": self.links.view(), "root": self.converter.status(), "jobs": self.tools.listing(),
                "memory": mem, "roots": [{"label": label, "path": path} for label, path in self.data_roots()],
                "sequence": self.sequence.view()}

    # ---- the configuration of the next run ----
    def _read_config(self, path: str) -> tuple:
        """A configuration file as the page takes it, read once by the one reader (2.1): (configuration, notes, its
        note, raw_moved); ConfigError or OSError when it cannot be."""
        text = read_config_text(path)
        cfg, notes = config_from_text(text)
        if len(cfg.boards) > MAX_BOARDS:    # the edits refuse more, so every edit after it failed (2.6, B15)
            raise ConfigError(f"{path} has {len(cfg.boards)} boards: the page takes at most {MAX_BOARDS}")
        return cfg, notes, note_from_text(text), self._raw_out_of_run(cfg, path)

    def _use_config(self, path: str, loaded: tuple) -> None:
        cfg, notes, note, moved = loaded
        self.cfg, self.cfg_path, self.cfg_notes, self.cfg_dirty = cfg, path, notes, moved is not None
        self.run_note, self.raw_moved, self.cfg_load_error = note, moved, None
        self.cfg_version += 1

    def _load_start_config(self) -> None:
        """The file of the setting "testdaq.conf loaded at start". One that cannot be loaded leaves the built-in
        defaults, and the page says why: a file that was not UTF-8 made the server fail at every start, and "~/x.conf"
        was not loaded at all, without a word (2.1, 1.7: B1, B5). A path of an older web.json that counts from the
        working folder is taken as the full path (S4: kept so, plain Save refused it); none stays none."""
        path = os.path.abspath(os.path.expanduser(self.settings.config_file)) if self.settings.config_file else ""
        try:
            self._use_config(path, self._read_config(path))
        except (OSError, ValueError) as err:        # a ConfigError is a ValueError
            why = err.strerror if isinstance(err, OSError) and err.strerror else str(err)
            self.cfg_load_error = {"path": path, "why": why}
            self.activity("server", "could not load the configuration file at start: the built-in defaults are used",
                          f"{path}: {why}")

    def _check_start_config(self, value: str) -> tuple[str, tuple]:
        """The setting "testdaq.conf loaded at start" before it is saved: "~" expanded, a full path, a file that loads;
        else a 400, and the setting is not saved. (It was saved first and its file loaded quietly, so the next start
        failed, or ran on the built-in defaults: 2.1, 1.7: B1, B5.)"""
        path = os.path.expanduser(value)
        if not os.path.isabs(path):
            raise ValueError("testdaq.conf loaded at start: give the full path of the file (from / or ~/); not saved")
        try:
            return path, self._read_config(path)
        except OSError as err:
            raise ValueError(f"testdaq.conf loaded at start: cannot read {path}: {err.strerror or err}; "
                             "not saved") from None
        except ConfigError as err:
            raise ConfigError(f"testdaq.conf loaded at start: {err}; not saved") from None

    @staticmethod
    def _raw_out_of_run(cfg: DaqConfig, path: str) -> dict | None:
        """A run's own NAME.conf, or its record testdaq.conf, keeps the run's folder <raw>/runNNNNN/dat as its raw data
        folder: opened as the configuration, the new runs were made inside that run, where the live analysis and the
        cleanup never look (1.4, B2). The folder above the run is taken instead; {was, now} for the page, else None."""
        was = cfg.global_config.rawdataFileDir
        run = run_folder_of(raw_folder(was, os.path.dirname(os.path.abspath(path))))
        if run is None:
            return None
        cfg.global_config.rawdataFileDir = os.path.dirname(run)
        return {"was": was, "now": cfg.global_config.rawdataFileDir}

    def cfg_base(self) -> str | None:
        """The folder of the configuration file: a relative raw data folder counts from there (C9)."""
        return os.path.dirname(os.path.abspath(self.cfg_path)) if self.cfg_path else None

    def config_payload(self) -> dict:
        cfg = self.cfg
        return {"version": self.cfg_version, "path": self.cfg_path, "dirty": self.cfg_dirty, "notes": self.cfg_notes,
                "note": self.run_note, "raw_moved": self.raw_moved, "load_error": self.cfg_load_error,
                "config": config_to_dict(cfg),
                "problems": [asdict(p) for p in check_config(cfg, check_paths=not self.settings.use_simulator,
                                                             base=self.cfg_base())],
                "window_samples": cfg.window_samples, "bytes_per_trigger": cfg.bytes_per_trigger(),
                "enabled_channels": cfg.enabled_channel_count(),
                "specs": {k: asdict(v) for k, v in GLOBAL_SPECS.items()}, "threshold_spec": asdict(THRESHOLD_SPEC),
                "pulse_lim_spec": asdict(PULSE_LIM_SPEC),
                "trig_modes": TRIG_MODES, "ctrl_modes": CTRL_MODES,
                "mode_uses": {k: sorted(v) for k, v in MODE_USES.items()}, "ip_prefix": IP_PREFIX,
                "max_boards": MAX_BOARDS, "channels": CHANNELS}

    def _config_changed(self) -> None:
        self.cfg_version += 1
        self.publish({"type": "config", "config": self.config_payload()})

    def set_config(self, data: dict, user: str) -> None:
        self.cfg = config_from_dict(data)
        self.cfg_dirty = True
        now = time.time()
        if now - self._edit_logged.get(user, 0) > 300:      # one line per user and 5 minutes of editing
            self._edit_logged[user] = now
            self.activity(user, "edited the configuration")
        self._config_changed()

    def set_note(self, note: str, user: str) -> None:
        """The note of the next runs. The run going keeps its own: that one is edited on the Run page
        (runs.edit_note, D1Q11; before v1.0.40 this note also changed the run going)."""
        note = clean_note(note)
        if note == self.run_note:
            return
        self.run_note, self.cfg_dirty = note, True
        now = time.time()
        if now - self._edit_logged.get(f"note {user}", 0) > 300:
            self._edit_logged[f"note {user}"] = now
            self.activity(user, "edited the note")
        self._config_changed()

    def save_target(self, path: str) -> str:
        """Where Save may write: a .conf file, not in a hidden folder of the home folder (~/.ssh, ~/.config, ...),
        not in the server's own folders, and not over the record of a run (a run folder's testdaq.conf, a NAME.conf
        next to its data file). Before, an operator could write over any file the service account may write, such as
        ~/.ssh/authorized_keys (A: Save)."""
        if not os.path.isabs(os.path.expanduser(path)):      # it counted from the server's working folder (E16)
            raise ConfigError("give the whole path of the file, from /")
        path = os.path.abspath(os.path.expanduser(path))
        real = os.path.realpath(path)
        name = os.path.basename(real)
        if not name.lower().endswith(".conf") or name.startswith("."):
            raise ConfigError("a configuration is saved as a NAME.conf file")
        home = os.path.realpath(os.path.expanduser("~"))
        rel = os.path.relpath(real, home)
        if not rel.startswith("..") and any(part.startswith(".") for part in rel.split(os.sep)[:-1]):
            raise ConfigError("not into a hidden folder of the home folder")
        for own in (str(self.state_dir), str(config_dir())):
            own = os.path.realpath(own)
            if real == own or real.startswith(own.rstrip(os.sep) + os.sep):
                raise ConfigError("not into the server's own folders")
        runs = os.path.realpath(self.settings.runs_folder())
        if real.startswith(runs.rstrip(os.sep) + os.sep) and name == "testdaq.conf":
            raise ConfigError("that is the record of a run: Save as… another file")
        if os.path.exists(real[:-5] + ".dat") or os.path.exists(real[:-5] + ".root"):
            raise ConfigError("that is the record of a data file (NAME.conf next to NAME.dat): Save as… another file")
        run = run_folder_of(os.path.dirname(real))
        if run is not None:     # NAME.conf stays after its .dat is purged; the .root lies in runNNNNN/root (1.9, B3)
            raise ConfigError(f"that is in the folder of run {os.path.basename(run)}, with that run's records: "
                              "Save as… another file")
        if os.path.exists(real) and not os.path.isfile(real):
            raise ConfigError(f"{path} is not a file")
        if os.path.exists(real) and not os.access(real, os.W_OK):   # Save replaces the file through its folder,
            raise ConfigError(f"{path} is read-only: Save as… another file")     # which ignored this (B11)
        return path

    def save_check(self, path: str | None = None) -> dict:
        """Whether Save may write the configuration into path (the file loaded by default): save_target's rules, and a
        file (for a new one: its folder) the service account may write. Save as… starts next to the file loaded when
        it may, else in the folder of the configuration files (v1.0.38)."""
        path = path or self.cfg_path
        if not path:
            return {"ok": False, "why": "no configuration file"}
        try:
            real = os.path.realpath(self.save_target(path))
        except ConfigError as err:
            return {"ok": False, "why": str(err)}
        there = os.path.dirname(real)   # Save writes a new file in the folder and puts it in place: the folder's
        if not os.access(there, os.W_OK):   # right counts, also for a file there (the file's own: save_target, B11)
            return {"ok": False, "why": f"the server may not write {there}"}
        return {"ok": True, "why": None}

    def save_config(self, path: str | None, user: str) -> str:
        if not (path or self.cfg_path):
            raise ConfigError("give a file name to save the configuration in")
        path = self.save_target(path or self.cfg_path)
        try:                            # only a file that reads back as this configuration (B10: a mask of -1 was
            again = config_from_text(config_to_text(self.cfg))[0]       # written "0x-1", which no reader takes)
        except ConfigError:
            again = None
        if again != self.cfg:
            why = [p.message for p in check_config(self.cfg, check_paths=False) if p.level == "error"][:3]
            raise ConfigError("not saved: the file would not read back as this configuration"
                              + (f" ({'; '.join(why)})" if why else ""))
        try:
            save_config(self.cfg, path, note=self.run_note)
        except OSError as err:          # a folder that is not there or not writable, a name too long: said so (S3)
            raise ConfigError(f"cannot write {path}: {err.strerror or err}") from None
        self.cfg_path, self.cfg_dirty, self.raw_moved, self.cfg_load_error = path, False, None, None
        self.activity(user, "saved the configuration", path)
        self._config_changed()
        return path

    def open_config(self, path: str, user: str) -> None:
        path = os.path.abspath(os.path.expanduser(path))
        if not os.path.exists(path):
            raise FileNotFoundError(f"{path} does not exist")
        # the one reader: a file, at most 1 MB, not under /proc or /sys (A17; D3: a /proc file showed the size 0, and
        # /proc/self/pagemap was read on for ever in the server's event loop)
        try:
            loaded = self._read_config(path)
        except OSError as err:          # a name too long, a file it may not read: said so, no 500 (S3)
            raise ConfigError(f"cannot read {path}: {err.strerror or err}") from None
        self._use_config(path, loaded)
        self.activity(user, "opened a configuration", path)
        self._config_changed()

    # ---- settings ----
    def settings_payload(self) -> dict:
        return {"values": asdict(self.settings), "kinds": SETTING_KINDS, "runs_folder": self.settings.runs_folder(),
                "admin_only": sorted(ADMIN_ONLY)}

    def update_settings(self, changes: dict, user: str, is_admin: bool) -> None:
        if not isinstance(changes, dict):
            raise ValueError("changes must be an object of settings and their values")
        new = ServerSettings(**asdict(self.settings))
        for key, value in changes.items():
            if key not in SETTING_KINDS:
                raise ValueError(f"unknown setting {key}")
            if key in ADMIN_ONLY and not is_admin:
                raise PermissionError(f"only admins may change {key}")
            setattr(new, key, coerce(key, value, getattr(new, key)))
        for d in new.data_dirs if "data_dirs" in changes else ():      # never the whole computer, however it is
            try:                                                        # written: "//", /proc/self/root (D12)
                whole = os.path.realpath(os.path.expanduser(d)) == "/"
            except OSError as err:
                raise ValueError(f"data_dirs: {d} cannot be followed ({err.strerror or err}); not saved") from None
            if whole:
                raise ValueError(f"data_dirs: {d} is the whole computer (/), not a data folder; not saved")
        loaded = None
        if "config_file" in changes:    # its file is loaded before the setting is saved (2.1, 1.7)
            new.config_file, loaded = self._check_start_config(new.config_file)
        old = self.settings
        save_settings(new)              # saved first: settings that could not be saved are not used (L22)
        self.settings = new
        changed = [k for k in changes if getattr(old, k) != getattr(new, k)]
        if changed:
            self.activity(user, "changed settings", ", ".join(changed))
        if "config_file" in changed and not self.cfg_dirty and self.runs.active is None:
            self._use_config(new.config_file, loaded)
        if "guests" in changed and not new.guests:
            self.drop_clients(lambda c: c.user is None)
        self.publish({"type": "settings", "settings": self.settings_payload()})
        self._config_changed()          # the check depends on the simulator setting
        self.publish({"type": "roots", "roots": [{"label": a, "path": b} for a, b in self.data_roots()]})

    def data_roots(self) -> list[tuple[str, str]]:
        """The folders whose data files users may open: the raw data folder of the configuration being edited, and
        of the run going (L23: changing the first during a run made the run's own files unreachable), the save
        folder and the extra data folders (never "/", A23, also not written "//" or /proc/self/root, D12). The folder
        checks are kept for 5 s: they may reach a network folder, and this is asked for in the server's event loop
        (A5)."""
        g = self.cfg.global_config
        out = [("raw data", os.path.abspath(raw_folder(g.rawdataFileDir, self.cfg_base())))]
        a = self.runs.active if hasattr(self, "runs") else None
        if a is not None and not a.display_dir:    # a run without the .dat file: its parts are the server's own
            out.append(("raw data", os.path.abspath(a.cfg.global_config.rawdataFileDir)))
        out.append(("runs", self.settings.runs_folder()))
        out += [("data", os.path.abspath(os.path.expanduser(d))) for d in self.settings.data_dirs]
        key = tuple(out)
        hit = getattr(self, "_roots_cache", None)
        if hit and hit[0] == key and time.monotonic() - hit[1] < 5:
            return hit[2]
        seen, roots = set(), []
        for label, path in out:
            if path not in seen and not whole_computer(path) and os.path.isdir(path):
                seen.add(path)
                roots.append((label, path))
        self._roots_cache = (key, time.monotonic(), roots)
        return roots

    def browse_places(self) -> list[tuple[str, str]]:
        """Where the operators' chooser (configuration, programs, folders) offers to start: the service's home,
        the configuration's folder, testDAQ's folder, the data folders, and the whole computer."""
        out = [("home", os.path.expanduser("~"))]
        if self.cfg_path:
            out.append(("configuration", os.path.dirname(os.path.abspath(self.cfg_path))))
        if self.settings.testdaq:
            out.append(("testDAQ", os.path.dirname(os.path.abspath(os.path.expanduser(self.settings.testdaq)))))
        out += self.data_roots() + [("computer", "/")]
        seen, places = set(), []
        for label, path in out:
            if path not in seen and os.path.isdir(path):
                seen.add(path)
                places.append((label, path))
        return places

    def find_run(self, path: str):
        """(configuration, run folder) of the run that wrote a data file: the run going, or a run record."""
        a = self.runs.active
        if a is not None:
            real = os.path.realpath(path)
            if any(os.path.realpath(p) == real for p in a.parser.state.data_files):
                return a.cfg, a.run_dir, a.note
        return self.run_records.find(path)

    # ---- who did what ----
    def activity(self, user: str | None, action: str, detail: str = "") -> None:
        entry = {"time": time.time(), "user": user or "guest", "action": action, "detail": detail}
        self.activity_log.append(entry)
        try:
            with open(self.state_dir / "activity.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps(entry) + "\n")
        except OSError:
            pass

    def _load_activity(self) -> None:
        path = self.state_dir / "activity.jsonl"
        try:
            with open(path, encoding="utf-8") as f:
                for line in deque(f, maxlen=500):
                    try:
                        self.activity_log.append(json.loads(line))
                    except ValueError:
                        pass
            if path.stat().st_size > 5_000_000:         # keep the file small: the newest 500 lines
                write_atomic(path, "".join(json.dumps(e) + "\n" for e in self.activity_log))
        except OSError:
            pass
