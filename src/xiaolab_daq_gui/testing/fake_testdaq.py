"""Stand-in for testDAQ (ad9694daqtrigchain), to try the GUI without the cards.

It reads the same testdaq.conf, prints the same lines as testDAQ.cpp (with the clean-stop patch and the
run-length fix of 2026-11-07: the run ends at daqruntime, then a last "t N s ... nEvtTot" line) and writes a .dat file in the same record format: Gaussian noise around a fixed pedestal per
channel. Options imitate the readout problems of run00001 (2026-10-28) and failures:

    python -m xiaolab_daq_gui.testing.fake_testdaq -c testdaq.conf [--short 0.1] [--missing 0.02]
        [--rate 1.0] [--pulse 300] [--fail link:3 | fw:2 | trigger] [--seed 1] [--part-bytes N]
        [--disk-full-after N]

--pulse AMP puts a pulse of up to AMP ADC counts at the trigger (sample 2*pulse_pre) into half of the
waveforms: below the pedestal, or above it on channels with positive polarity. --part-bytes N starts a new
data file (file0001, ...) once the last one holds more than N bytes, as testDAQ does at 2 GiB.
--disk-full-after N: the disk is full after N bytes of data; as testDAQ (it does not check its writes,
testDAQ.cpp processBlock) the rest is counted, not written, and the run ends with exit code 0.

Ctrl-C or SIGTERM ends the run cleanly, like the patched testDAQ; a second signal ends it at once.
"""

from __future__ import annotations

import argparse
import glob
import math
import os
import re
import signal
import sys
import time

import numpy as np

from xiaolab_daq_gui.core.daqconfig import ConfigError, load_config
from xiaolab_daq_gui.core.rawstream import HEADER

SHORT_LENGTH = 542          # the most common length of the short waveforms in run00001
TICKS_PER_S = 5e8           # ttt runs at 500 MHz
stop_requested = False


def on_stop_signal(sig, frame):
    global stop_requested
    stop_requested = True
    signal.signal(sig, signal.SIG_DFL)


def say(text: str = "") -> None:
    print(text, flush=True)


def last_run_number(folder: str) -> int | None:
    """The run number of the newest .dat file, as the patched testDAQ finds it."""
    files = sorted(glob.glob(os.path.join(folder, "run*.dat")), key=os.path.getmtime)
    if not files:
        return None
    m = re.match(r"run(\d+)", os.path.basename(files[-1]))
    return int(m.group(1)) if m else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-c", dest="config", required=True, help="testdaq.conf")
    ap.add_argument("--short", type=float, default=0.0, help="share of waveforms cut to 542 samples")
    ap.add_argument("--missing", type=float, default=0.0, help="share of waveforms not recorded")
    ap.add_argument("--rate", type=float, default=None,
                    help="triggers per second (default: 1 for software trigger, as testDAQ; 2 otherwise)")
    ap.add_argument("--pulse", type=float, default=0.0, help="pulses of up to this many ADC counts at the trigger")
    ap.add_argument("--fail", default=None, help="link:N, fw:N (board N, from 1) or trigger")
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--part-bytes", type=int, default=2 << 30, help="a new data file after this many bytes (2 GiB)")
    ap.add_argument("--disk-full-after", type=int, default=None, metavar="N",
                    help="a full disk after N bytes of data: the rest is counted but not written (1.6)")
    args = ap.parse_args(argv)

    say(f"Reading configuration from: {args.config}")
    try:
        cfg, _ = load_config(args.config)
    except OSError:
        print(f"I/O error while reading file: {args.config}", file=sys.stderr, flush=True)
        say("Failed to read configuration.")
        return 1
    except ConfigError as err:
        print(f"Parse error at {args.config} - {err}", file=sys.stderr, flush=True)
        say("Failed to read configuration.")
        return 1
    g = cfg.global_config
    if not os.path.isdir(g.rawdataFileDir):
        say(f"{g.rawdataFileDir} doesnot exist ！ ")
        say("Failed to read configuration.")
        return 1
    say(f"Found {len(cfg.boards)} boards in configuration.")
    given = re.search(r"^\s*runNumber\s*=\s*(\d+)\s*;", open(args.config, encoding="utf-8").read(), re.M)
    if given:                       # as the patched testDAQ: the number the server gave (a folder per run)
        run_number = int(given.group(1))
        say(f"runNum {run_number} (from the configuration)")
    else:
        last = last_run_number(g.rawdataFileDir)
        if last is not None:
            say(f"runNum {last}")
        run_number = 0 if last is None else last + 1

    say("\n--- Global Configuration ---")
    for text, value in (("Write Raw File", g.writeRawFile), ("Raw Data Dir", g.rawdataFileDir),
                        ("Debug Level", g.debugLevel), ("Pulse Pre", g.pulse_pre), ("Pulse Post", g.pulse_post),
                        ("Ctrl Mode", g.ctrlmode), ("Trig Mode", g.trigmode), ("Trig Pre", g.trig_pre),
                        ("Trig Post", g.trig_post)):
        say(f"{text}: {value}")
    say(f"DAQ Runtime: {g.daqruntime}s")
    say(f"Multi Thread: {g.multiThread}")
    say("\n--- Board Configurations ---")
    for b in cfg.boards:
        say(f"Board ID: {b.brdID}, IP: {b.IP}, Channel Enable: 0x{b.channelenable:x}, "
            f"Channel PulsePolarity: 0x{b.pulsePolarity:x}")
        say("  Thresholds: " + " ".join(f"Ch{c}={t}" for c, t in enumerate(b.thresholds)) + " ")
    if not cfg.boards:
        say("nBoard = 0 !!! ")
        return 1
    say("lib ver = fake-testdaq (simulator, no hardware)")

    signal.signal(signal.SIGINT, on_stop_signal)
    signal.signal(signal.SIGTERM, on_stop_signal)
    fail_kind, _, fail_arg = (args.fail or "").partition(":")
    fail_board = int(fail_arg) - 1 if fail_arg.isdigit() else -1

    if fail_kind == "link" and 0 <= fail_board < len(cfg.boards):
        ip = cfg.boards[fail_board].address
        time.sleep(0.5)
        say(f"{ip} connection timeouted, check hardware/IP.. {ip}")
        return 1
    say(f"expected fwdate={g.fwDate}")
    for j, b in enumerate(cfg.boards):
        time.sleep(0.15)        # opening and configuring a card takes a moment
        if fail_kind == "fw" and j == fail_board:
            say(f"board {b.address} FW is unexpected! 2025/01/01")
            return 1
        say("setting para")
        if j == 0:
            say(f"{b.address} is board Master ")
        say("configuring para")
        time.sleep(0.15)
        say(" my_ad9694[j].getStatus = 2")

    if g.ctrlmode == 3:
        start = time.monotonic()
        warned = 0
        while True:
            running = fail_kind != "trigger" and time.monotonic() - start > 0.3
            for b in cfg.boards:
                say(f"brd {b.address} running ={int(running)}")
            if running or stop_requested:
                break
            time.sleep(1)
            waited = time.monotonic() - start
            if waited > 3 and warned == 0:
                say("waited 3 second, still no first ext trigger..")
                warned = 1
            if waited > 10 and warned == 1:
                say("waited 10 second, still no first ext trigger.. quit now")
                say(f"not yet received first ext trigger within {waited:g} sec")
                return 1
        if running:
            say(f"run started due to first ext trigger within {time.monotonic() - start:g} sec")
        else:
            say("stop requested before the first trigger, closing the boards")
    say(f"trgmode {g.trigmode}")

    rng = np.random.default_rng(args.seed)
    rate = args.rate or (1.0 if g.trigmode == 3 else 2.0)
    out, part, in_file = None, 0, 0
    room = math.inf if args.disk_full_after is None else args.disk_full_after     # bytes the disk still takes

    def open_part():
        path = os.path.join(g.rawdataFileDir, f"run{run_number:05d}_file{part:04d}_{time.strftime('%Y%m%d_%H%M%S')}.dat")
        say(f"data file {path}")
        return open(path, "wb")
    if g.writeRawFile:
        out = open_part()
    say("FPGA ver=0x3004 (0x3003 for FW1, 0x3004 for FW2)")
    readers = sum(1 for b in cfg.boards if b.channelenable)         # as testDAQ of 2026-12-16: the reading mode
    say(f"multi-thread reading: {readers} board threads and a writer thread" if g.multiThread
        else "single-thread reading: the boards in turn (multiThread = 0)")

    full = cfg.window_samples
    # a board's record limit: like the boards, records end after 2 x pulse_lim - 10 samples (measured 2026-12-28), so
    # that the tests can cover short records (the senior's review, 2026-12-31; the key was ignored here before)
    cut = {b.brdID: 2 * b.pulse_lim - 10 for b in cfg.boards if b.pulse_lim is not None}
    channels = [(b, c, b.channel_id(c)) for b in cfg.boards for c in b.enabled_channels()]
    pedestal = {chid: 8490 + (chid * 37) % 175 for _, _, chid in channels}
    tbusy = {chid: 0 for _, _, chid in channels}
    was_short = {chid: False for _, _, chid in channels}
    count = {chid: 0 for _, _, chid in channels}
    last_ttt = {chid: 0 for _, _, chid in channels}
    # the cards' time tags: in software-trigger mode testDAQ triggers them one after the other (~0.2 ms apart);
    # otherwise one trigger reaches them all, their clocks a few ns apart, as the lab's cards (C21: always 0.2 ms)
    board_offset = {b.brdID: int(j * 105698) if g.trigmode == 3 else (j % 3) for j, b in enumerate(cfg.boards)}

    t0 = last_print = time.monotonic()
    next_trigger, t_all, tot_bytes, n_evt, evt_time_max = t0, 0, 0, 0, 0.0
    while True:
        now = time.monotonic()
        t_all = int(now - t0)
        if now - t0 >= g.daqruntime:        # the time is checked on every pass, as testDAQ does since 2026-11-07
            break
        if stop_requested:
            say(f"stop requested at t {t_all} s, ending the run")
            break
        if now - last_print > 2:
            say(f"t {t_all} s  bandwidth {tot_bytes / (1024 * 1024) / (now - last_print):g} MB/s  nEvtTot {n_evt}")
            last_print, tot_bytes = now, 0
        if out is not None and in_file > args.part_bytes:     # testDAQ: a new file once the last one passed the limit
            say("closing file ")
            out.close()
            part += 1
            out, in_file = open_part(), 0
        if now < next_trigger:
            time.sleep(min(0.05, next_trigger - now))
            continue
        next_trigger += 1 / rate
        tick = int((now - t0) * TICKS_PER_S) + int(0.02 * TICKS_PER_S)
        for b, c, chid in channels:
            if rng.random() < args.missing:
                continue
            nsamps = SHORT_LENGTH if rng.random() < args.short else full
            nsamps = min(nsamps, cut.get(b.brdID, nsamps))
            if was_short[chid]:
                tbusy[chid] += int(rng.integers(2.4e8, 2.6e8))   # busy after a cut waveform, as in run00001
            was_short[chid] = nsamps < full
            ttt = tick + board_offset[b.brdID]
            wave = rng.normal(pedestal[chid], 2.2, nsamps)
            at = 2 * g.pulse_pre
            if args.pulse and at < nsamps and rng.random() < 0.5:     # 2-sample rise, 30-sample fall
                k = np.arange(nsamps - at)
                shape = np.minimum(k / 2.0, 1.0) * np.exp(-np.maximum(k - 2, 0) / 30.0)
                wave[at:] += (1 if b.pulsePolarity >> c & 1 else -1) * args.pulse * rng.uniform(0.3, 1.0) * shape
            samples = np.clip(np.rint(wave), 0, 16383).astype("<u2")
            if out is not None:
                data = HEADER.pack((0xB1 << 24) | (24 + 2 * nsamps), chid, ttt, tbusy[chid]) + samples.tobytes()
                if len(data) > room:            # a full disk: the part that fits, nothing after it, no error
                    data = data[:int(room)]
                room -= len(data)
                out.write(data)
                in_file += 24 + 2 * nsamps
            tot_bytes += 24 + 2 * nsamps
            n_evt += 1
            count[chid] += 1
            last_ttt[chid] = ttt
            evt_time_max = max(evt_time_max, ttt * 2e-9)
        if out is not None:
            out.flush()

    now = time.monotonic()                  # testDAQ's last bandwidth line, after its last read
    t_all = int(now - t0)
    say(f"t {t_all} s  bandwidth {tot_bytes / (1024 * 1024) / max(now - last_print, 1e-9):g} MB/s  nEvtTot {n_evt}")
    if out is not None:
        say("closing file ")
        out.close()
    say(f"daq run time {t_all} evtTime_max {evt_time_max:g} sec ")
    for _, _, chid in channels:
        rate_hz = count[chid] / evt_time_max if evt_time_max > 0 else 0
        say(f"ch {chid} rate {rate_hz:g} Hz  tmax {last_ttt[chid] * 2e-9:g} tbusy {tbusy[chid] * 4e-9:g} sec ")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
