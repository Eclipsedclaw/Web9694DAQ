"""Model of testdaq.conf, the libconfig file that testDAQ (ad9694daqtrigchain) reads.

The ranges and meanings come from the comments in testdaq.conf and from testDAQ.cpp:
every integer must lie in [0, 0xFFFF], brdID in [1, 999], IP is "X.Y" (the card is
192.168.X.Y), and the first board in the list is the trigger master.
"""

from __future__ import annotations

import copy
import os
import re
import stat
import time
from dataclasses import dataclass, field

CHANNELS = 8
ADC_MAX = (1 << 14) - 1         # the AD9694 is a 14-bit ADC: samples 0 to 16383
BASELINE_SAMPLES = 20           # the baseline of a waveform is the mean of its first 20 samples (raw2root_new)
SAMPLE_NS = 2.0                 # the AD9694 cards sample at 500 MS/s (ttt ticks are 2 ns too)
IP_PREFIX = "192.168."

TRIG_MODES = {
    0: "self-trigger",
    1: "external trigger (LED)",
    2: "external trigger (physics)",
    3: "software trigger",
}
CTRL_MODES = {
    0: "software start (no multi-board sync)",
    3: "first-trigger start (multi-board sync)",
}
# which settings each trigger mode uses (from the comments in testdaq.conf)
MODE_USES = {
    0: {"thresholds"},
    1: {"trig_pre"},
    2: {"thresholds", "trig_pre", "trig_post"},
    3: set(),
}


@dataclass(frozen=True)
class Spec:
    """Allowed range, unit and meaning of one integer setting."""
    lo: int
    hi: int
    unit: str
    help: str


GLOBAL_SPECS = {
    "debugLevel": Spec(0, 0xFFFF, "", "how much the board library prints: 0 the least, 1 is the usual value"),
    "pulse_pre": Spec(5, 1020, "×2 samples",
                      "each record keeps 2 × pulse_pre samples before the trigger (self-trigger: before the threshold "
                      "crossing); outside 5–1020 the board library uses 20"),
    "pulse_post": Spec(10, 15000, "×2 samples",
                       "each record keeps 2 × pulse_post samples after the trigger (self-trigger: after the pulse is "
                       "back below the threshold, so a longer pulse gives a longer record)"),
    "trig_pre": Spec(0, 4000, "×16 ns",
                     "trigger modes 1 and 2: time added before the external trigger (mode 1: like a longer "
                     "pulse_pre); 0 becomes 1"),
    "trig_post": Spec(0, 0xFFFF, "×1024 ns",
                      "trigger mode 2: how long after the external trigger the pulses that cross their threshold are "
                      "read out; 0 becomes 1"),
    "daqruntime": Spec(1, 0xFFFF, "s",
                       "seconds of data taking (start mode 3: from the first trigger), up to 1 s more in software "
                       "trigger mode; a testDAQ built before 2026-11-07 rounds it up to an even number of "
                       "seconds (1 → 2 s)"),
}
THRESHOLD_SPEC = Spec(0, 0xFFFF, "ADC",
                      "trigger threshold: counts from the channel's own baseline in the pulse's direction, not an ADC "
                      "level")
# A threshold counts from the channel's baseline, which sits near the middle of the 14-bit range (8170-8670 on the
# boards in Nov 2026; checked with run 36: the self-trigger fired at baseline 8174 + 100, not at 8192 + 100). From
# half the range up, baseline +- threshold lies outside 0-16383 for (nearly) every channel: it can never trigger.
THRESHOLD_UNREACHABLE = (ADC_MAX + 1) // 2      # 8192
# Below this a threshold lies within a few noise sigma (about 2-3 counts) of the baseline: the channel triggers on
# noise, with a flood of data and dead time. A number field left empty on the page used to be sent as 0 (1.3, B4).
THRESHOLD_LOW = 10
# A board's record limit (card D5Q7): the board library writes 32500 into each board; a testDAQ that knows pulse_lim
# writes a board's own value from its group instead. Pairs of samples (2000 gave records of 3990 samples); from 10
# (records of 10 samples: the user's request of 2026-12-31, to keep other uses open; 600 before, 1200 before card
# D8Q4) up. The Check warns when a limit ends every record inside the trigger window.
PULSE_LIM_SPEC = Spec(10, 32500, "pairs of samples",
                      "record limit: a record ends after this many pairs of samples; without it the board library's "
                      "32500")


@dataclass
class BoardConfig:
    brdID: int
    IP: str                     # "63.19" means the card at 192.168.63.19
    channelenable: int = 0xFF   # bit X = 1: channel X is read out
    pulsePolarity: int = 0x00   # bit X = 0: negative, 1: positive pulses on channel X
    thresholds: list[int] = field(default_factory=lambda: [100] * CHANNELS)
    pulse_lim: int | None = None  # record limit (PULSE_LIM_SPEC); None: not in the .conf, the library's 32500

    @property
    def address(self) -> str:
        return IP_PREFIX + self.IP

    def channel_id(self, channel: int) -> int:
        """Channel number in the data: 10000 + 10*brdID + channel (tree ch<id> after raw2root_new)."""
        return 10000 + 10 * self.brdID + channel

    def enabled_channels(self) -> list[int]:
        return [c for c in range(CHANNELS) if self.channelenable >> c & 1]


@dataclass
class GlobalConfig:
    # defaults are testDAQ's own defaults for a missing setting
    fwDate: str = "2026/10/21"
    writeRawFile: int = 0
    rawdataFileDir: str = "./raw"
    debugLevel: int = 0
    pulse_pre: int = 10
    pulse_post: int = 30
    ctrlmode: int = 2
    trigmode: int = 0
    trig_pre: int = 10
    trig_post: int = 100
    daqruntime: int = 60
    multiThread: int = 1        # testDAQ of 2026-12-16 on: 1 one reading thread per board, 0 the boards in turn


OPTIONAL_GLOBALS = {"multiThread"}     # testDAQ takes its default without a warning: no note when it is missing
KNOWN_EXTRA_GLOBALS = {"runNumber"}    # written into a run's record by the server, ignored when it is read
BOARD_KEYS = {"brdID", "IP", "channelenable", "pulsePolarity", "pulse_lim",
              *(f"ch{c}_threshold" for c in range(CHANNELS))}
# the names a reading error may show: Open… reads any file the service account may read, so the errors name the line
# and the kind of problem, never the file's text, but for these (B13)
KNOWN_KEYS = {"global_config", "board_config", *vars(GlobalConfig()), *KNOWN_EXTRA_GLOBALS, *BOARD_KEYS}


@dataclass
class DaqConfig:
    global_config: GlobalConfig = field(default_factory=GlobalConfig)
    boards: list[BoardConfig] = field(default_factory=list)

    def copy(self) -> "DaqConfig":
        return copy.deepcopy(self)

    @property
    def window_samples(self) -> int:
        """Samples in one full-length waveform: 2*pulse_pre + 2*pulse_post + 2.

        Checked on real runs: 2*1020 + 2*15000 + 2 = 32042 and 2*100 + 2*100 + 2 = 402.
        In self-trigger mode the samples above threshold come on top."""
        g = self.global_config
        return 2 * g.pulse_pre + 2 * g.pulse_post + 2

    def enabled_channel_count(self) -> int:
        return sum(len(b.enabled_channels()) for b in self.boards)

    def bytes_per_trigger(self) -> int:
        """Data per trigger if every enabled channel records a full waveform (24-byte header each)."""
        return self.enabled_channel_count() * (24 + 2 * self.window_samples)

    def board_by_id(self, brd_id: int) -> BoardConfig | None:
        return next((b for b in self.boards if b.brdID == brd_id), None)


# ---- reading libconfig text ----

_TOKEN = re.compile(r"""
    (?P<space>\s+)
  | (?P<comment>\#[^\n]*|//[^\n]*|/\*.*?\*/)
  | (?P<string>"(?:\\.|[^"\\])*")
  | (?P<number>[-+]?(?:0[xX][0-9a-fA-F]+|\d+\.\d*(?:[eE][-+]?\d+)?|\.\d+(?:[eE][-+]?\d+)?
                       |\d+[eE][-+]?\d+|\d+)L{0,2})
  | (?P<name>[A-Za-z*][-A-Za-z0-9_*]*)
  | (?P<punct>[=:;,{}()\[\]])
""", re.VERBOSE | re.DOTALL)


class ConfigError(ValueError):
    """The text is not valid libconfig, or not a testDAQ configuration."""


def _tokens(text: str) -> list[tuple[str, str, int]]:
    out, pos = [], 0
    while pos < len(text):
        m = _TOKEN.match(text, pos)
        if not m:
            line = text.count("\n", 0, pos) + 1
            raise ConfigError(f"line {line}: " + ("text in quotes that is not closed" if text[pos] == '"' else
                                                  "a character a testdaq.conf does not use"))      # not which (B13)
        if m.lastgroup not in ("space", "comment"):
            out.append((m.lastgroup, m.group(), text.count("\n", 0, pos) + 1))
        pos = m.end()
    return out


def _what(tok) -> str:
    """A token as a reading error names it: a sign, a known setting name, else only its kind (B13)."""
    kind, text, _ = tok
    if kind == "punct" or kind == "name" and text in KNOWN_KEYS:
        return repr(text)
    return {"name": "a name", "string": "text in quotes", "number": "a number"}.get(kind, "the end of the file")


class _Parser:
    def __init__(self, text: str):
        self.toks = _tokens(text)
        self.i = 0
        self.last_line = text.count("\n") + 1      # the end of the file (its line was -1 in the errors)

    def _peek(self):
        return self.toks[self.i] if self.i < len(self.toks) else ("end", "", self.last_line)

    def _take(self, kind=None, text=None):
        tok = self._peek()
        if (kind and tok[0] != kind) or (text and tok[1] != text):
            want = repr(text) if text else "a setting name" if kind == "name" else kind
            raise ConfigError(f"line {tok[2]}: expected {want}, found {_what(tok)}")
        self.i += 1
        return tok

    def settings(self, closing: str | None) -> dict:
        out = {}
        while True:
            kind, text, _ = self._peek()
            if (closing and text == closing) or (closing is None and kind == "end"):
                return out
            _, name, line = self._take("name")
            if name in out:             # libconfig (testDAQ's reader) refuses the whole file; this took the last (B16)
                raise ConfigError(f"line {line}: {name if name in KNOWN_KEYS else 'a setting'} is set a second time "
                                  "in its group: testDAQ cannot read a file with a setting twice")
            if self._peek()[1] not in ("=", ":"):
                self._take(text="=")
            self.i += 1
            out[name] = self.value()
            if self._peek()[1] in (";", ","):
                self.i += 1

    def value(self):
        kind, text, line = self._peek()
        if text == "{":
            self.i += 1
            group = self.settings("}")
            self._take(text="}")
            return group
        if text in ("(", "["):
            closing = ")" if text == "(" else "]"
            self.i += 1
            items = []
            while self._peek()[1] != closing:
                items.append(self.value())
                if self._peek()[1] == ",":
                    self.i += 1
            self._take(text=closing)
            return items
        if kind == "string":
            parts = []
            while self._peek()[0] == "string":   # adjacent strings are joined, as in libconfig
                parts.append(unescape(self._take()[1][1:-1]))
            return "".join(parts)
        if kind == "number":
            self.i += 1
            num = text.rstrip("L")
            if re.fullmatch(r"[-+]?0[xX][0-9a-fA-F]+", num):
                return int(num, 16)
            return float(num) if re.search(r"[.eE]", num) else int(num)
        if kind == "name" and text.lower() in ("true", "false"):
            self.i += 1
            return text.lower() == "true"
        raise ConfigError(f"line {line}: expected a value, found {_what((kind, text, line))}")


def parse_libconfig(text: str) -> dict:
    """The settings of a libconfig file as nested dicts and lists."""
    return _Parser(text).settings(None)


def _typed(value, kind, where: str):
    """A value as testDAQ's libconfig lookups read it: an int setting must be a whole number written as one (true,
    10.7 or "12" are not read by lookupValue(int), nor a number by lookupValue(string)), else ConfigError (C12)."""
    if kind is int:
        if isinstance(value, bool) or not isinstance(value, int):
            raise ConfigError(f"{where}: testDAQ reads a whole number here (no quotes, no decimal point)")
        if not -2 ** 63 <= value < 2 ** 64:     # the value is not shown: it is text of the file (B13)
            raise ConfigError(f"{where}: the number is too large")
        return value
    if not isinstance(value, str):
        raise ConfigError(f"{where}: testDAQ reads text in double quotes here")
    return value


def pulse_lim_value(value, where: str) -> int | None:
    """A board's record limit: None (not set), or a whole number written as one within PULSE_LIM_SPEC, else
    ConfigError. testDAQ would pass over 2000.0 or "2000" without a word, and the board would keep 32500."""
    if value is None:
        return None
    value, s = _typed(value, int, where), PULSE_LIM_SPEC
    if not s.lo <= value <= s.hi:
        raise ConfigError(f"{where} is outside [{s.lo}, {s.hi}] (the record limit in pairs of samples; "
                          f"leave it out for the board library's 32500)")
    return value


def config_from_text(text: str) -> tuple[DaqConfig, list[str]]:
    """DaqConfig from testdaq.conf text, and notes on settings testDAQ would fill with defaults. Anything that is not
    a configuration testDAQ reads gives ConfigError (also a file nested too deeply or with odd values: C13)."""
    try:
        return _config_from_text(text)
    except ConfigError:
        raise
    except (TypeError, ValueError, OverflowError, RecursionError, AttributeError, KeyError, IndexError) as err:
        why = "nested too deeply" if isinstance(err, RecursionError) else type(err).__name__     # not its text (B13)
        raise ConfigError(f"not a configuration testDAQ reads ({why})") from None


def _config_from_text(text: str) -> tuple[DaqConfig, list[str]]:
    root = parse_libconfig(text)
    notes = []
    if not isinstance(root.get("global_config"), dict):
        raise ConfigError("no global_config group")
    if not isinstance(root.get("board_config"), list):
        raise ConfigError("no board_config list")
    gc, g = root["global_config"], GlobalConfig()
    # settings this page does not know are not kept when the file is saved: said, not dropped without a word (B16)
    unknown = [k for k in root if k not in ("global_config", "board_config")]
    unknown += [f"global_config.{k}" for k in gc if k not in vars(g) and k not in KNOWN_EXTRA_GLOBALS]
    for key, default in vars(GlobalConfig()).items():
        if key in gc:
            setattr(g, key, _typed(gc[key], type(default), f"global_config.{key}"))
        elif key not in OPTIONAL_GLOBALS:
            notes.append(f"global_config.{key} missing, testDAQ uses {default!r}")
    boards = []
    for n, bc in enumerate(root["board_config"]):
        if not isinstance(bc, dict) or "brdID" not in bc or "IP" not in bc:
            raise ConfigError(f"board {n + 1}: brdID and IP are required")
        where = f"board {n + 1}"
        b = BoardConfig(_typed(bc["brdID"], int, f"{where}.brdID"), _typed(bc["IP"], str, f"{where}.IP"))
        b.channelenable = _typed(bc.get("channelenable", 0xFF), int, f"{where}.channelenable")
        b.pulsePolarity = _typed(bc.get("pulsePolarity", 0x00), int, f"{where}.pulsePolarity")
        b.thresholds = [_typed(bc.get(f"ch{c}_threshold", 100), int, f"{where}.ch{c}_threshold") for c in range(CHANNELS)]
        b.pulse_lim = pulse_lim_value(bc["pulse_lim"], f"{where}.pulse_lim") if "pulse_lim" in bc else None
        boards.append(b)
        unknown += [f"{where}.{k}" for k in bc if k not in BOARD_KEYS]
    if unknown:
        notes.append(f"not settings this page knows, not kept when the file is saved: {', '.join(unknown[:10])}"
                     + (f" and {len(unknown) - 10} more" if len(unknown) > 10 else ""))
    return DaqConfig(g, boards), notes


CONFIG_MAX_BYTES = 1 << 20          # a testdaq.conf is a few kB
SYSTEM_FOLDERS = ("/proc", "/sys")


def _config_bytes(path: str) -> bytes:
    """The bytes of a configuration file, read the one way every configuration file is read (2.1: B1 = D1, D3): a
    regular file (a named pipe blocked the server), nothing under /proc or /sys (their files show the size 0 or 4096,
    and /proc/self/pagemap reads on for ever), at most CONFIG_MAX_BYTES whatever size it shows (a .dat chosen by
    mistake was read whole); else ConfigError. OSError as open() gives it."""
    real = os.path.realpath(path)
    if any(real == d or real.startswith(d + os.sep) for d in SYSTEM_FOLDERS):
        raise ConfigError(f"{path} is a file of the system (/proc, /sys), not a configuration")
    if not stat.S_ISREG(os.stat(path).st_mode):      # before it is opened: opening a pipe waits for a writer
        raise ConfigError(f"{path} is not a file")
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOCTTY | os.O_CLOEXEC)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):           # replaced meanwhile
            raise ConfigError(f"{path} is not a file")
        chunks, size = [], 0
        while size <= CONFIG_MAX_BYTES and info.st_size <= CONFIG_MAX_BYTES:
            chunk = os.read(fd, CONFIG_MAX_BYTES + 1 - size)
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
    finally:
        os.close(fd)
    if info.st_size > CONFIG_MAX_BYTES or size > CONFIG_MAX_BYTES:
        raise ConfigError(f"{path} is too large for a configuration (more than 1 MB)")
    return b"".join(chunks)


def read_config_text(path: str) -> str:
    """The text of a configuration file (_config_bytes). Text that is not UTF-8 is a ConfigError like any file that is
    not a configuration: it was a UnicodeDecodeError, which the server did not catch at its start (2.1, B1)."""
    try:
        text = _config_bytes(path).decode("utf-8")
    except UnicodeDecodeError as err:
        raise ConfigError(f"cannot read {path}: it is not UTF-8 text (byte {err.start + 1}); a testdaq.conf is plain "
                          "text") from None
    return text.replace("\r\n", "\n").replace("\r", "\n")      # the line ends as open() gave them


def load_config(path: str) -> tuple[DaqConfig, list[str]]:
    return config_from_text(read_config_text(path))


# ---- writing ----

# ---- the note: free text kept with a configuration, as # comment lines between two markers (testDAQ's libconfig
# skips comments; checked with libconfig++ 1.7, also for UTF-8 text) ----
NOTE_BEGIN = "# ---- note ----"
NOTE_END = "# ---- end of note ----"
NOTE_MAX = 4000             # characters


def clean_note(text) -> str:
    """A note as it is kept: printable characters, tabs and line ends; no blanks at line ends; at most NOTE_MAX."""
    text = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    text = "".join(ch for ch in text if ch in "\n\t" or ch.isprintable())
    return "\n".join(line.rstrip() for line in text.split("\n")).strip("\n")[:NOTE_MAX]


_ESCAPES = {"n": "\n", "r": "\r", "t": "\t", "f": "\f", '"': '"', "\\": "\\"}


def unescape(body: str) -> str:
    """A libconfig string's text without its quotes: its escapes decoded, everything else (UTF-8) as it is. (Python's
    unicode_escape, used before, turned every non-ASCII letter into Latin-1 debris: /data/数据 → /data/æ°æ®.)"""
    return re.sub(r'\\(x[0-9a-fA-F]{2}|.)', lambda m: chr(int(m[1][1:], 16)) if m[1][0] == "x" and len(m[1]) == 3
                  else _ESCAPES.get(m[1], m[1]), body)


def quoted(value: str) -> str:
    """A string as libconfig writes it: quotes and backslashes escaped, and control characters, so that a value can
    never end its line (a newline in rawdataFileDir used to start a line of its own in the saved file)."""
    out = value.replace("\\", "\\\\").replace('"', '\\"')
    out = re.sub(r"[\x00-\x1f\x7f]", lambda m: {"\n": "\\n", "\r": "\\r", "\t": "\\t", "\f": "\\f"}.get(m[0], f"\\x{ord(m[0]):02x}"), out)
    return f'"{out}"'


def note_lines(note: str) -> list[str]:
    """The note as # comment lines between the markers; a line of the note that would read as a marker (or starts
    with a backslash) gets a backslash before it, taken off again on reading (C16: it cut the note short)."""
    def line(text: str) -> str:
        out = f"# {text}".rstrip()
        return f"# \\{text}".rstrip() if out in (NOTE_BEGIN, NOTE_END) or text.startswith("\\") else out
    return [NOTE_BEGIN, *(line(t) for t in note.split("\n")), NOTE_END] if note else []


def note_from_text(text: str) -> str:
    """The note of a configuration text ("" if it has none)."""
    lines = [line.rstrip() for line in text.replace("\r\n", "\n").split("\n")]
    try:
        a = lines.index(NOTE_BEGIN)
        b = lines.index(NOTE_END, a + 1)
    except ValueError:
        return ""
    out = []
    for line in lines[a + 1:b]:
        line = line[1:] if line.startswith("#") else line
        line = line[1:] if line.startswith(" ") else line
        out.append(line[1:] if line.startswith("\\") else line)
    return "\n".join(out)


def read_note(path: str) -> str:
    try:
        return note_from_text(_config_bytes(path).decode("utf-8", errors="replace"))     # the one reader (2.1)
    except (OSError, ConfigError):
        return ""


def config_to_text(cfg: DaqConfig, origin: str = "XIAOLAB DAQ GUI", note: str = "", header=(),
                   run_number: int | None = None) -> str:
    """testdaq.conf text; header: more # comment lines after the first one; note: the note block after them;
    run_number: the run's number for testDAQ (a run with a folder of its own; not a setting of the page)."""
    g = cfg.global_config

    def line(setting: str, comment: str = "") -> str:
        return f"    {setting:<34}# {comment}".rstrip() if comment else f"    {setting}"

    out = [f"# testDAQ configuration, written by {origin} on {time.strftime('%Y-%m-%d %H:%M:%S')}",
           *(f"# {h}" for h in header), *note_lines(note),
           "global_config = {",
           line(f"fwDate={quoted(g.fwDate)};", "expected firmware date of every board"),
           line(f"writeRawFile={g.writeRawFile};", "1: write the .dat file, 0: do not write"),
           line(f"rawdataFileDir={quoted(g.rawdataFileDir)};", "folder for the .dat files (must exist)"),
           line(f"debugLevel={g.debugLevel};"),
           "# trigmode 0, 1, 3: the window is pulse_pre + pulse_post (trigmode 0: plus the samples above threshold)",
           "# trigmode 0 and 2 need chX_threshold; trigmode 2 also uses trig_pre and trig_post (zero suppression)",
           "# trigmode 1 (LED) uses trig_pre; trigmode 1 and 2 need an external pulse on the master's TRIG1",
           line(f"pulse_pre={g.pulse_pre};", "samples (x2) before the trigger, [5, 1020]"),
           line(f"pulse_post={g.pulse_post};", "samples (x2) after the trigger, [10, 15000]"),
           line(f"ctrlmode={g.ctrlmode};", "0: software start (no sync), 3: first-trigger start (multi-board sync, waits <= 10 s)"),
           line(f"trigmode={g.trigmode};", "0: self, 1: external (LED), 2: external (physics), 3: software"),
           line(f"trig_pre={g.trig_pre};", "unit 16 ns, max 4000 (64 us)"),
           line(f"trig_post={g.trig_post};", "unit 1024 ns, max 0xFFFF (67 ms)"),
           line(f"daqruntime={g.daqruntime};", "run length in seconds"),
           line(f"multiThread={g.multiThread};", "1: a reading thread per board and a writer thread, 0: the boards in turn"),
           *([line(f"runNumber={int(run_number)};", "this run's number, given by the server (a folder per run)")]
             if run_number is not None else []),
           "};",
           "",
           "board_config = ("]
    groups = []
    for n, b in enumerate(cfg.boards):
        role = "trigger master: its TRIG2 feeds the next board's TRIG1" if n == 0 else f"board {n + 1} in the chain"
        rows = [f"{{   # {role}",
                line(f"brdID={b.brdID};"),
                line(f"IP={quoted(b.IP)};", f"card address {b.address}"),
                line(f"channelenable=0x{b.channelenable:02X};", "bit X = 1: channel X is read out"),
                line(f"pulsePolarity=0x{b.pulsePolarity:02X};", "bit X = 0: negative, 1: positive pulses")]
        rows += [line(f"ch{c}_threshold={t};", "counts from the channel's baseline (not an ADC level), 1 unit ~ 0.11 mV"
                      if c == 0 else "") for c, t in enumerate(b.thresholds)]
        if b.pulse_lim is not None:     # only when set: a file without it is written as before
            rows.append(line(f"pulse_lim={int(b.pulse_lim)};", "record limit, pairs of samples; library default 32500"))
        groups.append("\n".join(rows) + "\n}")
    out.append(",\n".join(groups))
    out.append(");")
    return "\n".join(out) + "\n"


def save_config(cfg: DaqConfig, path: str, note: str = "", header=(), origin: str = "XIAOLAB DAQ GUI",
                run_number: int | None = None) -> None:
    """Write the configuration at once (a reader sees the old file or the new one). The temporary file is a new
    file with a name no one can guess, never one through a link someone put there: NAME.conf next to the data
    lives in a folder the whole group can write (C17, A2). A failed write leaves no temporary file behind."""
    import tempfile
    text = config_to_text(cfg, origin, note, header, run_number)
    folder = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(dir=folder, prefix="." + os.path.basename(path) + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)   # a crash never leaves a half-written file
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


# ---- checking ----

@dataclass
class Problem:
    level: str      # "error" stops a run; "warning" does not
    where: str      # e.g. "global.pulse_pre", "board 3.IP"
    message: str


_IP_PART = re.compile(r"0|[1-9][0-9]{0,2}")         # ASCII digits only: \d also takes "٣" or "３" (B19)


def valid_ip_suffix(ip: str) -> bool:
    """testDAQ's rule: exactly "X.Y", numbers 0-255 without leading zeros."""
    parts = ip.split(".")
    return len(parts) == 2 and all(_IP_PART.fullmatch(p) and int(p) <= 255 for p in parts)


# testDAQ runs "cd " + rawdataFileDir + " ; ls -tr run*.dat" through the shell (testDAQ.cpp:340): a blank cuts the
# folder short (every run becomes run00000), and ; $( ) ` & | < > run a command as the service account (C14)
SHELL_UNSAFE = re.compile(r"""[\s;&|$`\\"'<>(){}\[\]*?!#~^\x00-\x1f\x7f]""")


# ---- a folder per run: <raw data folder>/runNNNNN/dat (.dat and .conf) and runNNNNN/root (.root) ----
RUN_FOLDER = re.compile(r"run\d{5,}(?:_\d{8}_\d{6})?")      # runNNNNN; a number of two old runs: + its start
RUN_NAME = re.compile(r"run(\d+)(?:_file\d+_|_\d{8}_\d{6}$|$)")


def data_folders(path: str) -> tuple[str, str]:
    """(the folder of a data file's .dat and .conf, the folder of its .root files): runNNNNN/dat and
    runNNNNN/root for a file in a run folder, else the file's own folder for both (one folder for every run)."""
    folder = os.path.dirname(os.path.abspath(path))
    run = os.path.dirname(folder)
    if os.path.basename(folder) in ("dat", "root") and RUN_FOLDER.fullmatch(os.path.basename(run)):
        return os.path.join(run, "dat"), os.path.join(run, "root")
    return folder, folder


def run_folder_of(path: str) -> str | None:
    """The folder of a run (runNNNNN, or a dated twin) that path is or lies in, by the names on the path (the outermost
    one), else None. A raw data folder there makes the new runs inside that run (1.4, B2)."""
    parts = os.path.normpath(path).split(os.sep)
    for k, part in enumerate(parts):
        if RUN_FOLDER.fullmatch(part):
            return os.sep.join(parts[:k + 1])
    return None


def next_run_number(folder: str) -> int:
    """1 + the highest run number in the raw data folder: its run folders (runNNNNN) and the run files in it and
    one or two folders down (runNNNNN/dat, or an older folder holding every run, such as raw/); 0 if there is none.
    The highest, not the newest: a number is never given twice (testDAQ's own choice, the newest .dat file, gave
    a number again when the .dat of the last run had been deleted)."""
    best = -1
    top = os.path.abspath(folder)
    for here, dirs, files in os.walk(top):
        for name in dirs + files:
            m = RUN_NAME.match(name)
            if m:
                best = max(best, int(m.group(1)))
        if os.path.relpath(here, top).count(os.sep) >= 1 and here != top:
            dirs[:] = []                          # runNNNNN/dat is as deep as a run's files lie
    return best + 1


def new_run_folder(folder: str) -> tuple[int, str]:
    """(number, runNNNNN/dat) of a new run in the raw data folder: the next number, its folder made at once (a
    folder already there, e.g. made by hand, moves the number on)."""
    number = next_run_number(folder)
    while True:
        run = os.path.join(folder, f"run{number:05d}")
        try:
            os.mkdir(run)
        except FileExistsError:
            number += 1
            continue
        os.mkdir(os.path.join(run, "dat"))
        return number, os.path.join(run, "dat")


def raw_folder(path: str, base: str | None = None) -> str:
    """The raw data folder as testDAQ will use it: a relative one counts from the configuration file's folder (base),
    as the page shows it; the server gives testDAQ the full path (C9: it ran in the run folder, the check looked
    from the server's own folder)."""
    return path if os.path.isabs(path) or not path else os.path.normpath(os.path.join(base or os.getcwd(), path))


def check_config(cfg: DaqConfig, check_paths: bool = True, base: str | None = None) -> list[Problem]:
    """Every reason testDAQ would refuse the file, plus warnings about likely mistakes (base: the folder of the
    configuration file, from which a relative raw data folder counts)."""
    g, out = cfg.global_config, []

    def err(where, msg):
        out.append(Problem("error", where, msg))

    def warn(where, msg):
        out.append(Problem("warning", where, msg))

    for key, spec in GLOBAL_SPECS.items():
        v = getattr(g, key)
        if not spec.lo <= v <= spec.hi:
            err(f"global.{key}", f"{key} = {v} is outside [{spec.lo}, {spec.hi}]")
    for key in ("writeRawFile", "ctrlmode", "trigmode"):
        if not 0 <= getattr(g, key) <= 0xFFFF:
            err(f"global.{key}", f"{key} must be in [0, 0xFFFF]")
    if g.writeRawFile not in (0, 1):
        warn("global.writeRawFile", "writeRawFile is normally 0 or 1")
    if g.multiThread not in (0, 1):
        err("global.multiThread", f"multiThread must be 0 or 1, not {g.multiThread} (testDAQ stops)")
    if g.trigmode not in TRIG_MODES:
        err("global.trigmode", f"trigmode {g.trigmode} is not one of 0-3")
    if g.ctrlmode not in CTRL_MODES:
        warn("global.ctrlmode", f"ctrlmode {g.ctrlmode} is not one of the documented values 0 and 3")
    if g.ctrlmode != 3 and len(cfg.boards) > 1:
        warn("global.ctrlmode", "several boards without ctrlmode 3: the boards do not start on the same trigger")
    folder = raw_folder(g.rawdataFileDir, base)
    if SHELL_UNSAFE.search(g.rawdataFileDir):
        err("global.rawdataFileDir", "the raw data folder must not contain blanks or any of ; & | $ ` \\ \" ' < > ( ) "
            "{ } [ ] * ? ! # ~ ^: testDAQ passes it to the shell")
    elif SHELL_UNSAFE.search(folder):   # the folder testDAQ is given: a relative one from the configuration's folder (B14)
        err("global.rawdataFileDir", f"the raw data folder, counted from the configuration file's folder, is {folder}: "
            "it must not contain blanks or any of ; & | $ ` \\ \" ' < > ( ) { } [ ] * ? ! # ~ ^, as testDAQ passes it "
            "to the shell; give a full path without them")
    elif check_paths and not os.path.isdir(folder) and g.writeRawFile:
        err("global.rawdataFileDir", f"folder {folder} does not exist (testDAQ stops)")
    elif check_paths and not os.path.isdir(folder):     # the web server gives testDAQ a folder of its own then
        warn("global.rawdataFileDir", f"folder {folder} does not exist: no matter while the .dat file is not written")
    elif check_paths and g.writeRawFile and not os.access(folder, os.W_OK):
        err("global.rawdataFileDir", f"folder {folder} is not writable")
    run = run_folder_of(folder)
    if run is not None:     # e.g. a run's own NAME.conf used as the configuration (1.4, B2)
        (err if g.writeRawFile else warn)(
            "global.rawdataFileDir",
            f"the raw data folder {folder} is inside the folder of run {os.path.basename(run)}: new runs would be made "
            f"inside that run, where the live analysis and the cleanup do not look; take {os.path.dirname(run) or '.'} "
            "as the raw data folder")

    if not cfg.boards:
        err("boards", "no board in board_config")
    ids, ips, unreachable, low = {}, {}, [], []
    for n, b in enumerate(cfg.boards, 1):
        where = f"board {n}"
        if not 1 <= b.brdID <= 999:
            err(f"{where}.brdID", f"brdID {b.brdID} is outside [1, 999]")
        if b.brdID in ids:
            err(f"{where}.brdID", f"brdID {b.brdID} is also used by board {ids[b.brdID]}")
        ids.setdefault(b.brdID, n)
        if not valid_ip_suffix(b.IP):
            err(f"{where}.IP", f'IP "{b.IP}" must look like "63.19" (card 192.168.63.19)')
        if b.IP in ips:
            err(f"{where}.IP", f"IP {b.IP} is also used by board {ips[b.IP]}")
        ips.setdefault(b.IP, n)
        for key in ("channelenable", "pulsePolarity"):
            if not 0 <= getattr(b, key) <= 0xFF:
                err(f"{where}.{key}", f"{key} must be an 8-bit mask (0x00-0xFF)")
        for c, t in enumerate(b.thresholds):
            if t < 0:
                err(f"{where}.ch{c}_threshold",
                    f"ch{c}_threshold {t} is negative: a threshold counts from the baseline in the pulse's direction, "
                    f"which 'positive pulse' (pulsePolarity) sets; testDAQ would send {t} as {t & 0xFFFF}")
            elif t > THRESHOLD_SPEC.hi:
                err(f"{where}.ch{c}_threshold", f"ch{c}_threshold {t} is outside [0, 65535]")
            elif t >= THRESHOLD_UNREACHABLE and b.channelenable >> c & 1:
                unreachable.append((n, c, t))
            elif t < THRESHOLD_LOW and b.channelenable >> c & 1:
                low.append((n, c, t))
        if b.pulse_lim is not None and not PULSE_LIM_SPEC.lo <= b.pulse_lim <= PULSE_LIM_SPEC.hi:
            err(f"{where}.pulse_lim", f"pulse_lim = {b.pulse_lim} is outside [{PULSE_LIM_SPEC.lo}, {PULSE_LIM_SPEC.hi}] "
                "(testDAQ stops)")
        # a record ends after 2 * pulse_lim - 10 samples (2026-12-28: 2000 gave 3990, 1200 gave 2390): a limit below the
        # window cuts every record of the board, each counted as short, and the Check said nothing (A8, B9); one that
        # ends the records before the trigger leaves no pulse in them at all (the senior, 2026-12-31: 25 or less today)
        elif b.pulse_lim is not None and b.channelenable and cfg.window_samples > 2 * b.pulse_lim - 10:
            n, pre = 2 * b.pulse_lim - 10, 2 * cfg.global_config.pulse_pre
            warn(f"{where}.pulse_lim", f"pulse_lim = {b.pulse_lim} ends every record after {n} samples, "
                 + (f"before the trigger (the first {pre} samples, 2 × pulse_pre, come before it): the records of this "
                    "board hold only baseline, no pulse" if n <= pre else
                    f"before the end of the window of {cfg.window_samples} samples (2 × pulse_pre + 2 × pulse_post + "
                    "2): every record of this board would be cut there and counted as short"))
        if b.channelenable == 0:
            warn(f"{where}.channelenable", "no channel enabled: testDAQ skips this board's data")
    if unreachable and g.trigmode in (0, 2):        # one warning for all of them: the same mistake
        n, c, t = unreachable[0]
        some = ", ".join(f"board {n} ch{c} = {t}" for n, c, t in unreachable[:3])
        more = f" and {len(unreachable) - 3} more" if len(unreachable) > 3 else ""
        warn(f"board {n}.ch{c}_threshold",
             f"{len(unreachable)} threshold{'s' if len(unreachable) > 1 else ''} of {THRESHOLD_UNREACHABLE} or more "
             f"({some}{more}): a threshold counts from the channel's baseline, near the middle of the ADC range "
             f"0–16383, so baseline ± that lies outside the range and the channel can never trigger. A threshold is "
             f"a distance in ADC counts (100 = about 11 mV), not an ADC level")
    if low and g.trigmode in (0, 2):                # also one warning for all of them (1.3, B4)
        n, c, t = low[0]
        some = ", ".join(f"board {n} ch{c} = {t}" for n, c, t in low[:3])
        more = f" and {len(low) - 3} more" if len(low) > 3 else ""
        warn(f"board {n}.ch{c}_threshold",
             f"{len(low)} threshold{'s' if len(low) > 1 else ''} below {THRESHOLD_LOW} ({some}{more}): the noise is "
             f"about 2–3 counts (σ), so such a channel triggers on noise, with a flood of data and dead time")
    return out
