# The page and the server

Back to the [README](../../../README.md). The code here: the server (`server.py` the JSON interface and live events, `station.py` the shared state, `runs.py` the run, `sequence.py` run sequences, `converter.py` ROOT conversion and event building, `files.py` data files, `tools.py` analysis jobs and the link check, `accounts.py`, `settings.py`, `wrapper.py` around testDAQ, `cli.py` the command line) and the page in `static/` (HTML, CSS, JavaScript modules; `i18n/zh.json` the Chinese texts; `vendor/uplot` the plot library, uPlot, MIT).

## Who may do what

| Role | May |
|---|---|
| **viewer** (and anyone not signed in, while guests are allowed) | watch the run and everything on every page; open data files (the waveforms on the Run page, the Overview and Timestamps in Tools); convert a `.dat` file to ROOT, build its events, save events as text; run the analysis scripts; check the card links |
| **operator** | and control the DAQ: start, stop and kill runs and run sequences; edit, save and open the configuration; change the server settings, except the programs |
| **admin** | and manage the accounts (add, role, new password, remove), decide whether guests may look in, choose the programs and scripts the service account runs (testDAQ, raw2root_new, the analysis Python and scripts, the ROOT setup), and read the activity log |

Passwords are set by an admin (Users page, or `xiaolab-daq-web user …`, see [INSTALL.md](../../../INSTALL.md)); each user can change their own (account menu, top right). Every action is written to the activity log with the account that did it, and every run's `run.json` says who started and stopped it.

Every page works in light and dark (it follows your system until you choose) and in English and 中文. The dividers between sections can be dragged; your browser keeps their positions. A page open while the server is updated loads again by itself (once per version; it first sends the Configuration page's edits); when the top bar shows two versions, press Ctrl+Shift+R. A request without an answer is given up after 30 s (3 minutes for data files).

## Run page

The waveforms take the left; the right column has the tabs **Plot**, **Progress** and **Setup** (the tab is kept for your browser), above testDAQ's output.

**The run bar** (operators):
- **Check links**: pings every card; the dot before its address on the Progress tab turns green (replies), red (no reply) or stays grey (not checked).
- **Start run**: asks once more, with the facts of the run (boards, run time, where the data go, free disk space) and the note for a last edit. Start sends the version of the configuration the question showed; when the settings changed meanwhile (another operator), the run does not start and the page says so (the same for the start of a sequence and the settings its window showed).
- **The note line** under the run bar: the note of the run going, else the note of the next run. While a run goes, **edit** changes the note of that run only (its sequence line stays after it); the note on the Configuration page is the note of the next runs and no longer changes the run going (D1Q11, v1.0.40). `run.json` keeps the note at the start (`note_at_start`) and every edit (`note_edits`: when, who, the new note); `NAME.conf` has the note as it is now and a line per edit; the run folder's `testdaq.conf` keeps the note at the start.
- **Sequence…**: runs one after the other with nobody at the page (as in WaveDump2's settings scripts): *repeat* N runs, or *scan* one setting over a list of values (typed, or *from … to … in steps of …*), each value for R runs: the threshold of every read-out channel of one board or of every board (the channels not read out keep theirs), or pulse_pre, pulse_post, trig_pre or trig_post; each run of T seconds. *Show the runs* lists every run, the time they take, and warns about the disk space. Each run is an ordinary run of a copy of the configuration with the step's change (the configuration being edited is not changed); its note gets a line naming the sequence and the step (e.g. `sequence 20261112_141500: run 2 of 6 · threshold = 150 on every board`), and its `run.json` a `"sequence"` entry. The next run starts 3 s after one ends; a testDAQ someone else started is waited for, up to 2 minutes, and a run that cannot start for a file-system error (a network folder or the disk away for a moment, the raw data folder missing or not writable) is tried again 4 times, 30 s apart, each try in the activity log. A run that fails stops the sequence unless *stop the sequence when a run fails* is off. The line under the run bar shows the run going and its step, with **Stop after this run** (the run finishes, no further one starts); **Stop** ends the run and the sequence. No other run can be started meanwhile. A sequence keeps the simulator setting it started with. After a server restart (an install, a crash) it goes on by itself: its run is followed to its end, then the next run starts as planned (the line says *resumed after a server restart at …*). Not after a restart of the computer (the setup may be off then): it is marked *interrupted*, and a sequence that ended by itself (interrupted, or stopped by a failed run) stays on the line, in warning colour, until the next one starts.
- **Stop** sends testDAQ a SIGTERM: it ends the run at its next check and closes the data file and the boards. **Kill** becomes possible 15 s after Stop, for when testDAQ does not react; it can lose the end of the data file and leaves the boards running. A testDAQ still running 2 minutes after its run time (counted from when its boards run) hangs: the server sends Stop, and Kill 5 minutes after a Stop it did not end with; the run is marked failed with the reason (activity *run overdue*), and a sequence goes on as after any failed run.
- **Write the .dat file** (`writeRawFile`; on the Configuration page until v1.0.35): whether the next run keeps its waveforms in `.dat` files; off, the run is only shown live (see *Without the .dat file* below). It is a setting of the configuration of the next run: **Save** on the Configuration page writes it into the file, and a run or sequence going keeps its own (a change during one says so). With it off, Start and the start of a sequence ask first whether runs that keep no data are meant; the server refuses such a start the page did not ask about (`display_only_ok`). Not with the simulator, which keeps no real data either way.
- **Convert to ROOT after the run** and **Build events** (see [the data](../core/README.md#every-card-per-trigger-name_eventsroot)) are the settings of the same name.

**Progress**: run time, triggers and trigger rate (of the master card, the rate over the newest 10 s), bandwidth (and its plot), waveforms, data file, the ROOT conversion or event building, and one row per card (click it to see its waveforms): its state, triggers, trigger rate, short and missing waveforms and busy rises (`tbusy` going up); *quiet N s* marks a running card that has sent no trigger for 5 s (or 3 of its trigger intervals).

**Setup**: the cards from the configuration being edited, in chain order, the trigger master first: the TRIG2 → TRIG1 cable between them with what it carries in this setup (the start in start mode 3, the trigger in trigger modes 1 and 2), a pulser into the master for an external trigger, and per card its channels read out, its window, what it triggers on (its channels with their thresholds and pulse direction, TRIG1, or testDAQ's software trigger) and starts with, and the state, triggers, rate, short and missing waveforms of the run going or the last one.

**The waveforms** (the **Plot** tab holds every control):
- **Source**: *Live* (the newest second of the run going, else of the last run, shown anew once a second: each channel's newest waveform, or the mean, FFT or histogram of its records of that second, made by the server; the line under the subtitle says how old the newest trigger shown is, in warning colour from 5 s) or *File* (**Open file…**: any `.dat` or ROOT file in the data folders; **Close file** lets go of it: the plots show nothing until Live or another file is chosen, also after a reload, and the server closes it).
- **View**: *Channels* (the channels of one board, each in its own plot) or *Combined* (up to 16 channels of any boards in one plot, from one moment: the first channel chosen is the reference; live, its newest record that the most other channels share, from a file its record *k*; of every other channel the record nearest in time, if within the matching window, ±1 µs at first; **Time 0** at each trigger, or every channel placed by its trigger time tag against the reference, so a pulse split into several boards lines up; the y axis in mV or ADC counts from each baseline, or raw ADC; traces 9–16 dashed; point at the plot for every trace's value and sample).
- **Channels…** shows or hides each of the board's 8 channels (*All*, *Read out*, *None*; channels not read out are drawn faint; each board keeps its own choice in your browser); **×** on a plot closes it (the server is no longer asked for that channel; with no plot open nothing is asked). Click a card on the Progress tab to see its board.
- **Trigger** (from a file), **Pause** (live: keeps what is shown, every sample, so that zoom and Measure work on that copy; another board, plot type or average takes the newest again).
- **Plot**: *Waveforms*; *FFT* (each waveform's power spectrum, its mean taken off and a Hann window, in dB of full scale up to 250 MHz); *Histogram* (how often each ADC value came: live in the records of the newest second, at most 512 and 1,048,576 samples a channel; from a file over the triggers shown so far). **Average**: each record, or the mean of the newest 4, 16 or 64 (waveforms and FFT; live, of the newest second: fewer when the channel had fewer records in it, or long records: at most 262,144 samples a channel; a live spectrum of long records shows the highest of each group of neighbouring frequencies, 4,096 at most); **Restart** (a file) starts the means and histograms again.
- **Y axis**: ADC counts, or mV from the baseline (about 0.11 mV a count, as testdaq.conf says). **ADC range**: Auto, Full scale 0–16383, Custom, or each channel's baseline ± N.
- The x axes give each sample and, under it, its time from the trigger (sample 2 × pulse_pre is time 0; 2 ns per sample; from the first sample when the data's settings are not known), and so does the value under the pointer; the cursor is one dashed line on all 8 plots at once, labelled with its sample and time, and each plot's readout gives its value there.
- Drag across a plot, or turn the mouse wheel over it (around the pointer), to zoom all 8 plots to the same samples, shown in full detail; double-click or **Reset zoom** to go back.
- **Lines**: dashed lines at the trigger time (sample 2 × pulse_pre) and at each channel's threshold (its baseline − the threshold for negative pulses, + for positive ones; marked *not used* in trigger modes 1 and 3), from the settings the data were taken with.
- **Mouse: Measure**: a drag marks the same range on all plots, and a table under them gives for each channel min, max, mean, σ, the peak against the baseline and where it is, the samples at both edges of the range and their difference (like two cursors), and the area against the baseline (ADC·ns), from all the samples; **Clear** ends it. ⤢ shows one channel alone.
- A waveform is *short* when it has fewer samples than a full record of the settings it was taken with: its run's testdaq.conf, or `NAME.conf` next to the file, or, for a file that has neither, the file's most common record length (the line under the title says which). A file's note is shown under the controls.

## Configuration page

Every setting of `testdaq.conf` (but *Write the .dat file*, on the run bar of the Run page) with its allowed range, what it does and its value in samples and time (see [what the trigger settings do](../core/README.md#what-the-trigger-settings-do)); the **Check** list says what testDAQ would refuse and warns about likely mistakes (a threshold meant as an ADC level, several boards without start mode 3, ...). **Set all thresholds…** gives every channel of every board one threshold; each board has *threshold for all channels*, **Move up/down** (the first board is the trigger master), **Remove**; **Add board**, **Copy board 1's channel settings to all boards**. The **Note** says what the runs are about; it goes with the configuration (Save writes it into the file as comments, opening a file brings it back) and with every run (it takes the note as it is when the run starts; edits during a run go into that run's saved copies too). A run sequence's later runs take it too, each as it starts (with the sequence's own settings): while a sequence goes, a notice under **Open…** says that opening another configuration or editing the note changes their note (the user's choice in card D7Q6, 1.14).

Edits are kept on the server for the next run (everyone sees them); **Save** writes them into the file, **Save as…** into another one (it starts next to the file loaded when **Save** may write it; else, for a run's record, a NAME.conf next to its data file or a file the server may not write, in the *folder of the configuration files* of the Settings page, or at /), **Open…** reads one (it starts in the *folder of the configuration files*, else at /), **Reload from file** reads the file again. Two people editing at once do not undo each other: every edit names the version of the configuration it started from, and one made on an older version (someone else's edit, a note, a settings change, a server restart) is refused with the configuration as it is now; the page then puts its own changes onto that one, field by field (each threshold on its own; boards by place, or by brdID when boards were added, removed or moved on this page) and sends them once more. An edit the server did not take is marked *not sent to the server: why* and sent again (with the next edit, or after 5 s when the server did not answer); a page that closes or loads again sends what waits. **Open…** and **Reload from file** ask before they drop edits not yet saved or sent, and **Save** sends what waits first and saves only when that worked. A newer configuration that comes while you type in a field is shown when you leave the field.

The file choosers: data files (the waveforms, Tools) are chosen inside the data folders only, by everyone. Operators choose configuration files, programs and folders (Configuration and Settings) anywhere the service account can read: shortcuts to its home, the configuration's folder, testDAQ's folder, the data folders and the whole computer; a filter (.conf files, programs, all files) and hidden files on request; the path can be typed or pasted too (Enter goes there). **Save as…** names a new file or replaces one after a second Save.

## Tools page

Each tool is a section you open and close with its title bar (kept for your browser; **Open all**, **Close all**):
- **Overview of all channels**: one number per channel for all boards as a heat map (waveforms, rate, short and missing waveforms, tbusy rises, newest mean and σ), live or for a whole file; hover a cell for all its counters.
- **Timestamps**: every waveform of a `.dat` or ROOT file in time order, from the trigger time tag it carries: card, channel, `ttt` (the cards' clock in 2 ns ticks) and its time in seconds, the interval to the previous waveform of the same channel, the record length and `tbusy`; one page at a time, for one card or channel if chosen; **Go to time** jumps to the page of a time; the line above the table gives the first and last trigger time, i.e. how long the data really run.
- **Data file**: **Convert to ROOT** (a `.dat` file → `NAME.root`, checked, never over an existing one); **Build events** (`NAME_events.root`, every card per trigger, with its window); **Text file** (the same events as text: from event *k*, *n* events, one card or all; per event its time tag, channels, their times and lengths, then one row per sample and a column per channel; at most 20 million samples, one export at a time on the server); **Analyze baseline** (`analyze_baseline.py`) and **Plot waveforms** (`plot_waveforms.py`) on a ROOT file.
- **ROOT conversions**: the conversion or event building going (with **Stop converting**), and the ones before it.
- **Jobs**: what each analysis job printed (one at a time, one thread each); **Your outputs**: the plots open on the page, every file can be downloaded.

## Settings and Users

**Settings**: the server's settings (operators change them; each path has **Choose…**, the extra data folders **Add folder…**): the configuration loaded at start, the folder of the configuration files (where **Open…** of the Configuration page starts, and **Save as…** when **Save** may not write the file loaded; empty: /), the testDAQ and raw2root_new programs, the analysis scripts, the Python with ROOT and the ROOT setup (`thisroot.sh`) for them, the save folder, more data folders, the simulator and its options, *Convert to ROOT after the run*, *Build events after the run* and the *event window*, how often the live view reads the data file (its counters; the plots take the newest waveforms once a second), *reading after a run* (how long the live view may still read the data it has not read yet when a run ends: 10 s by default, 0 to 600; see below); and this browser's theme, language and layout. **Users** (admins): the accounts, whether guests may look in, and the activity log.

## How a run works

The server never talks to the cards itself. For a run it:

1. writes the configuration, with the note, into a new run folder in the save folder,
2. starts `testDAQ -c <run folder>/testdaq.conf` apart from itself (in a session of its own, through `wrapper.py`), with its output going to `testdaq.log`,
3. follows `testdaq.log` and the growing `.dat` file, for the state of every card, the progress and the live waveforms, and writes `NAME.conf` next to every data file `NAME.dat` (when testDAQ opens the file, again when the run's note is edited on the Run page, and at the end),
4. after the run, reads what is left of the data for *reading after a run* seconds at most (Settings, 10 s by default), writes `run.json`, and queues the conversion of each `.dat` file to ROOT (and its events, when Build events is on): one file after the other, at the lowest priority with one thread; a new run may start meanwhile.

**When the live view cannot keep up** (testDAQ writes faster than the server reads, e.g. a low threshold with many cards), it is still behind when the run ends. Until v1.0.34 the server then read on to the last byte, and the next run (also the next of a sequence) waited, for many minutes after a run of tens of GB. Now it stops after *reading after a run* seconds; the data files are complete all the same (testDAQ wrote them; only the live count is short). Such a run's counts say so: `run.json` has `"waveforms_in_files": null`, `"live_stats_complete": false`, and what was read (`waveforms_read`, `bytes_read` of `bytes_in_files`); `NAME.conf` says how many waveforms were counted in what part of the data; the Run page says *the live view read 62 % of the data file before the next run*, and the counters (Progress, Overview) *counters incomplete*. Their missing waveforms are not settled for the last triggers read, which would count the waveforms still unread as missing. A run read to its end has `"live_stats_complete": true` and shows what it always showed.

**Without the .dat file** (*Write the .dat file* off on the Run page, `writeRawFile = 0`) the run is still shown live, but nothing of its data is kept. testDAQ itself throws the waveforms away after counting them when it writes no file, so the server gives it a folder of its own instead of the raw data folder: `display_only/<run>` in the state folder, which no page can open. The live view reads testDAQ's files there as usual (a new one every 2 GiB) and deletes each once it has read it to its end. At most two wait on the disk; if testDAQ gets two files ahead, the oldest is skipped and the run's errors say so. When the run ends, the newest waveforms stay in memory for the Combined view, and the folder is deleted. The run folder keeps its record (`testdaq.conf`, `testdaq.log`, `run.json` with `"display_only": true`); there is no `NAME.conf`, ROOT file or event file. A folder left by a server that was not running when such a run ended is deleted at the next start. A server that restarts during such a run follows it again, but its per-card counters miss the files the earlier server had already deleted. Start refuses such a run if the state folder's disk has less than 6.4 GB free (less for a short software-trigger run).

Because testDAQ runs apart from the server, **a run goes on when the server stops or restarts** (an update, a crash): the next server finds it again (`current_run.json` in the state folder, the wrapper's pid and exit files) and follows it to its end. The ROOT queue and a run sequence are kept there too (a sequence goes on after a restart of the server, not after a restart of the computer).

## The JSON interface

Everything the page does goes through these routes (`server.py`); changes need the page's header `X-XIAOLAB: 1` and come from the page's own address only; the live events come over the WebSocket `/api/events` (a `hello` with the whole state, then each change).

| Route | Who | What |
|---|---|---|
| `GET /api/state`, `/api/events`, `/api/me` | viewer | the whole state; the live events; who you are |
| `POST /api/login`, `/api/logout`, `/api/password` | anyone, viewer | sign in and out, your own password |
| `GET/POST /api/users`, `PUT/DELETE /api/users/{name}`, `GET /api/activity` | admin | the accounts and the activity log |
| `GET /api/run/preview`, `POST /api/run/start`, `/stop`, `/kill` | operator | the run (Stop also ends a sequence) |
| `PUT /api/run/note` | operator | the note of the run going (`{note}`, without a sequence's line; 409 when no run is going) |
| `POST /api/sequence/plan`, `/start`, `/stop` | operator | run sequences (`stop` with `{"now": true}` stops the run going too) |
| `POST /api/links/check` | viewer | ping the cards |
| `GET/PUT /api/config`, `PUT /api/note`, `POST /api/config/save`, `/open`, `/reload` | viewer reads, operator changes | the configuration (`base`: the version an edit started from; 409 with `current` when it is older) |
| `GET /api/config/target?path=` | operator | whether **Save** may write the configuration into that file (default: the file loaded): `{ok, why}` |
| `GET/PUT /api/settings` | viewer reads, operator changes | the server's settings |
| `GET /api/browse` | operator | the operators' file chooser (anywhere the service account can read) |
| `GET /api/files/list`, `info`, `waveforms`, `overview`, `timestamps`, `combined`, `events_text`; `POST /api/files/close` | viewer | data files in the data folders |
| `GET /api/live/waveforms`, `/api/live/combined` | viewer | the run going (else the last run); waveforms: each channel's newest record, or with `agg=mean\|fft\|hist` and `n` (1–64) the mean, power spectrum or histogram of its records of the newest second (`agg`: `count` records); `age_s` per channel and `data_age_s` (the newest) say how old the data are, at `server_time` |
| `POST /api/root/convert`, `/api/root/build`, `/api/root/cancel` | viewer (cancel: operator) | ROOT conversion and event building |
| `POST /api/tools/run`, `/cancel`, `GET /api/tools/jobs`, `job`, `outputs`, `output` | viewer | the analysis jobs and your outputs |

## Adding a tool

A tool is one module in `static/js/tools/`. Its default export says what the Tools page shows and what the tool does:

```js
import { T, t } from "../i18n.js";
import { h } from "../ui.js";

export default {
  id: "mytool",                       // unique; the browser keeps open or closed under this name
  title: T("My tool"), summary: T("what it is for, in a few words"), icon: "chart",
  open: false,                        // closed the first time
  badge: (app) => "",                 // optional: a short text on the title bar, from app.state
  make(body, ctx) {                   // runs when the section is opened the first time
    body.append(h("p", t("Hello")));
    return { update(type, msg) {}, unmount() {} };   // live events (type "stats", "run", "job", ...)
  },
};
```

Import it in `static/js/tools/index.js` and put it in the list where it should appear, and add its texts to `i18n/zh.json` (`./run_tests.sh` says which are missing). `ctx.app` is the page's shared state, `ctx.open(id)` opens another tool, and `ctx.on(name, fn)` / `ctx.emit(name, data)` let tools tell each other things. Something the server has to do for it (a script, a file) goes into `tools.py` and a route in `server.py`, like the analysis jobs.
