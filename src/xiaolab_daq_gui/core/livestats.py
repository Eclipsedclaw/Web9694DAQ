"""Counters per channel while a run is going: waveforms, rate, short and missing waveforms, tbusy.

The same rules as analyze_baseline.py (SJTU_TOFmeter/DAQ_YY/scripts):
- a waveform is short when it has fewer samples than the full window, 2*pulse_pre + 2*pulse_post + 2;
- all channels of a board share the trigger time tag (ttt), so the distinct ttt values of a board
  are its triggers, and an enabled channel without a record for one of them is missing.
A trigger is only counted as missing once `settle` newer triggers of its board have arrived,
because testDAQ may still deliver the other channels of a recent trigger.
Per board: its triggers (in self-trigger mode too: the distinct ttt values of its channels, each looked for among
the board's newest TRIGGER_MEMORY), the trigger rate over the whole run and over the newest 10 s of trigger times, and
when its newest trigger was read.
"""

from __future__ import annotations

import math
import time
from collections import deque
from dataclasses import dataclass, field

from xiaolab_daq_gui.core.daqconfig import DaqConfig
from xiaolab_daq_gui.core.rawstream import Record

TTT_SECONDS = 2e-9    # ttt ticks
RATE_WINDOW_S = 10.0  # the recent trigger rate: over the newest 10 s of trigger times,
RATE_WINDOW_MAX = 4000  # and at most this many triggers
# Without missing counts (self-trigger mode) a record's ttt is looked for among the newest this many trigger times of its
# board (A6: among the newest `settle` = 4, and records of two channels at the same tick that came further apart, e.g. a
# board's block of one channel, then of another, counted one trigger twice). A block of a board is at most 1 MiB:
# 3400 records of the lab's 142 samples; two blocks fit.
TRIGGER_MEMORY = 8192


@dataclass
class ChannelStats:
    chid: int
    expected: bool = True       # channel enabled in the configuration
    waveforms: int = 0
    short: int = 0
    long: int = 0
    missing: int = 0
    first_ttt: int | None = None
    last_ttt: int | None = None
    last_nsamps: int = 0
    last_tbusy: int = 0
    tbusy_rises: int = 0
    last_trigger: int | None = None
    last_samples: object = field(default=None, repr=False, compare=False)   # of the newest waveform
    _moments: tuple | None = field(default=None, repr=False, compare=False)

    # the newest waveform's mean and sigma, worked out when shown: for every waveform they took 20 of the 22 us
    # that counting one takes, in the server's event loop (C2: run 50 blocked the server for 33 s)
    def _moments_now(self) -> tuple[float, float]:
        if self._moments is None or self._moments[0] is not self.last_samples:
            a = self.last_samples
            mean, std = (float(a.mean()), float(a.std())) if a is not None and len(a) else (math.nan, math.nan)
            self._moments = (a, mean, std)
        return self._moments[1], self._moments[2]

    @property
    def last_mean(self) -> float:
        return self._moments_now()[0]

    @property
    def last_std(self) -> float:
        return self._moments_now()[1]

    @property
    def rate_hz(self) -> float:
        """Waveforms per second from the trigger time tags (not from when the GUI read them)."""
        if self.waveforms < 2 or self.last_ttt is None or self.last_ttt <= self.first_ttt:
            return math.nan
        return (self.waveforms - 1) / ((self.last_ttt - self.first_ttt) * TTT_SECONDS)


@dataclass
class BoardStats:
    triggers: int = 0
    first_ttt: int | None = None
    last_ttt: int | None = None
    last_seen: float | None = None      # time.monotonic() when its newest trigger was read
    recent: deque = field(default_factory=lambda: deque(maxlen=RATE_WINDOW_MAX))

    def note(self, ttt: int) -> None:
        self.triggers += 1
        if self.first_ttt is None:
            self.first_ttt = ttt
        self.last_ttt = ttt
        self.last_seen = time.monotonic()
        self.recent.append(ttt)
        while (ttt - self.recent[0]) * TTT_SECONDS > RATE_WINDOW_S:
            self.recent.popleft()

    @property
    def rate_hz(self) -> float:
        """Triggers per second over the whole run, from the trigger time tags."""
        if self.triggers < 2 or self.last_ttt <= self.first_ttt:
            return math.nan
        return (self.triggers - 1) / ((self.last_ttt - self.first_ttt) * TTT_SECONDS)

    @property
    def recent_rate_hz(self) -> float:
        """Triggers per second over the newest 10 s of trigger times."""
        r = self.recent
        if len(r) < 2 or r[-1] <= r[0]:
            return math.nan
        return (len(r) - 1) / ((r[-1] - r[0]) * TTT_SECONDS)


class LiveStats:
    def __init__(self, cfg: DaqConfig | None, settle: int = 4, full_length: int | None = None,
                 expected: dict[int, set[int]] | None = None, count_missing: bool | None = None):
        """cfg: the configuration the data were taken with. Without one (a file with no run record), give the
        full record length, the channels of each board and whether its channels share triggers instead."""
        self.full_length = cfg.window_samples if full_length is None else full_length
        # a channel without a waveform of a trigger is missing only where every channel read out records every
        # trigger: trigger modes 1 and 3; in self-trigger mode (0) each channel triggers alone, and in mode 2 only
        # the channels over their threshold are read out (C5: every quiet channel counted as missing)
        self.count_missing = (cfg.global_config.trigmode in (1, 3) if count_missing is None else count_missing)
        self.shared = cfg.global_config.trigmode != 0 if cfg is not None and count_missing is None else self.count_missing
        self.settle = settle
        self.expected = (expected if expected is not None else
                         {b.brdID: {b.channel_id(c) for c in b.enabled_channels()} for b in cfg.boards})
        self.channels: dict[int, ChannelStats] = {}
        for chids in self.expected.values():
            for chid in sorted(chids):
                self.channels[chid] = ChannelStats(chid)
        self.boards = {brd: BoardStats() for brd in self.expected}   # in the order of the configuration
        self._recent = {brd: deque() for brd in self.expected}     # [ttt, trigger number, set of chids]
        self._known = {brd: ({}, deque()) for brd in self.expected}  # without missing counts: ttt -> trigger number,
                                                                     # and the ttt in the order they came (A6)
        self.unknown_records = 0                                   # from boards not in the configuration

    def add(self, rec: Record) -> int | None:
        """Count one record; returns its trigger number on its board (None in self-trigger mode)."""
        st = self.channels.get(rec.chid)
        if st is None:
            st = self.channels[rec.chid] = ChannelStats(rec.chid, expected=False)
        st.waveforms += 1
        if rec.nsamps < self.full_length:
            st.short += 1
        elif rec.nsamps > self.full_length and self.count_missing:
            st.long += 1        # in self-trigger mode longer waveforms are normal
        if st.first_ttt is None:
            st.first_ttt = rec.ttt
        st.last_ttt = rec.ttt
        if rec.tbusy > st.last_tbusy and st.waveforms > 1:
            st.tbusy_rises += 1
        st.last_tbusy = rec.tbusy
        st.last_nsamps = rec.nsamps
        if rec.samples is not None and rec.nsamps:
            st.last_samples = rec.samples
        trigger = self._trigger_of(rec)
        if not self.shared:                 # self-trigger: a board's channels do not share trigger numbers
            trigger = None
        st.last_trigger = trigger
        return trigger

    def _trigger_of(self, rec: Record) -> int | None:
        brd = rec.brdID
        if brd not in self._recent:
            self.unknown_records += 1
            return None
        if not self.count_missing:          # nothing to settle: a longer memory, looked up at once (A6)
            known, order = self._known[brd]
            number = known.get(rec.ttt)
            if number is None:
                board = self.boards[brd]
                number = known[rec.ttt] = board.triggers
                board.note(rec.ttt)
                order.append(rec.ttt)
                if len(order) > TRIGGER_MEMORY:
                    del known[order.popleft()]
            return number
        recent = self._recent[brd]
        for item in recent:
            if item[0] == rec.ttt:
                item[2].add(rec.chid)
                return item[1]
        board = self.boards[brd]
        number = board.triggers
        board.note(rec.ttt)
        recent.append([rec.ttt, number, {rec.chid}])
        while len(recent) > self.settle:
            self._settle(brd, recent.popleft())
        return number

    def _settle(self, brd: int, item) -> None:
        if not self.count_missing:
            return
        for chid in self.expected[brd] - item[2]:
            self.channels[chid].missing += 1

    def finish(self) -> None:
        """The run is over: count the recent triggers too."""
        for brd, recent in self._recent.items():
            while recent:
                self._settle(brd, recent.popleft())

    def totals(self) -> dict[str, int]:
        chans = self.channels.values()
        return {"waveforms": sum(c.waveforms for c in chans),
                "short": sum(c.short for c in chans),
                "long": sum(c.long for c in chans),
                "missing": sum(c.missing for c in chans),
                # of the master card, the first of the configuration (in self-trigger mode each card has its own);
                # a master that reads out no channel sends no waveform: then the first card that does (C19)
                "triggers": next((self.boards[b].triggers for b, chids in self.expected.items() if chids),
                                 next((b.triggers for b in self.boards.values()), 0)),
                "channels_with_problems": sum(bool(c.short or c.long or c.missing) for c in chans)}
