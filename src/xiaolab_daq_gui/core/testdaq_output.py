"""Turning the lines testDAQ prints into the state of the run and of every board.

The patterns are the cout statements of testDAQ.cpp (ad9694daqtrigchain), including the
clean-stop messages added on 2026-11-05. testDAQ handles the boards in configuration order:
for board j it opens the card, checks the firmware date, prints "setting para", then
"configuring para", then " my_ad9694[j].getStatus = <n>" (2 means configured). It starts the
boards in reverse order, so that the master (the first board) starts last.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from xiaolab_daq_gui.core.daqconfig import DaqConfig

_NUM = r"[-+]?(?:\d+\.?\d*(?:[eE][-+]?\d+)?|nan|inf)"
PATTERNS = {
    "config_file": re.compile(r"^Reading configuration from: (?P<path>.+)$"),
    "n_boards": re.compile(r"^Found (?P<n>\d+) boards in configuration"),
    "last_run": re.compile(r"^runNum (?P<n>-?\d+)\s*$"),
    "lib_version": re.compile(r"^lib ver = (?P<ver>.*)$"),
    "link_timeout": re.compile(r"^(?P<ip>\d+\.\d+\.\d+\.\d+) connection timeouted"),
    "tcp_reset_failed": re.compile(r"^failed to reset tcp/ip"),
    "error_message": re.compile(r"^error Message = (?P<msg>.*)$"),
    "not_connected": re.compile(r"board is not connected"),
    "fw_unexpected": re.compile(r"^board (?P<ip>\S+) FW is unexpected! (?P<fw>.*)$"),
    "setting_para": re.compile(r"^setting para"),
    "master": re.compile(r"^(?P<ip>\S+) is board Master"),
    "configuring": re.compile(r"^configuring para"),
    "status": re.compile(r"my_ad9694\[j\]\.getStatus = (?P<status>\d+)"),
    "not_configured": re.compile(r"board is not configured correctly"),
    "readback_failed": re.compile(r"^read-back check FAILED"),     # the record limit's check (v1.0.41), of this card
    "run_not_started": re.compile(r"board run not started due to preivous error! SIP (?P<ip>\S+)"),
    "board_running": re.compile(r"^brd (?P<ip>\S+) running =(?P<running>\d)"),
    "waiting_trigger": re.compile(r"^waited (?P<s>\d+) second, still no first ext trigger"),
    "run_started": re.compile(rf"^run started due to first ext trigger within (?P<s>{_NUM}) sec"),
    "no_first_trigger": re.compile(r"^not yet received first ext trigger"),
    "stop_before_trigger": re.compile(r"^stop requested before the first trigger"),
    "trigger_mode": re.compile(r"^trgmode (?P<mode>\d+)"),
    # the name ends with the .dat of its last part: the board library's own output (debugLevel 4 and more, a thread per
    # board, not under testDAQ's lock) can come right after it, before the line's end (A4); no .dat: the whole rest
    "data_file": re.compile(r"^data file (?P<path>.+?\.dat(?=[^/]*$)|.+?(?=\s*$))"),
    # testDAQ ends the run (exit code 1) after these; they come while it runs, where error-like lines are not kept (A3)
    "file_error": re.compile(r"^error: cannot open data file "),
    "wrong_event_size": re.compile(r"^wrong eventSize"),
    "fpga_version": re.compile(r"^FPGA ver=0x(?P<ver>[0-9a-fA-F]+)"),
    "progress": re.compile(rf"^t (?P<t>\d+) s\s+bandwidth (?P<bw>{_NUM}) MB/s\s+nEvtTot (?P<n>\d+)"),
    "stop_requested": re.compile(r"^stop requested at t (?P<t>\d+) s"),
    "closing_file": re.compile(r"^closing file"),
    "run_time": re.compile(rf"^daq run time (?P<t>\d+) evtTime_max (?P<tmax>{_NUM}) sec"),
    "channel_rate": re.compile(rf"^ch (?P<chid>\d+) rate (?P<rate>{_NUM}) Hz\s+tmax (?P<tmax>{_NUM})"
                               rf"\s+tbusy (?P<tbusy>{_NUM}) sec"),
}
# lines shown as errors in the log
ERROR_HINTS = re.compile(r"error|fail|timeouted|unexpected|not connected|not configured|doesnot exist|"
                         r"duplicate|out of range|wrong eventSize|not yet received|invalid|missing brdID|"
                         r"missing IP|cannot|not started|writing is slower than reading", re.IGNORECASE)


PATHS = re.compile(r"(?:\.{0,2}/|~/)[^\s:;,'\"]*|\S+\.(?:dat|root|conf|log|txt)\b")


def is_error_line(line: str) -> bool:
    """A line that says something went wrong. The words are looked for outside of paths, and not in the command
    line the server writes first ("$ testDAQ -c ..."): a folder named failed_runs or error_tests made every line
    that names it an error, and a failed run's first 'errors' were paths (S8)."""
    text = line.strip()
    if text.startswith("$ "):
        return False
    return bool(ERROR_HINTS.search(PATHS.sub(" ", text)))


@dataclass
class BoardState:
    index: int
    brdID: int
    address: str
    master: bool
    state: str = "waiting"      # waiting, configuring, configured, running, error, closed
    message: str = ""
    fw: str = ""


@dataclass
class RunState:
    phase: str = "starting"     # starting, configuring, waiting, running, stopping, finished, failed
    boards: list[BoardState] = field(default_factory=list)
    t: int = 0
    bandwidth: float = math.nan
    events: int = 0
    data_files: list[str] = field(default_factory=list)
    last_run_number: int | None = None
    lib_version: str = ""
    fpga_version: str = ""
    errors: list[str] = field(default_factory=list)
    channel_rates: dict[int, tuple[float, float, float]] = field(default_factory=dict)
    run_time: int | None = None
    evt_time_max: float | None = None
    stop_requested: bool = False
    exit_code: int | None = None

    @property
    def next_run_number(self) -> int | None:
        return None if self.last_run_number is None else self.last_run_number + 1


class OutputParser:
    def __init__(self, cfg: DaqConfig):
        self.state = RunState(boards=[BoardState(n, b.brdID, b.address, n == 0)
                                      for n, b in enumerate(cfg.boards)])
        self._by_ip = {b.address: b for b in self.state.boards}
        self._opened = -1           # index of the last board that printed "setting para"
        self._configuring = False   # between "configuring para" and its status line
        self._failed = None         # the card whose status line said it is not configured: the error lines
                                    # that follow are its own (C7: they went to the next card)

    def _board(self, ip: str | None = None) -> BoardState | None:
        if ip is not None:
            return self._by_ip.get(ip)
        index = self._opened if self._configuring else self._opened + 1
        return self.state.boards[index] if 0 <= index < len(self.state.boards) else None

    def _fail(self, board: BoardState | None, message: str) -> None:
        self.state.errors.append(message)
        if board is not None:
            board.state, board.message = "error", message

    def feed(self, line: str) -> str | None:
        """Update the state from one line; returns the name of the pattern it matched."""
        s, text = self.state, line.strip()
        for name, pattern in PATTERNS.items():
            m = pattern.search(text)
            if m:
                break
        else:
            if is_error_line(text) and s.phase in ("starting", "configuring"):
                s.errors.append(text)
            return None

        if name == "last_run":
            s.last_run_number = int(m["n"])
        elif name == "lib_version":
            s.lib_version = m["ver"].strip()
        elif name == "link_timeout":
            self._fail(self._board(m["ip"]), "no answer from the card (link timeout)")
        elif name == "tcp_reset_failed":
            self._fail(None, "failed to reset the TCP connection")
        elif name == "error_message":
            self._fail(self._failed or self._board(), m["msg"].strip() or "error")
        elif name in ("not_connected", "not_configured"):
            board = self._failed or self._board()
            if board is not None and board.state != "error":    # a card in error keeps its own message
                self._fail(board, text)
        elif name == "fw_unexpected":
            board = self._board(m["ip"])
            if board is not None:
                board.fw = m["fw"].strip()
            self._fail(board, f"unexpected firmware {m['fw'].strip()}")
        elif name == "setting_para":
            s.phase = "configuring"
            self._failed = None
            self._opened += 1
            # this card: testDAQ prints "setting para", "configuring para" and the status line for the same card
            # (it marked the next card, as _board() counts one more outside "configuring para")
            board = self.state.boards[self._opened] if self._opened < len(self.state.boards) else None
            if board is not None:
                board.state = "configuring"
        elif name == "configuring":
            self._configuring = True
        elif name == "status":
            board = self._board()
            self._configuring = False
            if board is not None and m["status"] == "2":
                board.state = "configured"
            elif board is not None:             # not configured: this card, whatever the next lines say
                self._failed = board
                self._fail(board, f"not configured (status {m['status']})")
        elif name == "readback_failed":     # testDAQ checks a card right after its status line (A5: it stayed configured)
            n = self._opened
            self._fail(self.state.boards[n] if 0 <= n < len(self.state.boards) else None, text)
        elif name == "run_not_started":
            self._fail(self._board(m["ip"]), "run not started")
        elif name == "board_running":
            s.phase = "waiting"
            board = self._board(m["ip"])
            if board is not None and board.state != "error":
                board.state = "running" if m["running"] == "1" else "configured"
        elif name == "run_started" or name == "trigger_mode":
            if s.phase not in ("stopping",):
                s.phase = "running"
            for b in s.boards:
                if b.state in ("configured", "waiting"):
                    b.state = "running"
        elif name == "no_first_trigger":
            self._fail(None, "no first trigger within 10 s")
        elif name in ("stop_before_trigger", "stop_requested"):
            s.phase, s.stop_requested = "stopping", True
            if name == "stop_requested":
                s.t = int(m["t"])
        elif name == "data_file":
            s.data_files.append(m["path"])
        elif name in ("file_error", "wrong_event_size"):    # the reason of the run's exit code 1 (A3)
            s.errors.append(text)
        elif name == "fpga_version":
            s.fpga_version = "0x" + m["ver"]
        elif name == "progress":
            if s.phase not in ("stopping",):
                s.phase = "running"
            s.t, s.bandwidth, s.events = int(m["t"]), float(m["bw"]), int(m["n"])
        elif name == "run_time":
            s.run_time, s.evt_time_max = int(m["t"]), float(m["tmax"])
        elif name == "channel_rate":
            s.channel_rates[int(m["chid"])] = (float(m["rate"]), float(m["tmax"]), float(m["tbusy"]))
        return name

    def finish(self, exit_code: int) -> RunState:
        """testDAQ has ended with exit_code."""
        s = self.state
        s.exit_code = exit_code
        if exit_code == 0:
            s.phase = "finished"
            for b in s.boards:
                if b.state != "error":
                    b.state = "closed"
        else:
            s.phase = "failed"
            if not s.errors:
                s.errors.append(f"testDAQ ended with exit code {exit_code}")
        return s
