"""Every card per trigger: the waveforms of a .dat file grouped into events by their trigger time tags, in one ROOT
file (as Vx27webDAQ's RUN_built.root, after WaveDump2's "multi-board single file"):

    python -m xiaolab_daq_gui.core.eventbuild NAME.dat [OUT.root] [--window NS] [--config testdaq.conf]
                                              [--per-card | --across-cards]

OUT: NAME_events.root next to NAME.dat. The AD9694 cards write one record per channel, each with its trigger time
tag (ttt: 2 ns ticks of the card's clock). In time order, an event begins at the first waveform that is in no event
yet and takes every following waveform within the window after it (default 1000 ns), until a channel comes a second
time: that waveform begins the next event. So every waveform of the file is in exactly one event, and an event has
at most one waveform of each channel. With an external trigger (trigger modes 1 and 2) an event is one trigger; in
self-trigger mode it is the channels that fired together (a coincidence), and a channel alone is an event of one.
The cards' clocks start together in start mode 3 (first-trigger start), and only then can the time tags of two
cards be compared: in another start mode with several cards an event never takes waveforms of two cards (each card
has its own events). The start mode comes from the configuration: --config, else NAME.conf next to the file (the
web server writes it there); when it is not known, the cards are taken together. In software-trigger mode (trigger
mode 3) testDAQ triggers the cards one after the other, up to about 1.3 ms apart, about once a second: the window is
then at least 10 ms, so that one software trigger of all cards is one event. A damaged .dat file (a record header
that is not one) gives the events of the waveforms before the damage. The output is a new file, never written over.

TTree "events", one entry per event, in time order:
    ttt, time_ns              of the event's first waveform (ULong64_t)
    n_channels, n_cards       how many channels and cards have a waveform in it (UShort_t, UChar_t)
    per channel of the file, ID = 10000 + 10 brdID + channel (the names of raw2root_new's trees):
    ch<ID>_found              it has a waveform in the event (Bool_t)
    ch<ID>_ttt, ch<ID>_dt_ns  its time tag, and its time minus the event's in ns (ULong64_t, Long64_t)
    ch<ID>_tbusy              its busy counter (ULong64_t)
    ch<ID>_baseline           the mean of its first 20 samples, as raw2root_new (Float_t)
    ch<ID>_nsamps, ch<ID>_chdata[ch<ID>_nsamps]   its samples (UShort_t; none when it is not in the event)
(not found: 0 everywhere). With it a TObjString "settings" (JSON): the file, the window, the cards together or
apart, the counts, per channel its waveforms, and the configuration when it is known.
It prints "processed N %", "built NAME: E events ...", then "check: N waveforms in the .dat file, M in the events";
exit code 0 when they agree, 1 when they differ, 2 when the file cannot be read or the building fails.
"""

from __future__ import annotations

import argparse
import json
import mmap
import os
import sys
import time
from array import array

import numpy as np

from xiaolab_daq_gui import __version__
from xiaolab_daq_gui.core.rawstream import HEADER_SIZE, StreamError, index_headers

TTT_NS = 2.0                    # one tick of the trigger time tag
WINDOW_NS = 1000.0              # the default window of an event
SOFTWARE_WINDOW_NS = 10e6       # software trigger: testDAQ triggers the cards one after the other, up to ~1.3 ms
                                # apart (C4), about once a second: the window is at least this
BASELINE_N = 20                 # the samples of the baseline (raw2root_new)
BATCH_BYTES = 64 << 20          # the samples of one batch of entries stay below this
BATCH_EVENTS = 50_000           # ... and so many entries at most


def events_name(dat: str) -> str:
    """NAME_events.root next to NAME.dat."""
    base = dat[:-4] if dat.lower().endswith(".dat") else dat
    return base + "_events.root"


def group(ttt: np.ndarray, chid: np.ndarray, window: int, per_card: bool = False) -> tuple[np.ndarray, np.ndarray]:
    """(order, starts): order sorts the waveforms by time (then card, channel and place in the file); event k is
    order[starts[k]:starts[k + 1]] (the last one up to the end). An event begins at the first waveform in no event
    yet and takes the following ones within window ticks after it until a channel comes again (per_card: or another
    card's waveform comes). The events are in time order, also with per_card (C18)."""
    n = len(ttt)
    card = (np.asarray(chid, dtype=np.int64) - 10000) // 10
    keys = (np.arange(n), chid, ttt) + ((card,) if per_card else ())
    order = np.lexsort(keys)                    # the last key is sorted first
    t = memoryview(np.ascontiguousarray(ttt[order], dtype=np.int64))   # memoryviews: fast item access, no
    c = memoryview(np.ascontiguousarray(np.asarray(chid)[order], dtype=np.int64))    # Python int per waveform
    b = memoryview(np.ascontiguousarray(card[order], dtype=np.int64))
    starts = array("q")
    i = 0
    while i < n:
        starts.append(i)
        t0, b0, seen = t[i], b[i], {c[i]}
        j = i + 1
        while j < n and t[j] - t0 <= window and c[j] not in seen and (not per_card or b[j] == b0):
            seen.add(c[j])
            j += 1
        i = j
    starts = np.frombuffer(starts, dtype=np.int64) if len(starts) else np.zeros(0, np.int64)
    if per_card and len(starts) > 1:            # the events of each card were made one card after the other:
        sizes = np.diff(np.append(starts, n))   # put them in time order (then card)
        first_t = np.asarray(t)[starts]
        by_time = np.lexsort((np.asarray(b)[starts], first_t))
        pieces = [order[starts[k]:starts[k] + sizes[k]] for k in by_time]
        order = np.concatenate(pieces)
        starts = np.concatenate(([0], np.cumsum(sizes[by_time])[:-1]))
    return order, starts


def cards_apart(mode: int | None, n_cards: int) -> bool:
    """True when the time tags of the cards cannot be compared: several cards not started together (start mode 3
    starts them on the same trigger; an unknown start mode counts as together)."""
    return mode is not None and mode != 3 and n_cards > 1


def event_window(window_ns: float, trigmode: int | None) -> tuple[int, str]:
    """The window in ticks for the data of this trigger mode, and why it was made wider ("" when it was not):
    with the software trigger the cards are triggered one after the other, up to ~1.3 ms apart (C4)."""
    if trigmode == 3 and window_ns < SOFTWARE_WINDOW_NS:
        return int(SOFTWARE_WINDOW_NS // TTT_NS), (f"software trigger: the cards are triggered one after the other, so "
                                                   f"the window is {SOFTWARE_WINDOW_NS / 1e6:g} ms (asked: {window_ns:g} ns)")
    return max(0, int(window_ns // TTT_NS)), ""


def start_mode(config: str | None) -> tuple[int | None, int | None, str]:
    """The start mode (ctrlmode) and trigger mode of the configuration file, and its text (None, None, "" when it
    is not there or cannot be read)."""
    if not config or not os.path.isfile(config):
        return None, None, ""
    from xiaolab_daq_gui.core.daqconfig import ConfigError, config_from_text, read_config_text
    try:
        text = read_config_text(config)         # the one reader of configuration files, read once (2.1)
        cfg, _ = config_from_text(text)
    except (OSError, ConfigError, ValueError, TypeError, OverflowError, RecursionError):
        return None, None, ""
    return cfg.global_config.ctrlmode, cfg.global_config.trigmode, text


def open_new(path: str):
    """A new file at path for writing, created by this call: never through a link someone put there, never over a
    file (the raw folder can be written by the whole group, A2)."""
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o644)
    return os.fdopen(fd, "w+b")


def build(dat: str, out_path: str, window_ns: float = WINDOW_NS, config: str | None = None,
          per_card: bool | None = None, report=None) -> dict:
    """Write the events of dat into out_path (a new file); the counts (see the module's text)."""
    import awkward as ak
    import uproot
    report = report or (lambda percent: None)
    if not window_ns > 0 or not np.isfinite(window_ns):
        raise ValueError("the window must be more than 0 ns")
    if config is None:
        side = os.path.splitext(dat)[0] + ".conf"
        config = side if os.path.isfile(side) else None
    mode, trigmode, conf_text = start_mode(config)
    window, widened = event_window(window_ns, trigmode)
    idx = index_headers(dat)                    # a damaged file: its waveforms up to the damage (idx.damaged)
    chids = sorted(int(x) for x in np.unique(idx.chid))
    cards = sorted({(c - 10000) // 10 for c in chids})
    if per_card is None:                # in start mode 3 the cards start together; else apart (unknown: together)
        per_card = cards_apart(mode, len(cards))
    order, starts = group(idx.ttt, idx.chid, window, per_card)
    n_events, n = len(starts), len(idx)
    ends = np.append(starts[1:], n)
    sizes = ends - starts
    ev_bytes = np.add.reduceat(2 * idx.nsamps[order] + 64, starts) if n_events else np.zeros(0, np.int64)
    first = order[starts] if n_events else np.zeros(0, np.int64)
    ev_ttt = idx.ttt[first] if n_events else np.zeros(0, np.uint64)
    types = {"ttt": np.uint64, "time_ns": np.uint64, "n_channels": np.uint16, "n_cards": np.uint8}
    for c in chids:
        types.update({f"ch{c}_found": np.bool_, f"ch{c}_ttt": np.uint64, f"ch{c}_dt_ns": np.int64,
                      f"ch{c}_tbusy": np.uint64, f"ch{c}_baseline": np.float32, f"ch{c}_chdata": "var * uint16"})
    counter = lambda counted: counted[:-len("_chdata")] + "_nsamps" if counted.endswith("_chdata") else "n" + counted
    written = 0
    with open(dat, "rb") as f, open_new(out_path) as fh, uproot.recreate(fh) as out:
        size = os.fstat(f.fileno()).st_size
        mm = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) if size else None
        try:
            tree = out.mktree("events", types, counter_name=counter,
                              title=f"{os.path.basename(dat)}: the waveforms of every card per trigger "
                                    f"(window {window * TTT_NS:g} ns{', each card apart' if per_card else ''})")
            a = 0
            cum = np.cumsum(ev_bytes)
            while a < n_events:
                limit = (cum[a - 1] if a else 0) + BATCH_BYTES
                z = int(np.searchsorted(cum, limit, side="right"))
                z = min(n_events, max(a + 1, min(z, a + BATCH_EVENTS)))
                m = z - a
                rows = order[starts[a]:ends[z - 1]]                     # the waveforms of events a .. z-1
                local = np.repeat(np.arange(m), sizes[a:z])             # their event in this batch
                rchid = idx.chid[rows]
                t0 = ev_ttt[a:z]
                count = np.bincount(local, minlength=m).astype(np.uint16)
                cards_in = np.zeros(m, np.uint8)
                for card in cards:
                    cards_in += np.bincount(local[(rchid - 10000) // 10 == card], minlength=m).astype(bool)
                batch = {"ttt": t0, "time_ns": (t0 * np.uint64(2)).astype(np.uint64), "n_channels": count,
                         "n_cards": cards_in}
                for c in chids:
                    sel = rchid == c
                    k, recs = local[sel], rows[sel]                     # a channel is at most once in an event
                    found = np.zeros(m, bool)
                    found[k] = True
                    ttt = np.zeros(m, np.uint64)
                    ttt[k] = idx.ttt[recs]
                    dt = np.zeros(m, np.int64)
                    dt[k] = (idx.ttt[recs].astype(np.int64) - t0[k].astype(np.int64)) * int(TTT_NS)
                    tbusy = np.zeros(m, np.uint64)
                    tbusy[k] = idx.tbusy[recs]
                    lengths = np.zeros(m, np.int64)
                    lengths[k] = idx.nsamps[recs]
                    parts = [np.frombuffer(mm[o + HEADER_SIZE:o + HEADER_SIZE + 2 * ns], dtype="<u2")   # copies
                             for o, ns in zip(idx.offset[recs].tolist(), idx.nsamps[recs].tolist())]
                    base = np.zeros(m, np.float32)
                    if parts:
                        base[k] = [float(p[:BASELINE_N].mean()) if len(p) else 0.0 for p in parts]
                    content = np.concatenate(parts).astype(np.uint16, copy=False) if parts else np.zeros(0, np.uint16)
                    written += len(recs)
                    batch.update({f"ch{c}_found": found, f"ch{c}_ttt": ttt, f"ch{c}_dt_ns": dt, f"ch{c}_tbusy": tbusy,
                                  f"ch{c}_baseline": base, f"ch{c}_chdata": ak.unflatten(content, lengths)})
                tree.extend(batch)
                del batch
                a = z
                report(100.0 * a / max(1, n_events))
            per_channel = {str(int(c)): int(k) for c, k in zip(*np.unique(idx.chid, return_counts=True))}
            settings = {"format": "xiaolab-daq-events", "file": os.path.abspath(dat), "window_ns": window * TTT_NS,
                        "window_note": widened, "cards": "apart" if per_card else "together", "start_mode": mode,
                        "trigger_mode": trigmode, "config": config, "daq_version": __version__,
                        "created": time.strftime("%Y-%m-%d %H:%M:%S"), "waveforms": n, "events": n_events,
                        "channels": per_channel, "damaged": idx.damaged,
                        "events_with_every_channel": int((sizes == len(chids)).sum()) if n_events else 0,
                        "most_channels": int(sizes.max()) if n_events else 0, "config_text": conf_text}
            out["settings"] = json.dumps(settings, indent=1)
        finally:
            if mm is not None:
                mm.close()
    return {"events": n_events, "waveforms": n, "written": written, "channels": len(chids), "cards": len(cards),
            "window_ns": window * TTT_NS, "per_card": per_card, "start_mode": mode, "widened": widened,
            "every_channel": settings["events_with_every_channel"], "damaged": idx.damaged}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m xiaolab_daq_gui.core.eventbuild", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("dat")
    ap.add_argument("out", nargs="?")
    ap.add_argument("--window", type=float, default=WINDOW_NS, metavar="NS", help="the window of an event (ns)")
    ap.add_argument("--config", default=None, help="the run's testdaq.conf (default: NAME.conf next to the file)")
    side = ap.add_mutually_exclusive_group()
    side.add_argument("--per-card", dest="per_card", action="store_const", const=True, default=None,
                      help="an event never takes waveforms of two cards")
    side.add_argument("--across-cards", dest="per_card", action="store_const", const=False,
                      help="the cards' time tags are compared (their clocks started together)")
    args = ap.parse_args(argv)
    out = args.out or events_name(args.dat)
    try:
        s = build(args.dat, out, args.window, args.config, args.per_card,
                  report=lambda p: print(f"processed {p:.1f} %", flush=True))
        import uproot
        with uproot.open(out) as r:
            entries = int(r["events"].num_entries)
            counts = r["events"]["n_channels"].array(library="np") if entries else np.zeros(0)
        in_events = int(counts.sum())
    except FileExistsError:
        print(f"ERROR: {out} exists already (it is never written over)", flush=True)
        return 2
    except (OSError, StreamError, ValueError, KeyError) as err:
        print(f"ERROR: {err}", flush=True)
        return 2
    except Exception as err:            # a crash (uproot, numpy, memory) is a failure too, never "built"
        print(f"ERROR: the building failed: {err!r}", flush=True)
        return 2
    how = "each card apart" if s["per_card"] else "the cards together"
    print(f"built {os.path.basename(out)}: {s['events']} events from {s['waveforms']} waveforms of {s['channels']} "
          f"channels on {s['cards']} cards, window {s['window_ns']:g} ns, {how}; {s['every_channel']} events have every "
          f"channel" + (f" ({s['widened']})" if s["widened"] else "")
          + (f"; the .dat file is damaged ({s['damaged']}): the waveforms before it are in the events" if s["damaged"]
             else ""), flush=True)
    print(f"check: {s['waveforms']} waveforms in the .dat file, {in_events} in the events", flush=True)
    return 0 if in_events == s["waveforms"] and entries == s["events"] else 1


if __name__ == "__main__":
    sys.exit(main())
