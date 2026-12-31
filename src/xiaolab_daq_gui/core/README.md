# The data and the configuration

Back to the [README](../../../README.md). The code here needs no web server: `daqconfig.py` (the `testdaq.conf` model, its reading, writing and checks), `rawstream.py` (testDAQ's `.dat` files, also while they grow), `rootfile.py` (raw2root_new's ROOT files, with uproot), `eventbuild.py` (every card per trigger), `livestats.py` (the counters of the Run page and the Overview), `testdaq_output.py` (what testDAQ prints: each card's state, the progress, the errors), `system.py` (disk, memory, running programs).

## What the trigger settings do

The Configuration page explains each setting next to it, with its value in samples and time (1 sample = 2 ns).
Some of it is not in the comments of `testdaq.conf`; it comes from `testDAQ.cpp`, the board library
(`libAD9694.so`, read with `objdump`) and the data of 2026-11-06:

- **The threshold counts from the channel's own baseline, in the pulse's direction; it is not an ADC level.**
  testDAQ keeps `chX_threshold` as an unsigned 16-bit number and the library passes it to the board unchanged
  (the library's `use_dynamicBase` is on by default; testDAQ does not change it). In run 36 (self-trigger,
  positive pulses, threshold 100) the trigger fired when the pulse reached 8274 = the channel's baseline 8174 +
  100: with that level the first sample above it falls on the same two neighbouring samples before 2 × pulse_pre
  in 99 % of the waveforms, with 8192 + 100 = 8292 only in 90 %. The baselines lie at 8173–8663 (runs 29 and 34, all 64
  channels; noise σ typically 2.2 counts, 2.1–4.7). Runs 27, 28 and 30–33 used thresholds of 8500–9000 meant as levels:
  baseline + 8500 is above 16383, so nothing triggered and they recorded no waveforms. The Check warns about
  thresholds of 8192 or more; negative ones are refused (testDAQ would send −100 as 65436).
- In self-trigger mode only the channel that crosses its threshold records, and its record grows by the
  samples above the threshold (run 36: square pulses of 10 µs gave records of about 13 000 samples instead of
  8002). The crossing is 5–6 samples (10–12 ns) before sample 2 × pulse_pre, where the trigger line is drawn.
- Start mode 3 waits for the first trigger at most 10 s; if not every board has started by then, testDAQ stops.
- **The run number.** With *a folder for every run* (the default) the server picks it, 1 + the highest number in the raw data folder, makes `runNNNNN/dat` for the .dat files and tells testDAQ both (`rawdataFileDir` and `runNumber` in the run's testdaq.conf); the converter writes the ROOT files to `runNNNNN/root`. Without it testDAQ takes the newest .dat of the folder and adds 1.
- **The raw data folder** goes to the shell (`cd FOLDER ; ls -tr run*.dat`, testDAQ.cpp:340): a blank in it gives every run the number 0, and `; $( ) ` …` would run a command. The Check refuses blanks and those characters. A relative folder counts from the configuration file's folder (as the page shows it); the server gives testDAQ the full path.
  Only in start mode 3 do the cards start together, so that their trigger time tags can be compared (in run 50 the
  cards' tags differ by fixed offsets of up to ±5 ns, with a jitter of about 30 ps).
- Software trigger mode triggers about once a second (testDAQ's `sleep(1.5)` sleeps 1 s). Until 2026-11-07 testDAQ
  looked at the run time only every 2 s, so a run lasted `daqruntime` rounded up to an even number of
  seconds (1 → 2 s, 5 → 6 s; runs 29–43 show it in their trigger times). The testDAQ built that day checks it
  on every pass and prints a last `t N s … nEvtTot` line after its last read, so the Run page gets the final
  run time and count (software trigger mode can still run up to 1 s longer). A new `.dat` file starts every
  2 GiB. Out of range, the library uses pulse_pre = 20 (outside 5–1020) and trig_pre, trig_post = 1 (for 0).
- **Reading the boards** (testDAQ of 2026-12-16, `multiThread` in global_config, default 1). With 1, one thread per
  board receives its data (`recvData` waits at most 1 s: the library sets that receive timeout on the socket) and one
  writer thread counts the records and writes them in the order they arrive; each board's records stay in order. At
  most 1 GiB may wait to be written; then the board threads wait and testDAQ prints `warning: writing is slower than
  reading` (the log shows it as an error line). With 0 the boards are read one after another, as before. testDAQ
  prints which (`multi-thread reading: N board threads and a writer thread` or `single-thread reading: …`); a
  testDAQ built before 2026-12-16 ignores the key. In both modes damaged data (`wrong eventSize`) or a data file that
  cannot be made now end the run like Stop (file and boards closed, exit code 1); before, testDAQ quit at once.
- **The record limit** (`pulse_lim` in a board's group, optional, card D5Q7). The board library writes 32500 (pairs of
  samples) into every board; a testDAQ that knows `pulse_lim` writes the board's own value instead (2000 gave records
  of 3990 samples, 8 µs), and one without it ignores the key. Without the key (an empty field on the page, the
  default) the file has no such line. Only whole numbers from 10 (records of 10 samples) to 32500 are taken (testDAQ
  has the same range; one built before 2026-12-31 starts at 600 or 1200 and stops on a smaller value), and the
  **Check** warns when a limit ends every record before the end of the trigger window, and says so when the records
  end before the trigger (no pulse in them). The record lengths are calculated (2 × limit − 10 samples): on the
  boards only 600, 1200 and 2000 were measured, and no limit below 600 was ever tried there. raw2root_new always takes
  the first 20 samples for baseline and rms, so at limits 10-14 (records of 10-18 samples) it mixes in samples of the
  record before (130 ADC off at 10, in a test of 2026-12-31), and its area (samples 35-100) is wrong below 56. The
  page's own reading of the records (live and file views, the event file) is right at every limit.

## The files of a run

| File | What it is |
|---|---|
| `run#####_file####_DATE_TIME.dat` | what testDAQ writes (below); a new file every 2 GiB |
| `NAME.conf` next to it | the exact configuration of the run, readable by `testDAQ -c`, with the note and the run's facts (run folder, who started it and when, how it ended) as `#` comment lines on top; it stays with the data wherever they are copied, and the page compares a file it opens with it |
| `NAME.root` | raw2root_new's ROOT file, written after the run when *Convert to ROOT after the run* is on (off by default), or from Tools (as `NAME.root.part` until it is checked to hold the same waveforms per channel as the `.dat` file) |
| `NAME_events.root` | every card per trigger (below), when Build events is on or asked for in Tools |
| `<save folder>/<date>_<time>/` | the run record: `testdaq.conf` (with the note), `testdaq.log` (all testDAQ printed), `run.json` (who, when, how it ended, the data files, the waveforms, the ROOT and event files, the sequence step), `raw2root.log`, `eventbuild.log`, `NAME.info.txt` |

**`.dat` files** (event packer v1, see raw2root_new.cpp): one record per waveform of one channel, little-endian: `uint32` header (bits 31–24 the protocol 0xb1 or 0xb2, bits 23–0 the record size in bytes, header included), `uint32` id (10000 + 10·brdID + channel), `uint64` ttt (the trigger time tag, 2 ns ticks of the card's clock; the cards step it by 4 ns), `uint64` tbusy (the channel's busy counter, cumulative), then (size − 24) / 2 `uint16` ADC samples (14 bits). The baseline is the mean of the first 20 samples.

**ROOT files** (raw2root_new): one TTree per channel, `ch<id>`, one entry per waveform in the order of the `.dat` file: `ttt`, `tbusy`, `nsamps`, `chdata[nsamps]` (the samples), and what raw2root_new derives from them (`baseline`, `rms`, `area`, `xmin`, `xmax`, `t2prev`). Check one against its `.dat` file: `python -m xiaolab_daq_gui.core.rootfile RUN.dat RUN.root` (exit code 0: the same waveforms, 1: not, 2: unreadable). About 6 MB/s (a 2 GB file in about 5.5 minutes).

## Every card per trigger (`NAME_events.root`)

The cards write one record per channel; `NAME_events.root` puts them together: one entry per trigger, with the waveform of every channel of every card that has one (as Vx27webDAQ's built file, after WaveDump2's "multi-board single file").

- **The events**: in time order, an event begins at the first waveform that is in no event yet and takes the following ones within the window after it (1000 ns at first: Settings, *event window*), until a channel comes a second time (that waveform begins the next event). So every waveform of the file is in exactly one event and an event has at most one waveform of each channel; the builder checks that every waveform is in an event. With an external trigger (trigger modes 1, 2) an event is one trigger; in self-trigger mode it is the channels that fired together, and a channel alone is an event of one.
- **The cards' clocks**: their time tags compare only in start mode 3 (they start on the same trigger). In another start mode with several cards each card has its own events (an event never takes waveforms of two cards), in time order. The start mode comes from the run's configuration (`NAME.conf`, or the run record); when it is not known, the cards are taken together.
- **Software trigger** (trigger mode 3): testDAQ triggers the cards one after the other, up to about 1.3 ms apart (runs 29 and 37), about once a second; the window is then at least 10 ms, so that one software trigger of all cards is one event (the file's `settings` says so).
- **A damaged `.dat` file** (a record header that is not one, e.g. a tail of zeros): the page, the ROOT check and the builder read it up to the damage and say where; raw2root_new's ROOT file of the waveforms before it is kept, marked *damaged*.
- **Each 2 GiB part alone**: the builder takes one `.dat` file, and testDAQ starts the next part between two blocks it read from the cards (each card's block at most 1 MiB), not between two triggers. So near the end of a part some triggers have the records of some cards in this part and those of the other cards in the next: each such trigger becomes two incomplete events, one in each part's `NAME_events.root`. That is up to about 0.5–1 % of the events (a busy run with 8 cards: up to 8 MiB of each 2 GiB part at each of its two ends); far fewer at low rates, none in a run of one part.
- **Tree `events`**: `ttt`, `time_ns` (of the event's first waveform), `n_channels`, `n_cards`, and per channel of the file (raw2root_new's names) `ch<ID>_found`, `ch<ID>_ttt`, `ch<ID>_dt_ns` (its time minus the event's, ns), `ch<ID>_tbusy`, `ch<ID>_baseline` (first 20 samples), `ch<ID>_nsamps` and `ch<ID>_chdata[ch<ID>_nsamps]` (0 and no samples when the channel is not in the event). A string `settings` (JSON) holds the file, the window, the cards together or apart, the counts, each channel's waveforms and the configuration's text.
- By hand: `python -m xiaolab_daq_gui.core.eventbuild NAME.dat [OUT.root] [--window NS] [--config testdaq.conf] [--per-card | --across-cards]`; it prints `processed N %`, `built …`, and `check: N waveforms in the .dat file, M in the events` (exit code 0 when they agree, 1 when not, 2 when the file cannot be read). Run 50 (1.67 million waveforms, 285 MB) builds in 20 s.
- In run 50 (a square wave into one channel of each card, self-trigger), each channel fired every 1 µs in bursts, and the cards' bursts rarely overlapped: most events hold one channel, 608 hold all 8.

In ROOT: `events->Draw("ch10021_dt_ns", "ch10010_found && ch10021_found")` gives card 2's time against card 1's; `events->Draw("ch10010_chdata:Iteration$", "", "l", 1, k)` draws one waveform of entry k.
