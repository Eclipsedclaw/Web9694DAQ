"""Data files for the page: browsing the data folders, and waveforms and counts of ROOT and .dat files.

Only files inside the data folders can be opened: the raw data folder of the configuration, the save
folder of the runs, and the folders added in the settings. The server reads them as the service account,
so this keeps users to the data and away from everything else that account can read.

A file is compared with the settings it was taken with: the testdaq.conf in the folder of the run that wrote
it (RunRecords), or the NAME.conf kept next to it, not the server's configuration of today, which may have
another record length.
"""

from __future__ import annotations

import io
import json
import math
import os
import stat
import threading
import time
from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass, replace

import numpy as np

from xiaolab_daq_gui import __version__
from xiaolab_daq_gui.core.daqconfig import (ADC_MAX, BASELINE_SAMPLES, CHANNELS, SAMPLE_NS, DaqConfig, data_folders, load_config,
                                             read_note)
from xiaolab_daq_gui.core.eventbuild import cards_apart, event_window, group as group_events
from xiaolab_daq_gui.core.livestats import TTT_SECONDS, LiveStats
from xiaolab_daq_gui.core.rawstream import Record, StreamError
from xiaolab_daq_gui.core.rootfile import RootFormatError, open_data_file

DATA_SUFFIXES = (".dat", ".root")
MAX_BINS = 4000
MAX_FULL = 65536        # full=1: every sample of a channel, at most this many
CACHE_WAVEFORMS = 20_000_000        # the open files hold at most this many waveforms together (A7: ~2 GB at most)
OPENING_AT_ONCE = 2                 # files read for the first time at once
EXPORT_MAX_EVENTS = 100_000         # a text export of events: at most this many events ...
EXPORT_MAX_SAMPLES = 20_000_000     # ... and samples


class FileAccessError(PermissionError):
    """A path outside the data folders, or one that is not a data file."""


def whole_computer(path: str) -> bool:
    """path is / once resolved: also "//" and /proc/self/root, which abspath keeps (D12: the "never /" rule of the data
    folders, A23, compared abspath), and a path that cannot be resolved (a link of another account's process)."""
    try:
        return os.path.realpath(path) == "/"
    except OSError:
        return True


BROWSE_LIMIT = 5000


def browse(path: str, hidden: bool = False) -> dict:
    """Any folder the service account can read, for operators choosing a configuration file, a program or a
    folder (not the data folders' chooser above, which keeps everyone to the data): its folders and files, the
    names starting with "." only with hidden, at most BROWSE_LIMIT. The path of a file gives its folder, with
    that file in "file"."""
    folder = os.path.abspath(os.path.expanduser(path or "~"))
    picked = None
    if os.path.isfile(folder):
        folder, picked = os.path.dirname(folder), os.path.basename(folder)
    if not os.path.exists(folder):
        raise FileNotFoundError(f"{folder} does not exist")
    if not os.path.isdir(folder):
        raise ValueError(f"{folder} is not a folder")
    entries = []
    try:
        with os.scandir(folder) as it:
            for e in it:
                if e.name.startswith(".") and not hidden:
                    continue
                try:
                    st = e.stat()                       # through links: a link to a folder is a folder
                except OSError:
                    continue
                if stat.S_ISDIR(st.st_mode):
                    entries.append({"name": e.name, "kind": "folder", "mtime": st.st_mtime})
                else:
                    entries.append({"name": e.name, "kind": "file", "size": st.st_size, "mtime": st.st_mtime,
                                    "exec": bool(st.st_mode & 0o111) and os.access(e.path, os.X_OK)})
    except PermissionError:
        raise PermissionError(f"the server may not read the folder {folder}") from None
    entries.sort(key=lambda x: (x["kind"] != "folder", x["name"].lower()))
    return {"folder": folder, "parent": os.path.dirname(folder) if folder != "/" else None, "file": picked,
            "entries": entries[:BROWSE_LIMIT], "more": max(0, len(entries) - BROWSE_LIMIT)}


def envelope(samples: np.ndarray, x0: int = 0, x1: int | None = None, bins: int = 800,
             decimals: int | None = None) -> dict:
    """The samples from x0 to x1 for a plot `bins` points wide.

    Short enough: every sample ("raw": sample k is at x0 + k). Longer: per bin of `step` samples its
    lowest and highest sample, in the order they come ("envelope": both at x0 + (k + 0.5) * step for bin
    k), so that one sample out of thousands, a spike, still shows. decimals: values rounded to so many decimals
    (a mean of records, v1.0.39), else whole ADC counts."""
    n_all = len(samples)
    x0 = max(0, min(int(x0), n_all))
    x1 = n_all if x1 is None else max(x0, min(int(x1), n_all))
    part = np.asarray(samples[x0:x1])
    bins = max(16, min(int(bins), MAX_BINS))
    if len(part) <= 2 * bins:
        return {"mode": "raw", "x0": x0, "step": 1, "y": _values(part, decimals)}
    step = math.ceil(len(part) / bins)
    full = len(part) // step
    rows = part[:full * step].reshape(full, step)
    ys = [_ordered_extremes(rows)]
    if len(part) > full * step:                     # the last, shorter bin
        ys.append(_ordered_extremes(part[full * step:].reshape(1, -1)))
    return {"mode": "envelope", "x0": x0, "step": step, "y": _values(np.concatenate(ys), decimals)}


def _values(a: np.ndarray, decimals: int | None) -> list:
    return a.astype(int).tolist() if decimals is None else np.round(np.asarray(a, dtype=float), decimals).tolist()


def _ordered_extremes(rows: np.ndarray) -> np.ndarray:
    lo_i, hi_i = rows.argmin(axis=1), rows.argmax(axis=1)
    idx = np.arange(len(rows))
    lo, hi = rows[idx, lo_i], rows[idx, hi_i]
    first = np.where(lo_i <= hi_i, lo, hi)
    second = np.where(lo_i <= hi_i, hi, lo)
    return np.stack([first, second], axis=1).ravel()


def reference_lines(cfg: DaqConfig | None, brd_id: int, c: int) -> dict:
    """Where the trigger and the threshold sit in a record, from the configuration the data were taken with
    (none without one): the trigger at sample 2*pulse_pre (pulse_pre counts pairs of samples before the
    trigger or the threshold crossing); the threshold relative to the baseline, below it for negative pulses
    and above for positive ones (pulsePolarity bit = 1), in ADC counts (1 unit ~ 0.11 mV, one ADC count);
    trigger modes 0 and 2 use it, 1 and 3 do not."""
    if cfg is None:
        return {"trigger_at": None, "threshold": None, "threshold_used": False}
    board = cfg.board_by_id(brd_id)
    threshold = None
    if board is not None:
        threshold = board.thresholds[c] * (1 if board.pulsePolarity >> c & 1 else -1)
    return {"trigger_at": 2 * cfg.global_config.pulse_pre, "threshold": threshold,
            "threshold_used": cfg.global_config.trigmode in (0, 2)}


def measure(samples: np.ndarray, x0: int, x1: int, baseline: float) -> dict:
    """The samples x0 <= k < x1 of one waveform (as many of them as it has): lowest, highest, mean, σ, the
    sample farthest from the baseline (peak, signed, and where), the area against the baseline in ADC·ns, and the
    samples at both edges (first, last), like two cursors."""
    a, b = max(0, int(x0)), min(len(samples), int(x1))
    if b <= a:
        return {"x0": a, "x1": b, "n": 0}
    part = np.asarray(samples[a:b], dtype=float)
    d = part - baseline
    k = int(np.argmax(np.abs(d)))
    num = int if np.issubdtype(np.asarray(samples).dtype, np.integer) else float    # a mean of records: not whole
    return {"x0": a, "x1": b, "n": b - a, "min": num(part.min()), "max": num(part.max()), "mean": float(part.mean()),
            "std": float(part.std()), "peak": float(d[k]), "peak_at": a + k, "area": float(d.sum() * SAMPLE_NS),
            "first": num(part[0]), "last": num(part[-1]), "baseline": float(baseline)}


def channel_view(record: Record | None, samples, enabled: bool, chid: int, trigger, full_length: int,
                 x0: int, x1: int | None, bins: int, lines: dict | None = None,
                 span: tuple[int, int] | None = None, full: bool = False, decimals: int | None = None) -> dict:
    """What a waveform plot shows for one channel; lines: reference_lines(); span: a range to measure; full: every
    sample (at most MAX_FULL) instead of the thinned curve, for the page's own FFT, histograms and means;
    decimals: samples that are a mean of records (v1.0.39), shown with so many decimals."""
    out = {"chid": chid, "ch": (chid - 10000) % 10, "enabled": enabled, "present": record is not None, "trigger": trigger,
           **(lines or {})}
    if record is None:
        return out
    out.update(nsamps=record.nsamps, short=record.nsamps < full_length, full_length=full_length,
               ttt=record.ttt)
    if samples is not None and len(samples):
        s = np.asarray(samples)
        baseline = float(s[:BASELINE_SAMPLES].mean())
        data = ({"mode": "raw", "x0": 0, "step": 1, "y": _values(s[:MAX_FULL], decimals), "cut": len(s) > MAX_FULL}
                if full else envelope(s, x0, x1, bins, decimals))
        lowest, highest = (int(s.min()), int(s.max())) if decimals is None else (round(float(s.min()), decimals),
                                                                                round(float(s.max()), decimals))
        out.update(mean=float(s.mean()), std=float(s.std()), baseline=baseline, minimum=lowest, maximum=highest,
                   data=data)
        if span is not None:
            out["measure"] = measure(s, span[0], span[1], baseline)
    return out


def spectrum_db(arrays: list) -> dict | None:
    """The mean power spectrum of records (newest first), as the page's FFT plot makes it (dsp.js powerSpectrum,
    scaledPower, spectrumDb): each record's mean taken off, a Hann window over its m samples, zeros up to a power
    of 2 (n), |X_k|^2 scaled by (4/m)^2 so that records of several lengths average, the mean over the records in
    dB of full scale (a sine over the whole ADC range is 0 dBFS); freq in MHz. Only the records of the newest one's
    n count, as in the page's Ring; records of 8 samples or fewer, none (the live plot of the newest second, v1.0.39).
    More than SPECTRUM_POINTS frequencies (long records): of each group of neighbours the highest, so a line still shows."""
    use = [np.asarray(a) for a in arrays if a is not None and len(a) > 8]
    if not use:
        return None
    n = 1 << max(1, len(use[0]) - 1).bit_length()          # nextPow2(max(2, m)), as dsp.js
    use = [a for a in use if 1 << max(1, len(a) - 1).bit_length() == n]
    total = np.zeros(n // 2 + 1)
    for m in sorted({len(a) for a in use}):
        x = np.stack([a for a in use if len(a) == m]).astype(float)
        x -= x.mean(axis=1, keepdims=True)
        hann = 0.5 - 0.5 * np.cos(2 * np.pi * np.arange(m) / max(1, m - 1))
        spec = np.fft.rfft(x * hann, n, axis=1)
        total += (spec.real ** 2 + spec.imag ** 2).sum(axis=0) * (4 / m) ** 2
    freq = np.arange(n // 2 + 1) / (n * SAMPLE_NS) * 1000
    db = 20 * np.log10(np.maximum(np.sqrt(total / len(use)) / ((ADC_MAX + 1) / 2), 1e-12))
    if len(db) - 1 > SPECTRUM_POINTS:             # 0 Hz (the page leaves it out) stays apart
        step = -(-(len(db) - 1) // SPECTRUM_POINTS)
        rows = np.concatenate([db[1:], np.full(-(len(db) - 1) % step, -np.inf)]).reshape(-1, step)
        k = 1 + rows.argmax(axis=1) + step * np.arange(len(rows))
        freq, db = np.concatenate([freq[:1], freq[k]]), np.concatenate([db[:1], db[k]])
    return {"freq": np.round(freq, 4).tolist(), "db": np.round(db, 2).tolist(), "n": n, "count": len(use)}


HIST_CODES = 4096       # ADC codes sent for a histogram at most: a wider spread joins codes into bins of `width`
SPECTRUM_POINTS = 4096  # frequencies sent for a spectrum at most (records of 32k samples have 16k)


def sample_histogram(arrays: list) -> dict | None:
    """The sample values of records, counted per ADC code from lo (in bins of `width` codes when they spread over
    more than HIST_CODES), as the page's histogram (dsp.js SampleHistogram) counts them, and their mean and σ
    (v1.0.39)."""
    use = [np.asarray(a) for a in arrays if a is not None and len(a)]
    if not use:
        return None
    values = np.concatenate(use)
    values = (np.rint(values) if values.dtype.kind == "f" else values).astype(np.int64)
    lo, hi = int(values.min()), int(values.max())
    width = max(1, -(-(hi - lo + 1) // HIST_CODES))
    return {"lo": lo, "width": width, "counts": np.bincount((values - lo) // width).tolist(), "records": len(use),
            "n": int(values.size), "mean": float(values.mean()), "std": float(values.std())}


TTT_NS = 2.0            # ttt ticks
YUNITS = ("mv", "adc", "raw")
MV_PER_ADC = 0.11       # one ADC count, as testdaq.conf says (about 0.11 mV)


def trace_view(samples, pre: int, shift_ns: float, t_lo: float | None, t_hi: float | None, bins: int,
               yunit: str, full: bool = False) -> dict:
    """One channel for the combined plot: x in ns from its trigger (sample pre) plus shift_ns, y in yunit (mV or ADC
    counts from its baseline, or raw ADC counts), the samples of the time window [t_lo, t_hi] thinned like envelope().
    full (the live view's Pause, E2): every sample of the window as recorded (whole ADC counts, at most MAX_FULL; "cut"
    says when there were more), not thinned; the page works out the unit itself."""
    if samples is None or not len(samples):
        return {"present": False}
    s = np.asarray(samples)
    first = -pre * SAMPLE_NS + shift_ns                        # the time of sample 0
    i0 = 0 if t_lo is None else max(0, min(len(s), math.floor((t_lo - first) / SAMPLE_NS)))
    i1 = len(s) if t_hi is None else max(i0, min(len(s), math.ceil((t_hi - first) / SAMPLE_NS) + 1))
    base = float(s[:BASELINE_SAMPLES].mean())
    if full:
        return {"present": True, "mode": "raw", "x0_ns": first + i0 * SAMPLE_NS, "step_ns": SAMPLE_NS,
                "y": s[i0:min(i1, i0 + MAX_FULL)].astype(int).tolist(), "baseline": base, "nsamps": int(len(s)),
                "cut": i1 - i0 > MAX_FULL}
    env = envelope(s, i0, i1, bins)
    y = np.asarray(env["y"], dtype=float)
    if yunit == "mv":
        y = np.round((y - base) * MV_PER_ADC, 3)
    elif yunit == "adc":
        y = np.round(y - base, 2)
    return {"present": True, "mode": env["mode"], "x0_ns": first + env["x0"] * SAMPLE_NS, "step_ns": env["step"] * SAMPLE_NS,
            "y": y.tolist(), "baseline": base, "nsamps": int(len(s))}


def combined_view(picks: list, traces: list[tuple[int, int]], pre: int, ref_ttt: int | None, t_lo: float | None,
                  t_hi: float | None, bins: int, yunit: str, align: str, full: bool = False) -> dict:
    """Channels of several boards in one plot. picks: per trace (record or None, samples, enabled, why not). Time 0
    is each channel's trigger (sample pre), or (align "timestamp") the reference's, each channel placed by its
    timestamp against it: the same moment lines up on every board (their clocks start together). full: every sample
    (trace_view)."""
    out, lo, hi = [], None, None
    for (b, c), (rec, samples, enabled, why) in zip(traces, picks):
        shift = (int(rec.ttt) - int(ref_ttt)) * TTT_NS if align == "timestamp" and rec is not None and ref_ttt is not None else 0.0
        v = trace_view(samples, pre, shift, t_lo, t_hi, bins, yunit, full) if rec is not None else {"present": False}
        if v["present"]:
            win = (-pre * SAMPLE_NS + shift, (rec.nsamps - pre) * SAMPLE_NS + shift)
            lo, hi = (win[0] if lo is None else min(lo, win[0])), (win[1] if hi is None else max(hi, win[1]))
        out.append({"board": b, "ch": c, "chid": 10000 + 10 * b + c, "enabled": enabled,
                    "why": "" if v["present"] else why or ("not read out" if not enabled else "no waveform"),
                    "ttt": int(rec.ttt) if rec is not None else None,
                    "dt_ns": (int(rec.ttt) - int(ref_ttt)) * TTT_NS if rec is not None and ref_ttt is not None else None, **v})
    stamps = [x["ttt"] for x in out if x["present"]]
    return {"traces": out, "range_ns": [lo if lo is not None else 0.0, hi if hi is not None else 1.0], "yunit": yunit,
            "align": align, "pre": pre, "ref_ttt": int(ref_ttt) if ref_ttt is not None else None,
            "spread_ns": (max(stamps) - min(stamps)) * TTT_NS if len(stamps) > 1 else 0.0}


class OpenFile:
    """A data file opened for the page: all waveform headers (as arrays: about 70 bytes a waveform with the lookups,
    where a Record object each took 450, A7/C8), and samples on demand."""

    def __init__(self, path: str):
        st = os.stat(path)
        self.path, self.stamp = path, (st.st_mtime_ns, st.st_size)
        self.records, self._samples, self._close = open_data_file(path)     # Headers
        self.damaged = getattr(self.records, "damaged", "")
        self.lock = threading.Lock()
        h = self.records
        board = h.board
        # per board: its waveforms sorted by (ttt, place in the file), and its distinct trigger time tags in order
        self._by_board: dict[int, tuple[np.ndarray, np.ndarray]] = {}
        self.triggers: dict[int, np.ndarray] = {}       # brdID -> its trigger time tags, in order
        self.chids: dict[int, set[int]] = {}
        groups_total = groups_shared = 0
        for b in np.unique(board).tolist():
            rows = np.flatnonzero(board == b)
            rows = rows[np.argsort(h.ttt[rows], kind="stable")]
            times = h.ttt[rows]
            self._by_board[b] = (rows, times)
            distinct, counts = np.unique(times, return_counts=True)
            self.triggers[b] = distinct
            self.chids[b] = set(np.unique(h.chid[rows]).tolist())
            groups_total += len(distinct)
            groups_shared += int((counts > 1).sum())
        # what the file itself says, for a file without a run record: its most common record length, the
        # channels of each board, and whether the channels of a board share their triggers (not self-trigger)
        if len(h):
            lengths, counts = np.unique(h.nsamps, return_counts=True)
            self.common_length = int(lengths[np.argmax(counts)])
        else:
            self.common_length = 0
        self.shared_triggers = groups_total > 0 and groups_shared > groups_total / 2
        self._timeline: Timeline | None = None
        self._timeline_lock = threading.Lock()
        self._groups: dict = {}     # (window, per card) -> the events (core/eventbuild.group), the newest one
        self.users = 0              # requests using it right now (DataFiles.using)
        self.retired = False        # out of the cache: closed when its last user is done

    def timeline(self) -> Timeline:
        """The waveforms in time order (made the first time it is asked for)."""
        with self._timeline_lock:
            if self._timeline is None:
                self._timeline = Timeline(self.records)
            return self._timeline

    def groups(self, window: int, per_card: bool) -> tuple[np.ndarray, np.ndarray]:
        """The waveforms grouped into events (eventbuild.group: order, starts), made the first time asked for."""
        key = (window, per_card)
        with self._timeline_lock:
            hit = self._groups.get(key)
            if hit is None:
                hit = group_events(self.records.ttt, self.records.chid, window, per_card)
                self._groups = {key: hit}
            return hit

    def records_of(self, brd_id: int, k: int) -> dict[int, Record]:
        """The waveforms of trigger k of a board, by chid (the first in the file of each channel)."""
        times = self.triggers.get(brd_id)
        if times is None or not 0 <= k < len(times):
            return {}
        rows, sorted_times = self._by_board[brd_id]
        lo = int(np.searchsorted(sorted_times, times[k], side="left"))
        hi = int(np.searchsorted(sorted_times, times[k], side="right"))
        out: dict[int, Record] = {}
        for i in rows[lo:hi].tolist():
            r = self.records[i]
            out.setdefault(r.chid, r)
        return out

    def samples(self, record: Record):
        with self.lock:                     # one reader at a time per file (uproot and file offsets)
            return self._samples(record)

    def close(self) -> None:
        self._close()


class Timeline:
    """The waveforms of a file in time order, for the Timestamps tool: sorted by trigger time tag (ttt, 2 ns ticks
    of the card's clock; the cards' clocks start together), then by chid, then by place in the file. dt is the
    interval to the previous waveform of the same channel in ttt ticks (-1 for its first)."""

    def __init__(self, records):
        n = len(records)
        if hasattr(records, "ttt"):                             # Headers: the arrays as they are
            ttt, chid = records.ttt, records.chid
            nsamps_all, tbusy_all = records.nsamps, records.tbusy
        else:
            ttt = np.fromiter((r.ttt for r in records), dtype=np.uint64, count=n)
            chid = np.fromiter((r.chid for r in records), dtype=np.int64, count=n)
            nsamps_all = np.fromiter((r.nsamps for r in records), dtype=np.int64, count=n)
            tbusy_all = np.fromiter((r.tbusy for r in records), dtype=np.uint64, count=n)
        order = np.lexsort((np.arange(n), chid, ttt))           # the last key is sorted first
        self.index = order                                      # sorted position -> the record's index in the file
        self.ttt, self.chid = ttt[order], chid[order]
        self._rows: dict[int, np.ndarray] = {}
        self.nsamps = np.asarray(nsamps_all, dtype=np.int64)[order]
        self.tbusy = np.asarray(tbusy_all, dtype=np.uint64)[order]
        self.board, self.channel = (self.chid - 10000) // 10, (self.chid - 10000) % 10
        by_channel = np.argsort(self.chid, kind="stable")       # time order within each channel
        same = self.chid[by_channel][1:] == self.chid[by_channel][:-1]
        step = np.diff(self.ttt[by_channel]).astype(np.int64)
        self.dt = np.full(n, -1, dtype=np.int64)
        self.dt[by_channel[1:][same]] = step[same]

    def rows_of(self, chid: int) -> np.ndarray:
        """Positions (in time order) of one channel's waveforms."""
        rows = self._rows.get(chid)
        if rows is None:
            rows = self._rows[chid] = np.flatnonzero(self.chid == chid)
        return rows

    def nearest(self, chid: int, ttt: int) -> tuple[int | None, int]:
        """The sorted position of the channel's waveform nearest in time to ttt, and how far it is (ticks)."""
        rows = self.rows_of(chid)
        if not len(rows):
            return None, 0
        times = self.ttt[rows]
        j = int(np.searchsorted(times, np.uint64(ttt)))
        best = None
        for k in (j - 1, j):
            if 0 <= k < len(rows):
                d = int(times[k]) - int(ttt)
                if best is None or abs(d) < abs(best[1]):
                    best = (int(rows[k]), d)
        return best

    def select(self, brd_id: int | None = None, channel: int | None = None) -> np.ndarray:
        """Positions (in time order) of the waveforms of one card and/or one channel number."""
        keep = np.ones(len(self.ttt), dtype=bool)
        if brd_id is not None:
            keep &= self.board == brd_id
        if channel is not None:
            keep &= self.channel == channel
        return np.flatnonzero(keep)


class EventsText:
    """Events of a data file as text, made one event at a time while it is sent (as Vx27webDAQ's text export, after
    WaveDump2's ASCII file): per event its header lines, then one row per sample with a column per channel (ADC
    counts; the column of a shorter waveform is empty after its end)."""

    def __init__(self, files: "DataFiles", f: OpenFile, events: list[np.ndarray], first: int, total: int,
                 window_ns: float, per_card: bool, board: int | None, numbers: list[int] | None = None,
                 widened: str = ""):
        self.files, self.f, self.events, self.first = files, f, events, first
        self.total, self.window_ns, self.per_card, self.board = total, window_ns, per_card, board
        self.numbers = numbers or list(range(first, first + len(events)))    # each event's number in the file
        self.widened = widened
        base = os.path.splitext(os.path.basename(f.path))[0]
        last = first + len(events) - 1
        self.name = f"{base}_events{first}-{last}" + (f"_card{board}" if board is not None else "") + ".txt"
        self._released = False

    def chunks(self):
        f = self.f
        yield "\n".join([
            f"# XIAOLAB DAQ v{__version__} text export of {os.path.basename(f.path)}: "
            + (f"events {self.first} to {self.first + len(self.events) - 1} of the {self.total} events with a waveform "
               f"of card brdID {self.board}, its waveforms only (the event numbers are those of the whole file)"
               if self.board is not None else
               f"events {self.first} to {self.first + len(self.events) - 1} of {self.total}"),
            f"# events: the waveforms grouped by trigger time tag, window {self.window_ns:g} ns"
            + (", each card apart (the cards were not started together)" if self.per_card else ", the cards together")
            + " (the same events as NAME_events.root made with this window)"
            + (f"; {self.widened}" if self.widened else ""),
            "# per event: Event number, Time tag (2 ns ticks of the cards' clock) and seconds, Channels (ID = 10000 + "
            "10 brdID + channel), dt (ns from the event's first waveform), Samples; then one row per sample, one column "
            "per channel (ADC counts)"]) + "\n"
        for number, rows in zip(self.numbers, self.events):
            recs = [f.records[int(i)] for i in rows]
            if self.board is not None:
                recs = [r for r in recs if r.brdID == self.board]
                if not recs:
                    continue
            t0 = f.records[int(rows[0])].ttt
            waves = [f.samples(r) for r in recs]
            n = max((len(w) for w in waves), default=0)
            head = [f"Event number: {number}", f"Time tag: {t0} ({t0 * TTT_NS * 1e-9:.9f} s)",
                    "Channels: " + " ".join(str(r.chid) for r in recs),
                    "dt (ns): " + " ".join(str(int((r.ttt - t0) * TTT_NS)) for r in recs),
                    "Samples: " + " ".join(str(len(w)) for w in waves)]
            buf = io.StringIO()
            buf.write("\n".join(head) + "\n")
            if waves and all(len(w) == n for w in waves):
                np.savetxt(buf, np.stack(waves, axis=1).astype(np.int64), fmt="%d", delimiter="\t")
            else:
                cols = [[str(int(v)) for v in w] for w in waves]
                for i in range(n):
                    buf.write("\t".join(c[i] if i < len(c) else "" for c in cols) + "\n")
            yield buf.getvalue()

    def close(self) -> None:
        if not self._released:
            self._released = True
            self.files.release(self.f)


def side_conf(data_path: str) -> str:
    """NAME.conf, the configuration kept next to NAME.dat (in a run folder: runNNNNN/dat, also for its .root)."""
    return os.path.join(data_folders(data_path)[0], os.path.splitext(os.path.basename(data_path))[0] + ".conf")


class RunRecords:
    """Which run wrote a data file. Every run folder in the save folder keeps the exact testdaq.conf and, at
    the end, run.json with the run's data files (the desktop window of v0.0.x did the same); the ROOT file
    NAME.root belongs to the run of NAME.dat."""

    RESCAN_S = 10.0         # the list of runs is read again when it is this old,
    MISS_RESCAN_S = 2.0     # or, for a file it does not know, when it is this old

    def __init__(self, runs_folder):
        self.runs_folder = runs_folder                              # callable: the save folder
        self._runs: dict[str, tuple[int, list[str], str]] = {}      # run folder -> (run.json mtime, files, note)
        self._index: dict[str, str] = {}                            # real path of a data file -> run folder
        self._configs: dict[str, tuple[int, DaqConfig]] = {}
        self._scanned = -math.inf
        self._lock = threading.Lock()

    def find(self, path: str) -> tuple[DaqConfig, str, str] | None:
        """(the run's configuration, the run folder, its note), or None if no run record lists the file."""
        real = os.path.realpath(path)
        with self._lock:
            age = time.monotonic() - self._scanned
            if age > self.RESCAN_S or (real not in self._index and age > self.MISS_RESCAN_S):
                self._scan()
            run_dir = self._index.get(real)
            cfg = self._config(run_dir) if run_dir else None
            note = self._runs[run_dir][2] if run_dir else ""
        return (cfg, run_dir, note) if cfg is not None else None

    def _scan(self) -> None:
        self._scanned = time.monotonic()
        try:
            names = os.listdir(self.runs_folder())
        except OSError:
            names = []
        runs = {}
        for name in names:
            run_dir = os.path.join(self.runs_folder(), name)
            summary = os.path.join(run_dir, "run.json")
            try:
                mtime = os.stat(summary).st_mtime_ns
            except OSError:
                continue
            old = self._runs.get(run_dir)
            if old and old[0] == mtime:
                runs[run_dir] = old
                continue
            try:
                with open(summary, encoding="utf-8") as f:
                    data = json.load(f)
            except (OSError, ValueError):
                continue
            files = []
            for p in data.get("data_files") or []:
                if isinstance(p, str) and p:
                    real = os.path.realpath(p if os.path.isabs(p) else os.path.join(run_dir, p))
                    files.append(real)
                    if real.lower().endswith(".dat"):
                        files.append(os.path.join(data_folders(real)[1], os.path.basename(real)[:-4] + ".root"))
            for item in (data.get("root_files") or {}).values():
                if isinstance(item, dict) and isinstance(item.get("root"), str):
                    files.append(os.path.realpath(item["root"]))
            note = data.get("note") if isinstance(data.get("note"), str) else ""
            runs[run_dir] = (mtime, files, note)
        self._runs = runs
        self._index = {p: d for d, (_, files, _) in runs.items() for p in files}

    def _config(self, run_dir: str) -> DaqConfig | None:
        conf = os.path.join(run_dir, "testdaq.conf")
        try:
            mtime = os.stat(conf).st_mtime_ns
        except OSError:
            return None
        hit = self._configs.get(run_dir)
        if hit and hit[0] == mtime:
            return hit[1]
        try:
            cfg, _ = load_config(conf)
        except (OSError, ValueError):           # ConfigError is a ValueError
            return None
        self._configs[run_dir] = (mtime, cfg)
        return cfg


@dataclass
class FileSettings:
    """What the records of a data file are compared with, and where that comes from (source):
    "run": the testdaq.conf of the run that wrote the file;
    "conf": no run record, but NAME.conf next to the file (copied with it, or a run of another server);
    "server": neither, but the server's configuration gives the file's most common record length;
    "data": none of these: the full length is the file's most common record length, no configuration known."""
    source: str
    cfg: DaqConfig | None
    run_dir: str | None
    expected: int               # samples of a full record: a record with fewer is short
    common: int                 # the most common record length in the file
    note: str = ""              # the note kept with the run
    conf: str | None = None     # the NAME.conf used ("conf")

    def enabled(self, f: OpenFile, brd_id: int, c: int) -> bool:
        board = self.cfg.board_by_id(brd_id) if self.cfg else None
        if board is not None:
            return bool(board.channelenable >> c & 1)
        return 10000 + 10 * brd_id + c in f.chids.get(brd_id, ())

    def payload(self) -> dict:
        return {"source": self.source, "run_dir": self.run_dir,
                "run": os.path.basename(self.run_dir) if self.run_dir else None,
                "expected": self.expected, "common": self.common, "note": self.note,
                "conf": os.path.basename(self.conf) if self.conf else None,
                "trigmode": self.cfg.global_config.trigmode if self.cfg else None}


class DataFiles:
    def __init__(self, roots, find_run=None, cache_size: int = 4):
        """roots() returns the data folders [(label, path)]; find_run(path) the configuration and folder of
        the run that wrote a file, or None."""
        self.roots = roots
        self.find_run = find_run or (lambda path: None)
        self._open: OrderedDict[str, OpenFile] = OrderedDict()
        self._cache_size = cache_size
        self._lock = threading.Lock()
        self._opening: dict[tuple, threading.Event] = {}  # (path, stamp) being read: the others wait for it (S9)
        self._readers = threading.BoundedSemaphore(OPENING_AT_ONCE)     # files read at once (A7)

    # ---- where users may look ----
    def check(self, path: str, want_file: bool = True) -> str:
        """The real path, if it lies inside a data folder; FileAccessError otherwise."""
        if not path:
            raise ValueError("no path given")           # a bad request (400), not a refusal (S7)
        real = os.path.realpath(path)
        for _, root in self.roots():
            try:
                root = os.path.realpath(root)
            except OSError:
                continue
            if root == "/":             # never the whole computer, whatever the list holds (D12)
                continue
            if real == root or real.startswith(root + "/"):
                break
        else:
            raise FileAccessError(f"{path} is not inside a data folder")
        if want_file and not real.lower().endswith(DATA_SUFFIXES):
            raise FileAccessError(f"{path} is not a .root or .dat file")
        if want_file:                   # a regular file: a FIFO named x.dat blocked a worker thread for ever (A9)
            try:
                mode = os.stat(real).st_mode
            except FileNotFoundError:
                raise FileNotFoundError(f"{path} does not exist") from None
            if not stat.S_ISREG(mode):
                raise FileAccessError(f"{path} is not a data file")
        return real

    def listing(self, folder: str) -> dict:
        folder = self.check(folder, want_file=False)
        if not os.path.isdir(folder):
            raise FileAccessError(f"{folder} is not a folder")
        entries = []
        with os.scandir(folder) as it:
            for e in it:
                if e.name.startswith("."):
                    continue
                try:
                    st = e.stat()
                except OSError:
                    continue
                if e.is_dir():
                    entries.append({"name": e.name, "kind": "folder", "mtime": st.st_mtime})
                elif e.name.lower().endswith(DATA_SUFFIXES):
                    entries.append({"name": e.name, "kind": e.name.rsplit(".", 1)[1].lower(), "size": st.st_size,
                                    "mtime": st.st_mtime})
        entries.sort(key=lambda x: (x["kind"] != "folder", -x["mtime"] if x["kind"] != "folder" else 0, x["name"]))
        parent = os.path.dirname(folder)
        try:
            self.check(parent, want_file=False)
        except FileAccessError:
            parent = None
        return {"folder": folder, "parent": parent, "entries": entries}

    # ---- reading ----
    def open(self, path: str) -> OpenFile:
        """The file, kept open for the next requests (the 4 newest files); read again when it changed. The caller
        is one more user of it and must give it back with release() (using() does both)."""
        path = self.check(path)
        while True:
            st = os.stat(path)
            key = (path, (st.st_mtime_ns, st.st_size))
            with self._lock:
                f = self._open.get(path)
                if f is not None and f.stamp == key[1]:
                    self._open.move_to_end(path)
                    f.users += 1
                    return f
                busy = self._opening.get(key)
                if busy is None:                    # this request reads it; the next ones wait for it
                    busy = self._opening[key] = threading.Event()
                    break
            busy.wait()                             # another request is reading this file: then take it from the cache
        try:
            with self._readers:
                f = OpenFile(path)      # outside the lock: a big file takes a moment
        except BaseException:
            with self._lock:
                self._opening.pop(key, None)
            busy.set()
            raise
        with self._lock:
            old = self._open.pop(path, None)
            if old is not None:
                self._retire(old)
            self._open[path] = f
            f.users += 1
            # at most cache_size files, and CACHE_WAVEFORMS waveforms together: the oldest go first (A7)
            while len(self._open) > 1 and (len(self._open) > self._cache_size or
                                           sum(len(x.records) for x in self._open.values()) > CACHE_WAVEFORMS):
                self._retire(self._open.popitem(last=False)[1])
            self._opening.pop(key, None)
        busy.set()
        return f

    @contextmanager
    def using(self, path: str):
        """The open file for one request: it is not closed under the request (by the cache, or Close file)."""
        f = self.open(path)
        try:
            yield f
        finally:
            self.release(f)

    def release(self, f: OpenFile) -> None:
        with self._lock:
            f.users -= 1
            if f.retired and f.users <= 0:
                f.close()

    def _retire(self, f: OpenFile) -> None:
        """Out of the cache (the lock is held): closed now, or when the requests using it are done."""
        f.retired = True
        if f.users <= 0:
            f.close()

    def close_paths(self, paths) -> int:
        """Close file of the page: these files leave the cache (closed once no request uses them); how many were open."""
        n = 0
        with self._lock:
            for p in paths:
                if not isinstance(p, str) or not p:
                    continue
                f = self._open.pop(os.path.realpath(p), None)
                if f is not None:
                    self._retire(f)
                    n += 1
        return n

    def settings_of(self, f: OpenFile, server_cfg: DaqConfig) -> FileSettings:
        """What the file is compared with (see FileSettings)."""
        found = self.find_run(f.path)
        if found is not None:
            cfg, run_dir, note = found
            return FileSettings("run", cfg, run_dir, cfg.window_samples, f.common_length, note)
        conf = side_conf(f.path)
        if os.path.isfile(conf):
            try:
                cfg, _ = load_config(conf)
                return FileSettings("conf", cfg, None, cfg.window_samples, f.common_length, read_note(conf), conf)
            except (OSError, ValueError):       # not a readable configuration: as if it were not there
                pass
        if f.common_length and server_cfg.window_samples == f.common_length:
            return FileSettings("server", server_cfg, None, server_cfg.window_samples, f.common_length)
        return FileSettings("data", None, None, f.common_length, f.common_length)

    def config_file_of(self, path: str) -> str | None:
        """The configuration file a data file was taken with: its run's testdaq.conf, else NAME.conf next to it."""
        found = self.find_run(path)
        if found is not None:
            return os.path.join(found[1], "testdaq.conf")
        conf = side_conf(path)
        return conf if os.path.isfile(conf) else None

    def events_text(self, path: str, server_cfg: DaqConfig, first: int, count: int, window_ns: float,
                    board: int | None = None) -> EventsText:
        """Events first … first+count-1 of a data file as text (EventsText.chunks(), made while it is sent); close()
        the export when it is done."""
        f = self.open(path)
        try:
            s = self.settings_of(f, server_cfg)
            # the file's own configuration only (its run's, or NAME.conf), as the event builder: the same events as
            # NAME_events.root made with this window (the server's configuration is a guess for other files)
            g = s.cfg.global_config if s.cfg is not None and s.source in ("run", "conf") else None
            per_card = cards_apart(g.ctrlmode if g is not None else None, len(f.triggers))
            window, widened = event_window(window_ns, g.trigmode if g is not None else None)
            order, starts = f.groups(window, per_card)
            ends = np.append(starts[1:], len(order))
            if board is None:
                chosen = np.arange(len(starts))
            else:                       # the events that have a waveform of this card (A14: they used to be counted
                mine = f.records.board[order] == board                  # among all and then left out)
                chosen = np.flatnonzero(np.add.reduceat(mine, starts) > 0) if len(starts) else np.zeros(0, np.int64)
            total = len(chosen)
            if first >= total:
                raise ValueError(f"there is no event {first}: the file has {total} events"
                                 + (f" with a waveform of card brdID {board}" if board is not None else "")
                                 + " with this window")
            picked = chosen[first:first + count].tolist()
            events = [order[starts[k]:ends[k]] for k in picked]
            nsamps, boards = f.records.nsamps, f.records.board
            samples = sum(int(nsamps[rows].sum()) if board is None else int(nsamps[rows][boards[rows] == board].sum())
                          for rows in events)
            if samples > EXPORT_MAX_SAMPLES:
                raise ValueError(f"{samples} samples are too many for one text file (at most {EXPORT_MAX_SAMPLES}): ask "
                                 "for fewer events, or one card")
            return EventsText(self, f, events, first, total, window * TTT_NS, per_card, board, picked, widened)
        except BaseException:
            self.release(f)
            raise

    def info(self, path: str, server_cfg: DaqConfig) -> dict:
        with self.using(path) as f:
            return self._info(f, server_cfg)

    def _info(self, f: OpenFile, server_cfg: DaqConfig) -> dict:
        return {"path": f.path, "kind": f.path.rsplit(".", 1)[1].lower(), "waveforms": len(f.records),
                "damaged": f.damaged,
                "size": f.stamp[1], "boards": {str(b): len(t) for b, t in sorted(f.triggers.items())},
                "settings": self.settings_of(f, server_cfg).payload()}

    def waveforms(self, path: str, server_cfg: DaqConfig, brd_id: int, k: int, x0: int, x1: int | None,
                  bins: int, span: tuple[int, int] | None = None, chans: list[int] | None = None,
                  full: bool = False) -> dict:
        """Trigger k of board brd_id: its channels (chans: only those), each thinned to bins (x0..x1) or in full."""
        with self.using(path) as f:
            return self._waveforms(f, server_cfg, brd_id, k, x0, x1, bins, span, chans, full)

    def _waveforms(self, f: OpenFile, server_cfg, brd_id, k, x0, x1, bins, span, chans, full) -> dict:
        s = self.settings_of(f, server_cfg)
        found = f.records_of(brd_id, k)
        channels = []
        for c in range(CHANNELS) if chans is None else chans:
            chid = 10000 + 10 * brd_id + c
            rec = found.get(chid)
            try:
                samples = f.samples(rec) if rec is not None else None
                error = None
            except (OSError, StreamError, RootFormatError) as err:
                samples, error = None, str(err)
            view = channel_view(rec, samples, s.enabled(f, brd_id, c), chid, k, s.expected, x0, x1, bins,
                                reference_lines(s.cfg, brd_id, c), span, full)
            if error:
                view["error"] = error
            channels.append(view)
        return {"source": "file", "path": f.path, "board": brd_id, "trigger": k,
                "triggers": len(f.triggers.get(brd_id, [])), "settings": s.payload(), "channels": channels}

    def overview(self, path: str, server_cfg: DaqConfig) -> dict:
        """The counters of the whole file (from the waveform headers: no mean or σ)."""
        with self.using(path) as f:
            return self._overview(f, server_cfg)

    def _overview(self, f: OpenFile, server_cfg: DaqConfig) -> dict:
        s = self.settings_of(f, server_cfg)
        if s.cfg is not None:
            stats = LiveStats(s.cfg, full_length=s.expected)
        else:
            stats = LiveStats(None, full_length=s.expected, expected={b: set(c) for b, c in f.chids.items()},
                              count_missing=f.shared_triggers)
        for r in f.records:                 # Records made one at a time (Headers), without samples
            stats.add(r)
        stats.finish()
        return stats_view(stats, source="file", path=f.path, settings=s.payload())

    def timestamps(self, path: str, server_cfg: DaqConfig, brd_id: int | None = None, channel: int | None = None,
                   page: int = 0, size: int = 100, at: float | None = None) -> dict:
        """One page of the file's waveforms in time order (of one card and/or channel number, if given): number,
        card, channel, ttt, interval to the channel's previous waveform (ticks, -1: none), samples, tbusy.
        at: seconds of the card's clock; the page that holds the first waveform from then on ("mark")."""
        with self.using(path) as f:
            return self._timestamps(f, server_cfg, brd_id, channel, page, size, at)

    def _timestamps(self, f: OpenFile, server_cfg, brd_id, channel, page, size, at) -> dict:
        tl = f.timeline()
        rows = tl.select(brd_id, channel)
        n = len(rows)
        pages = max(1, -(-n // size))
        mark = None
        if at is not None:
            ticks = min(max(0.0, at / TTT_SECONDS), float(2 ** 63))      # far after the end: the last page (S5)
            mark = int(np.searchsorted(tl.ttt[rows], np.uint64(int(ticks))))
            if mark >= n:
                mark = n - 1 if n else None
            page = mark // size if mark is not None else 0
        page = min(max(page, 0), pages - 1)
        part = rows[page * size:(page + 1) * size]
        out = [[page * size + k + 1, int(tl.board[i]), int(tl.channel[i]), int(tl.ttt[i]), int(tl.dt[i]),
                int(tl.nsamps[i]), int(tl.tbusy[i])] for k, i in enumerate(part)]
        boards = sorted(int(b) for b in np.unique(tl.board))
        return {"path": f.path, "kind": f.path.rsplit(".", 1)[1].lower(), "waveforms": len(tl.ttt),
                "boards": boards, "board": brd_id, "channel": channel, "rows_total": n, "page": page, "pages": pages,
                "size": size, "mark": mark, "first": int(tl.ttt[rows[0]]) if n else None,
                "last": int(tl.ttt[rows[-1]]) if n else None, "rows": out,
                "settings": self.settings_of(f, server_cfg).payload()}

    def combined(self, path: str, server_cfg: DaqConfig, k: int, traces: list[tuple[int, int]], t_lo: float | None,
                 t_hi: float | None, bins: int, yunit: str, align: str, window: int) -> dict:
        """The combined plot of a file: waveform k of the first trace's channel, and of every other trace's channel
        the waveform nearest in time to it, if closer than window ticks."""
        with self.using(path) as f:
            s = self.settings_of(f, server_cfg)
            pre = 2 * s.cfg.global_config.pulse_pre if s.cfg is not None else 0
            tl = f.timeline()
            ref_rows = tl.rows_of(10000 + 10 * traces[0][0] + traces[0][1]) if traces else np.zeros(0, dtype=np.int64)
            events = len(ref_rows)
            k = min(max(k, 0), max(events - 1, 0))
            ref_ttt = int(tl.ttt[ref_rows[k]]) if events else None
            picks = []
            for b, c in traces:
                enabled = s.enabled(f, b, c)
                if ref_ttt is None:
                    picks.append((None, None, enabled, "the first channel has no waveform in this file"))
                    continue
                pos, d = tl.nearest(10000 + 10 * b + c, ref_ttt)
                if pos is None:
                    picks.append((None, None, enabled, "no waveform of this channel in the file"))
                elif abs(d) > window:
                    picks.append((None, None, enabled, "nothing within the matching window"))
                else:
                    rec = f.records[int(tl.index[pos])]
                    try:
                        picks.append((rec, f.samples(rec), enabled, ""))
                    except (OSError, StreamError, RootFormatError) as err:
                        picks.append((None, None, enabled, str(err)))
            out = combined_view(picks, traces, pre, ref_ttt, t_lo, t_hi, bins, yunit, align)
            out.update(source="file", path=f.path, event=k, events=events, window_ns=window * TTT_NS,
                       settings=s.payload())
            return out

    def close_all(self) -> None:
        with self._lock:
            for f in self._open.values():
                f.close()
            self._open.clear()


def _number(x: float):
    return None if x is None or math.isnan(x) else x


def stats_view(stats: LiveStats, live: bool = False, **extra) -> dict:
    """The counters of every channel (Overview) and of every card (the Run page's Progress); live: with the
    seconds since each card's newest trigger was read (for a file they say nothing)."""
    channels = {}
    for chid, st in stats.channels.items():
        channels[str(chid)] = {"waveforms": st.waveforms, "short": st.short, "missing": st.missing,
                               "tbusy_rises": st.tbusy_rises, "expected": st.expected, "rate": _number(st.rate_hz),
                               "mean": _number(st.last_mean), "std": _number(st.last_std)}
    boards, now = {}, time.monotonic()
    for brd, b in stats.boards.items():
        chans = [st for chid, st in stats.channels.items() if (chid - 10000) // 10 == brd]
        boards[str(brd)] = {"triggers": b.triggers, "rate": _number(b.rate_hz), "recent_rate": _number(b.recent_rate_hz),
                            "waveforms": sum(c.waveforms for c in chans), "short": sum(c.short for c in chans),
                            "missing": sum(c.missing for c in chans), "tbusy_rises": sum(c.tbusy_rises for c in chans),
                            "age": now - b.last_seen if live and b.last_seen is not None else None}
    totals = stats.totals()
    # the first card of the configuration that reads out a channel (a master that records nothing: the next, C19)
    master = next((stats.boards[b] for b, chids in stats.expected.items() if chids and b in stats.boards),
                  next(iter(stats.boards.values()), None))
    totals["trigger_rate"] = _number(master.recent_rate_hz) if master else None
    return {"channels": channels, "boards": boards, "totals": totals, "time": time.time(), **extra}
