# Changelog

Version numbers are vMAJOR.MINOR.PATCH, and every version is a git commit with that tag. PATCH goes up by 1
with every change. MINOR (a bigger step) and MAJOR (major changes, releases) change only by hand, with
`./version.sh minor` or `./version.sh major` (or by changing the number in `__init__.py`, then
`./version.sh commit`). Write what changes under "Unreleased"; `./version.sh` moves it under the heading of
the new version.

## Unreleased

## v1.0.160 (2026-12-31)

- Waiting page connects after a sign-in elsewhere: a page waiting because guests were full no longer stops trying to connect when the person signs in in another tab before the page ever connected (a bug of v1.0.156, found by the senior)

## v1.0.159 (2026-12-31)

- Simulator obeys the record limit: the stand-in testDAQ of the tests now ends records after 2 x pulse_lim - 10 samples, as the boards do, so that the tests can cover short records (the senior's review)

## v1.0.158 (2026-12-31)

- Clear answers in two rare cases: the converter now also names a file of another account, and an Origin header that cannot be read gets 403 instead of a server error (the senior's finding 5)

## v1.0.157 (2026-12-31)

- Damaged sign-in entries dropped: a sessions.json entry without a name is now dropped when the server reads the file, instead of giving server errors later (the senior's finding 4)

## v1.0.156 (2026-12-31)

- Top bar shows an ended sign-in: a page whose sign-in ended while it could not connect now shows it in its top bar at once, with Sign in (the senior's finding 3)

## v1.0.155 (2026-12-31)

- Text export in the viewers' threads: the text export of events and its check now run in the viewers' own threads, so that many checks at once can no longer make the run's own work wait (the senior's finding 2)

## v1.0.154 (2026-12-31)

- Server lock free between two deleted parts: while no server runs, the wrapper of a run without the .dat file deletes one finished part at a time and leaves the server's lock free 0.3 s between two, so that a server that starts gets it; a server that cannot start names the pid only if that process lives (the senior's finding 1)

## v1.0.153 (2026-12-31)

- Record limit notes in the core README: the README now says that record lengths below 600 are calculated, not measured, and that raw2root_new is wrong at limits below 15 (baseline) and below 56 (area), while the page reads every limit right (the senior's review)

## v1.0.152 (2026-12-31)

- Check says when records end before the trigger: the Check's record-limit warning now says that the records end before the trigger and hold only baseline, no pulse, when 2 x limit - 10 is 2 x pulse_pre or less (25 or less with today's settings) (the senior's review)

## v1.0.151 (2026-12-31)

- MIT license: the project is now under the MIT license (file LICENSE), and the README says so

## v1.0.150 (2026-12-31)

- Record limit pulse_lim from 10: the page now accepts a record limit (pulse_lim) from 10 to 32500 pairs of samples (it was 600), to keep other uses open (the runs keep 600); it needs the testDAQ that takes 10 (950aca4e), installed first; the Check still warns when a limit ends every record inside the trigger window

## v1.0.149 (2026-12-31)

- Record limit hint about the live analysis: under each board's record limit, and in its tooltip, the Configuration page now says that the live analysis skips runs whose record limit it does not know, so ask data analysis before changing it

## v1.0.148 (2026-12-31)

- Record limit pulse_lim from 600 (card D8Q4): the page now accepts a record limit (pulse_lim) from 600 instead of 1200, so the LYSO board can end its records at 1190 samples (2.38 us); it needs the testDAQ that takes 600, installed first (card D8Q4)

## v1.0.147 (2026-12-31)

- Combined Pause no longer brings back an old event: in the Combined view, letting Pause go while the Channels view is shown now drops the kept event, so the next Pause no longer shows an old event as the one kept; a Combined view opened during Pause says it shows the newest event, taken when it was opened (the senior's E2 review)

## v1.0.146 (2026-12-31)

- Broken sessions.json no longer stops the server: a damaged sign-in file no longer stops the server from starting; it counts as no sign-ins (the senior's n2)

## v1.0.145 (2026-12-31)

- Sign-in waits 40 s for its answer: after many wrong passwords in a row, the page now says "wrong password" instead of "the server did not answer in time" (the senior's n1)

## v1.0.144 (2026-12-31)

- Live plots keep their own 2 threads: the live plots now have their own 2 threads, so people opening big data files on the Tools page can no longer stop them (the senior's D8-3)

## v1.0.143 (2026-12-31)

- Operators always get in; refused pages say why: operators and admins always get a live page; a page refused because too many are open now says why, in English or Chinese, and connects by itself later; guests may have 16 pages (the senior's D8-1, D8-2)

## v1.0.142 (2026-12-31)

- Pause in Combined keeps the event in full: Pause in the Combined view now keeps the event shown with every sample, so zoom, Reset zoom and the y axis work on it instead of fetching the newest live event; changing Match within, Time 0 or the channels takes the newest event again and says so (E2)

## v1.0.141 (2026-12-31)

- Events built per 2 GiB part, said on the page: beside Build events, the page and the README now say that each 2 GiB part is built alone, so a trigger split over two parts becomes two incomplete events (up to about 0.5-1 % of events) (A7)

## v1.0.140 (2026-12-31)

- Build folder and workspace checked: build.sh refuses a folder name with blanks or other unsafe characters, and a --workspace given on the command line must hold ad9694daqtrigchain; a workspace taken over from the installed service only gets a note (F14)

## v1.0.139 (2026-12-31)

- Trial builds leave the service alone: build.sh refuses a build with the service into another folder, and --no-service or --unit-dir on the service's own folder, so a trial build can no longer stop or replace the running page (F8)

## v1.0.138 (2026-12-31)

- Stopped sequence keeps its last run's end (review): a sequence stopped "after this run" now shows how that run ended even if it ended while the web server was restarting (the senior's S9)

## v1.0.137 (2026-12-31)

- Huge whole number in a sequence is a 400 (review): a sequence asked with an absurdly large number now gets a clear refusal instead of a server error (O3)

## v1.0.136 (2026-12-31)

- Stop looks for this run's wrapper only (review): Stop and the end of a run now only act on this run's own helper process, never another program that reused its process number (the senior's S7)

## v1.0.135 (2026-12-31)

- Damaged data file named as the reason (review): a run that fails because a data file is damaged now names that file instead of suggesting a full disk (the senior's S6)

## v1.0.134 (2026-12-31)

- Display-only parts deleted while no server runs: when a run is shown live only (no .dat file) and the web server is not running, the program now deletes its own finished temporary parts itself, so the disk no longer fills up (C14)

## v1.0.133 (2026-12-31)

- Server logs never written through a link: conversion and build logs are never written through a link (the job stops and says why), and the folders the server makes for itself are not group-writable (3b, D2)

## v1.0.132 (2026-12-31)

- web.json readable only by the service: web.json is now readable by the service account only, and the group can no longer write its folder; set at the next Settings Save (3b, B6)

## v1.0.131 (2026-12-31)

- Huge numbers in a configuration give a 400: the same number in a configuration edit is a clear 400 instead of a server error (O2)

## v1.0.130 (2026-12-31)

- Huge numbers in Settings give a clear 400: a number like 9**400 on the Settings page is a clear 400; in web.json it falls back to the default and the server still starts (O1)

## v1.0.129 (2026-12-31)

- Shell check on the raw folder testDAQ gets: a relative raw folder of a configuration kept in a folder like "my confs" or "a;b" is refused before the start (3b, B14)

## v1.0.128 (2026-12-31)

- Open errors never show the file's text: when Open... cannot read a file, the error gives the line and the kind of problem, never text from the file (3b, B13)

## v1.0.127 (2026-12-31)

- Data folders that lead to / are refused: a data folder written "//", /proc/self/root or a link to / is refused on Save and left out if saved before (3b, D12)

## v1.0.126 (2026-12-31)

- Viewer work in own threads, live pages capped: heavy plot and file requests now have their own 4 threads so they never slow the run, and open pages are limited to 32 in all and 8 per name (3b, D8)

## v1.0.125 (2026-12-31)

- Text export ends after one hour: a text export still downloading after one hour now ends with a note, so the next export can start (3b, D14)

## v1.0.124 (2026-12-31)

- Other sites' pages cannot read the interface: pages from other sites, or from other programs on this computer, can no longer read the server's data through your browser (3b, D17)

## v1.0.123 (2026-12-31)

- Sign-out and new passwords close live pages: signing out, or setting a new password, now also closes the live connections of the sign-ins it ended (3b, D15)

## v1.0.122 (2026-12-31)

- Expired sign-ins removed from sessions.json: sign-ins that have run out are now removed from the server's sign-in file instead of piling up (3b, D13)

## v1.0.121 (2026-12-31)

- Password change waits after a wrong password: a wrong present password in "Change password" now makes the next try wait, the same way sign-in does (3b, D7)

## v1.0.120 (2026-12-31)

- Event window over 1 ms takes the limit (review): an event window above 1,000,000 ns kept by an older version becomes 1,000,000 ns at start instead of the default of 1,000 ns (the senior's S8, D16)

## v1.0.119 (2026-12-31)

- Old relative start file saved by Save (review): a start configuration that an older version kept as a relative path is taken as a full path, so plain Save works on it again (the senior's S4, E16)

## v1.0.118 (2026-12-31)

- Very long whole numbers give a clear 400 (review): a request with a whole number of hundreds of digits gets a short error message instead of a bare server error (the senior's S3, D10)

## v1.0.117 (2026-12-31)

- Discard lets the note box follow again (review): after Discard, the note box follows other people's note changes again right away (the senior's S2)

## v1.0.116 (2026-12-31)

- A typed note survives a clash of boards (review): a note typed while someone else also changed the list of boards is no longer replaced by the old note when it is sent again (the senior's S1, B12 with B7)

## v1.0.115 (2026-12-31)

- No lag line while last data are read (review): at the end of a run, while its last data are read, the plots no longer say they lag behind the run, since testDAQ has already stopped (the senior's S5, C10)

## v1.0.114 (2026-12-31)

- Save-target test follows B11's message: the test of Save's target check now expects the message B11 gives for a read-only file ("is read-only: Save as… another file"); the file is refused as before

## v1.0.113 (2026-12-31)

- Event window at most 1,000,000 ns (D16): the event-window setting accepts at most 1,000,000 ns, the most that Build events and the text export accept; a larger value saved before falls back to 1000 ns at the next server start

## v1.0.112 (2026-12-31)

- A failed start leaves no run folder (C16): a run that fails to start leaves no empty run folder and does not use up a run number

## v1.0.111 (2026-12-31)

- Kill checks the process it ends (C15): Kill can no longer end another program that got the old process number of the run's wrapper

## v1.0.110 (2026-12-31)

- Reading the last data is shown (C10): while the last data of an ended run are read (up to 10 s), the page shows "Reading the last data" and Stop and Kill are off; Stop no longer answers with an error then, and with a sequence going it stays on and ends the sequence

## v1.0.109 (2026-12-31)

- A stopped run's record says so (C9): a stopped run's NAME.conf end line says "stopped by NAME after T s of D s"; run.json's "ended" is when testDAQ ended, and run.json gets run_time_s, testDAQ's own measured run time

## v1.0.108 (2026-12-31)

- A killed run gives one reason (C6): a killed run gives one reason (the signal), no longer also "exit code 1"

## v1.0.107 (2026-12-31)

- Stop after this run records the last run (C5): after "Stop after this run", the sequence's list shows how its last run ended (before, it stayed "running")

## v1.0.106 (2026-12-31)

- Trigger counts, record-limit check (A6, A8, B9): in self-trigger mode a card's trigger count no longer counts one trigger twice when its channels' records arrive far apart
- The Check warns when a board's record limit (pulse_lim) ends every record before the end of the waveform window (A8, B9)

## v1.0.105 (2026-12-31)

- A card that fails read-back shows error (A5): a card that fails testDAQ's read-back check shows "error" with the reason, not "configured"

## v1.0.104 (2026-12-31)

- A data-file line with stuck text is followed (A4): a data file whose name line has board-library text stuck to its end is still followed

## v1.0.103 (2026-12-31)

- testDAQ's fatal errors are kept (A3): when testDAQ cannot open its data file or reports a wrong event size, the run's errors say so, not only "exit code 1"

## v1.0.102 (2026-12-31)

- Damaged data no longer hides good waveforms (A2): a damaged data file no longer makes the live view lose the good waveforms read just before the damage

## v1.0.101 (2026-12-31)

- Full-resolution waveforms no longer stall (D9): opening a file waveform at full resolution no longer pauses the page server; its answer is prepared in a worker thread

## v1.0.100 (2026-12-31)

- Two board-list changes at once are not merged (B7): when two people change the board list at the same time, the second Save is refused with a clear message and shows the other person's boards, instead of a wrong merge

## v1.0.99 (2026-12-31)

- A sequence fixes its raw folder at its start (B8): a sequence turns a relative raw-data folder into a full path when it starts, so its later steps cannot write elsewhere

## v1.0.98 (2026-12-31)

- Doubled names refused, unknown names noted (B16): a configuration file that sets a name twice is refused when opened (testDAQ refuses it too); names the page does not know are listed in a note when the file is opened (Save still leaves them out, as before)

## v1.0.97 (2026-12-31)

- Typed Save-as names go in the folder shown (E16): a file name typed in Save as is put in the folder shown; the server refuses a path that does not start at / instead of writing into its own working folder

## v1.0.96 (2026-12-31)

- Save keeps read-only files (B11): Save refuses a read-only file (its mode stays as it is), and the Save-as check now tests the folder, which is what a save needs

## v1.0.95 (2026-12-31)

- Save refuses a file that would not read back (B10): Save refuses a configuration whose file would not read back the same (for example channelenable -1) and leaves the file untouched; other configurations with errors still save, and Start refuses them as before

## v1.0.94 (2026-12-31)

- Odd inputs refused clearly (B19, D10, D11): a board's IP part takes only the plain digits 0-9 (no Arabic-Indic or full-width digits)
- A request with Infinity, NaN or an unknown character set gets a clear error (400) instead of a server error (D10, D11)

## v1.0.93 (2026-12-31)

- Settings page and raw-folder hint (B17, B18): after Save, the Settings page shows the settings as the server keeps them, including what others saved meanwhile
- The hint under "raw data folder" says how runs are numbered: each run gets a folder runNNNNN, one more than the highest run number there; without run folders, one more than the newest run*.dat (B18)

## v1.0.92 (2026-12-31)

- A note being typed is kept (B12): a note typed on the Configuration page is no longer replaced by the old note when someone else changes the configuration while it is being saved

## v1.0.91 (2026-12-31)

- Live page keeps its state (E3, E7-E10, E18): when the connection to the server comes back (e.g. after the ssh tunnel stalls), the page stays as it was: Pause, a zoom, the Measure range and a file's trigger are kept
- After Pause, a switch to Combined and back, or Live/File, the "Newest trigger shown" line no longer shows a false "312 s ago, so the plots lag behind the run"; it waits for the next view (E7)
- When a run ends, a channel's "7 s ago" mark goes away instead of staying frozen (E8)
- If Pause cannot keep the records, a message says why and the plots go on live, instead of an empty pause (E9)
- With one channel enlarged, choosing a board that does not show it no longer leaves the plot area empty, and closing it with × or leaving it out in Channels… brings back the normal icons and hides "Show all channels" (E10, E18)

## v1.0.90 (2026-12-31)

- Live page controls fixed (E4, E5, E6, E15, E17): a zoomed live histogram stays zoomed (before, its zoom was reset nearly every second when pulses changed the bin width)
- With Channels… open, and in the Combined view's channel chips, the buttons are no longer made again every second, so a click or the keyboard position is no longer lost (E5)
- A page in a background tab no longer asks for the live plots every second; it asks at once when shown again (E6)
- The divider between the plots and the Measure table (and the Configuration page's Check) can be dragged by touch and no longer sticks to the pointer afterwards (E15)
- "Match within" in the Combined view stays within 1 s, the server's limit; a larger value no longer stops the plot without a word, also after a reload (E17)

## v1.0.89 (2026-12-31)

- Test suite fixes (F3, F5, F6, F7, F19, F20): the tests never contact the cards (they use a stand-in for ping), and they use their own 8-card configuration, so they give the same result on every computer
- A test checks the service settings build.sh writes, including that an update never stops a running testDAQ (F6)
- Every script of the page is checked to load without a syntax error, and the test notes no longer list browser checks that the repository does not contain (F7)
- The test of the record limit over a server restart checks its value, not only that the line is there (F19)
- Tests with a time limit pass on a busy computer: each limit now lies halfway between the right time and the wrong one (F20)

## v1.0.88 (2026-12-31)

- Chinese page texts completed (E13, E19, E20): the waveform tooltip's baseline, min and max and one activity-log text are now in Chinese, 9 entries the page no longer used are removed, and the test now checks every activity text and fails on an unused entry

## v1.0.87 (2026-12-31)

- Documents name this repository (F18): no links to folders outside it (ad9694daqtrigchain and the analysis scripts are named as separate repositories), the folder is called Web9694DAQ, and the version examples use versions a clone has
- Group-writable run folders need a set-group-ID folder (F21): INSTALL says so and gives the one-time chgrp + chmod g+s for the raw data folder (the lab's DAQ_yy_data/raw is already set up this way)

## v1.0.86 (2026-12-31)

- pip install includes the page (F16): pyproject.toml lists the page files (web/static) and the two READMEs, so pip install . or a wheel ships the web page too (build.sh was not affected: it copies src/ as it is)

## v1.0.85 (2026-12-31)

- setup.sh and build.sh use the same Python (F15): both use /usr/bin/python3 unless PYTHON=... says otherwise, so the tests run on the Python of the service; setup.sh refuses a PYTHON that does not exist and says when the existing SJTU_XIAOLAB environment was made from another Python, with the command to make it again

## v1.0.84 (2026-12-31)

- Version steps commit only tracked files (F9): ./version.sh now commits the files git already tracks plus the CHANGELOG and the version number; a new file in the folder (a local configuration, data, a key) is listed and left out, so it cannot reach GitHub with the next version; .gitignore also keeps out .dat, .root, logs, top-level .conf files, .env and keys

## v1.0.83 (2026-12-31)

- Documents brought up to date (F10-F13): after a run the .root files are made only when Convert to ROOT is on (off since v1.0.34; Tools can still make them), and INSTALL gives the measured data size, about 190 GB of .dat per hour (runs 571-574 on 2026-12-30), with a hint to look at a recent run's dat/ folder
- web/README lists the Record limit among each board's controls, tests/README gives the number of tests and how to read it, and the comment of the conf_dir setting says what Open… does since v1.0.38

## v1.0.82 (2026-12-31)

- build.sh's last step cannot be cut off (review): a Ctrl-C, a kill or a dropped ssh session while build.sh deletes the earlier build at its very end no longer leaves a half-deleted FOLDER.previous that the next build.sh would refuse
- The Combined view is unchanged (D7Q8): it shows several boards from the same moment, so a slow channel with no record in that moment is empty there; this is how the view works, not a fault (the Channels view shows the channel's own newest second)

## v1.0.81 (2026-12-31)

- Stop and note edits on a full state disk (2.5): when current_run.json cannot be written, Stop and a note edit no longer answer with an error; the stop or the edit is done, and the run's problems say what a restarted server would lose; the same for the two records the overdue watch writes (when the boards began to run, and why the server stopped the run)

## v1.0.80 (2026-12-31)

- Restart deletes only its own folders (2.4 guard): for a run shown live only, a restarted server empties and deletes the folder named in current_run.json only when it is one of its own (in the state folder's display_only); a record naming any other folder, such as a data folder, makes it delete nothing there

## v1.0.79 (2026-12-31)

- Slow channels show their own newest second (D7Q8): in Average N, FFT and Histogram, a channel with no record in the board's newest second shows its own newest second instead, marked "newest 1.8 s ago" (before, about 18 % of the frames of boards 6 and 7 had an empty channel; your answer on card D7Q8); the server holds each channel's newest 512 records, which keeps 34-171 s of a TOF channel

## v1.0.78 (2026-12-31)

- Run start: the reason and the time (D7Q8): while a run is starting and testDAQ has no data file yet, the empty plots say "Run started 9 s ago, testDAQ sets up the boards (about 20 s)", counting up every second; after 60 s they add that this takes longer than usual and that the run's log on the Run page may say why (your answer on card D7Q8)

## v1.0.77 (2026-12-31)

- An install cut off between its moves (review): after an install cut off between its two moves, the next build.sh first puts the earlier build back in its folder instead of deleting it

## v1.0.76 (2026-12-31)

- build.sh's put-back cannot be cut off (review): a second Ctrl-C, a kill or a dropped ssh session while build.sh puts the earlier build back no longer stops that half way (before, it could leave no build in place and no server running)

## v1.0.75 (2026-12-31)

- A new server waits at most 4 s for the lock (review): a new page server waits at most 4 s for its state folder (was 10 s), so that build.sh, which looks for 6 s whether the new server stays up, sees a refused server and puts the old build back

## v1.0.74 (2026-12-31)

- A trial server keeps its own settings: INSTALL's commands for a trial server "as yourself" also set XDG_CONFIG_HOME, so that a setting changed in the trial (the simulator, say) never reaches the service

## v1.0.73 (2026-12-31)

- A sequence waits for room on the disk (1.6): a run of a sequence without room in its raw data folder now waits, with the sequence still running, and starts once there is room; the sequence line says how much is free and needed and that it looks again every 60 s; the first run, started by a person, is still refused with that sentence

## v1.0.72 (2026-12-31)

- One page server per state folder (review): a second page server on the same account (another port, or a trial "as yourself") no longer starts while one runs: it waits 10 s, then says which state folder is in use and ends (before, with the resume, a second server could resume the same sequence and start every run twice)

## v1.0.71 (2026-12-31)

- Live plot: newest triggers from the file's end (JC-1230-2): the waveforms on the live plot are about 0.04 s old instead of 0.5 s, and also stay new when the server's reader falls behind; the printed age is right (it was about 0.2 s too small, often 0.0). Read by the senior, with one fix of the new clock (a reader far behind, e.g. after a server restart in the middle of a run, no longer resets it)
- The live plot shows the newest triggers also when the server's reader is behind (JC-1230-2): for the waveforms (Average 1, and Pause), the server reads the newest 16 MiB of the data file testDAQ is writing (from the memory, where testDAQ has just written them; at most every 0.5 s and only when a page asks; about 22 ms of one CPU core a read at 57 MB/s, 30-40 ms in the noisy states) and shows each channel's newest record, or the reader's if that is newer (its trigger number then comes once the reader has it). Until now a noisy run, written faster than the reader reads (84-124 MB/s of 110-150 MB/s), showed records from up to minutes before, and a channel not read yet showed *waiting for data*. The counters, the combined view, the newest second (mean, FFT, histogram) and the files are read as before.
- *Newest trigger shown: xx s ago* is counted from the soonest any trigger was found in the data file (the smallest read time minus trigger time of the run), not from when the server saw testDAQ open the file: that came after the file's first triggers, so the age was too small, often 0.0. It never falls below 0 and does not jump at a new file; the few ms from the board to the file are not in it (no clock tells them).

## v1.0.70 (2026-12-31)

- A run the server cannot follow is shown (2.4): when a restarted server cannot follow the run going (its testdaq.conf cannot be read), the Run page and the activity log say so, and the folder that testDAQ writes into is kept until it ends (before: silent, and the folder was deleted)

## v1.0.69 (2026-12-31)

- Start with a full state disk (2.5): when current_run.json cannot be written right after Start (a full state disk), the run goes on and shows this as a problem of the run, instead of Start answering with an error for a run that was going

## v1.0.68 (2026-12-31)

- Conversions keep room for the data (1.13): a ROOT conversion or event build is refused, when asked for and again when it begins, unless its disk has room for its file plus 200 GB kept free for the data being taken

## v1.0.67 (2026-12-31)

- A note edit names its run (1.10): a run-note edit names its run and the note it started from; one saved after the next run began, or after someone else changed the note, is refused, and the page says why and keeps the typed text (before, it could land on the next run)

## v1.0.66 (2026-12-31)

- A run that lost waveforms ends failed (1.6): a run whose data files hold fewer waveforms than testDAQ counted (a full disk) now ends failed with the reason, and the sequence stops (before, such a run was called finished)

## v1.0.65 (2026-12-31)

- Renamed testDAQ copies count as running (1.5): a renamed testDAQ copy (testDAQ_reclimit, testDAQ.before_*) now counts as a running testDAQ, so the page and a sequence no longer start a second testDAQ on the same cards

## v1.0.64 (2026-12-31)

- Room on the disk before each run (1.6): each run of a sequence starts only when its raw data folder has 10 GB plus 1.2 × the previous run's data free; otherwise the sequence stops and says how much is free and how much is needed

## v1.0.63 (2026-12-31)

- Note warning during a sequence (1.14): while a run sequence goes, the Configuration page says under Open… that opening another configuration or editing the note changes the note of the sequence's later runs (the behaviour stays as you chose in D7Q6)

## v1.0.62 (2026-12-31)

- A hanging testDAQ is stopped (1.12): a testDAQ still running 2 minutes after its run time gets Stop from the server, and Kill 5 minutes later; the run is marked failed with the reason, and the activity log has a "run overdue" line (in 56 full runs, testDAQ's last write came at most 5.2 s after the run time)

## v1.0.61 (2026-12-31)

- Short disk errors no longer end a sequence (1.11): a run of a sequence that cannot start for a file-system error (for example a network folder briefly away) is tried again 4 times, 30 s apart, before the sequence stops

## v1.0.60 (2026-12-31)

- Start uses the settings its question showed (1.15): Start and the start of a sequence run only the settings their question showed; when someone changed them meanwhile, the page says so and nothing starts

## v1.0.59 (2026-12-31)

- Asks before runs that keep no data (K1): before a run or a run sequence starts with "Write the .dat file" off, the page asks whether runs that keep no data are meant (on 12-28 a sequence started so, and for minutes nobody saw that it recorded nothing); the server refuses such a start without that answer

## v1.0.58 (2026-12-31)

- Sequence goes on after a server restart (1.1): after a restart of the page's server, a run sequence goes on by itself, as you chose in D7Q6; after a restart of the computer it ends as interrupted (the setup may be off then), and the Run page shows that in warning colour (before, every restart ended a sequence silently)

## v1.0.57 (2026-12-31)

- build.sh looks for a sequence again (review): build.sh looks for a run sequence a second time, right before it stops the service, so a sequence started while the build was made also stops the install

## v1.0.56 (2026-12-31)

- Builds swap while the service is stopped (1.2): the two builds swap places only while the service is stopped, so no server ever runs from a half-swapped folder

## v1.0.55 (2026-12-31)

- Install documents corrected (1.1, 1.8): build.sh's help, README and INSTALL no longer say that building during any run is safe (a single run goes on; a run sequence makes build.sh refuse, unless --force); INSTALL's recipe for an older version ends with git checkout - (back to where you were), also when the build fails or is refused

## v1.0.54 (2026-12-31)

- Update built beside the running one (1.2): an update is built beside the running build and takes its place just before the restart; if the new server does not start, the earlier build is back and runs again (before, build.sh took the running build away while it built)

## v1.0.53 (2026-12-31)

- build.sh refuses during a run sequence (1.1): build.sh refuses to install while a run sequence is going, and says what to do; --force builds anyway (before, an install ended a running sequence without a word)
- For its tests, build.sh can run in a test folder (XIAOLAB_BUILD_TEST), never on the real system

## v1.0.52 (2026-12-31)

- Run page build errors stop their timers (2.10): a Run page whose build fails stops the live panel's timer and the plot it had started, so reconnects no longer pile up hidden plot panels

## v1.0.51 (2026-12-31)

- File dialog when last time's folder is gone (2.9): the file dialog shows the data folders when the folder of last time is gone, instead of only an error

## v1.0.50 (2026-12-31)

- The Chinese page cannot hang at start (2.8): with Chinese chosen, a page whose Chinese texts do not come starts in English after 10 s, with a short note, instead of staying on the start screen

## v1.0.49 (2026-12-31)

- Reload after "Skip to the page" (2.7): after the "Skip to the page" link, a reload, a language change or a sign-in shows the page of before (before: an empty page)

## v1.0.48 (2026-12-31)

- A sign-in name cannot be locked out (2.3): the right password signs in at the first try after a name's wait; wrong tries are no longer held, so nobody can keep a name locked

## v1.0.47 (2026-12-31)

- Analysis job list limited (2.2): analysis jobs wait at most 16 per user and 64 in all, as ROOT conversions do, so the job list stays short

## v1.0.46 (2026-12-31)

- More than 16 boards refused at Open (2.6): Open… refuses a configuration with more than 16 boards, which before blocked every edit
- Line widths and comments of the configuration code, no change in behaviour

## v1.0.45 (2026-12-31)

- Save never overwrites a run's record (1.9): Save refuses any .conf inside a run's folder, so a run's record is never overwritten, also after its .dat files are purged

## v1.0.44 (2026-12-31)

- Unreadable configuration files (2.1, 1.7): a configuration file that cannot be read is refused with a plain message; "testdaq.conf loaded at start" is checked before it is saved and now also works with ~/ or a relative path; a failed load at start shows a note instead of stopping the server at every restart

## v1.0.43 (2026-12-31)

- A run's own .conf opened as configuration (1.4): opening a run's own NAME.conf or testdaq.conf takes the raw data folder above that run, with a note, and the Check refuses a raw data folder inside a run folder (before, the new runs were made inside the old run's folder)

## v1.0.42 (2026-12-31)

- Empty number fields are not sent as 0 (1.3): an emptied or half-typed number field on the Configuration page is no longer sent as 0 (before, an emptied threshold became threshold 0 without a word), and the Check warns about thresholds below 10
- Test only: saved and restarted run sequences keep pulse_lim in every run (44d2d6c)

## v1.0.41 (2026-12-28)

- Optional per-board record limit pulse_lim (card D5Q7)
- The record limit `pulse_lim` (pairs of samples) is an optional setting of each board: a testDAQ that knows it writes it into that board in place of the board library's 32500 (2000 gave records of 3990 samples); a testDAQ without it ignores the line. The Configuration page has a field *Record limit (pulse_lim)* in each board's card; empty (the default) means no `pulse_lim` in the file. Opening, the page's edits, Save, and every run's `testdaq.conf` and `NAME.conf` keep it in that board's group (`pulse_lim=2000;`): until now the page dropped every setting it did not know. Only whole numbers from 1200 to 32500 are taken: a value out of range, with a decimal point (2000.0), in quotes or `true` is refused when a file is opened and when the page sends it (`PUT /api/config`, 400); the page marks such a value in its field and does not send it. A configuration without `pulse_lim` is written byte for byte as before (tests: a lab run's file against the v1.0.40 writer; the API round trip; a run and a sequence run)

## v1.0.40 (2026-12-26)

- Two notes instead of one (the user's choice for D1Q11 / T8, 2026-12-24: options b and c). The note on the Configuration page is the note of the **next** runs: editing it no longer changes the run going (until now its `NAME.conf` files and `run.json` took every edit, while the page said "for the next run"). The run going keeps the note it started with until someone edits it on the Run page: **edit** beside the note in the run bar opens that run's note (a run of a sequence keeps its sequence line after it; `PUT /api/run/note`, operators). Each edit is kept: `run.json` has `note_at_start` and `note_edits` (when, who, the new note), each `NAME.conf` has the note as it is now plus a line with the note at the start and one per edit, the run folder's `testdaq.conf` keeps the note at the start, and the activity log says "edited the note of the run going". The run bar shows *(edited N×)* with the note at the start as its tip. A server restart during the run keeps the edits. At most 100 edits per run.
- Two notes instead of one (D1Q11): the Configuration page's note is for the next runs; the run going is edited on the Run page, and run.json and NAME.conf keep the note at the start and every edit

## v1.0.39 (2026-12-24)

- The live plot shows the newest second (the user, 2026-12-24): every second the server makes each plot from the records of the run's newest second. *Average N* is the mean of the newest N records within it, *FFT* their mean power spectrum, *Histogram* the sample values of its records (at most 512 a channel), each new every second. Before, the page took one record of each channel a second, so a mean of 64 spanned a minute and a histogram grew from Restart on, and every sample of 8 channels went to the browser every second (`GET /api/live/waveforms?agg=mean|fft|hist&n=`; the page's numbers, as dsp.js made them, are kept: tests compare the two). A file is shown as before. Long records cost the server no more than short ones: a channel's mean or spectrum takes at most 262,144 samples of the newest second (8 records of 32,042 samples), its histogram at most 1,048,576, and a spectrum sends at most 4,096 frequencies (the highest of each group of neighbours, so a line still shows; a 32k-sample spectrum was 2 MB of JSON a second).
- A line under the plot subtitle says how old the newest trigger shown is (live, while a run is going), from the board's trigger time put on the clock by when testDAQ opened the data file, plus half the request's round trip; from 5 s on it says the plots lag behind the run, in warning colour. A channel whose newest record is older than 5 s says so on its plot. The plain view's answer has the same numbers (`age_s`, `data_age_s`, `server_time`).
- Pause keeps what is shown (the newest records, or the mean, FFT or histogram of the newest second); another plot type or average at Pause takes the newest again, as another board did. **Restart** is for a file only now (live, nothing is kept to start again). A measured range on a live mean is no longer cut to whole ADC counts.

## v1.0.38 (2026-12-24)

- **Open…** on the Configuration page starts at / when the *folder of the configuration files* (Settings) is not set or not there; it started in the folder of the configuration loaded (the user, 2026-12-24). **Save as…** starts next to the file loaded only when **Save** may write it; when Save would refuse it (a run's record `testdaq.conf` in the save folder, a `NAME.conf` next to its `NAME.dat` or `NAME.root`, a file or folder the server may not write), it starts in the folder of the configuration files, or at /. The page asks the server, with Save's own checks (`GET /api/config/target`)

## v1.0.37 (2026-12-23)

- **Open…** on the Configuration page starts in the folder of the configuration files (the user, 2026-12-23): a new setting, *folder of the configuration files* (`conf_dir`, Settings, operators change it), with the file loaded chosen when it is in there. Empty (the default) keeps the old start, the folder of the configuration loaded; so does a folder that is not there or that the server may not read. **Save as…** still starts at the file loaded

## v1.0.36 (2026-12-23)

- *Write the .dat file* moved from the Configuration page (*raw file*) to the run bar of the Run page, beside *Convert to ROOT after the run* and *Build events* (the user, 2026-12-23); the three switches stay together on the right of the run bar and go to its next line together when it is narrow. It is still `writeRawFile` of the configuration of the next run: the switch sends the configuration with only that setting changed (once more onto someone else's newer edit), **Save** on the Configuration page writes it into the file, and a run or sequence going keeps its own (a change during one says so). The raw data folder stays on the Configuration page, whose hint points to the switch

## v1.0.35 (2026-12-22)

- A run whose data the live view could not finish reading in time now ends at once, with its live counts marked incomplete (the 70 ADC runs 268-276 of 2026-12-21: 30 min of data each took 50-85 min, because the server read on to the last byte before the next run could start). New setting *reading after a run* (`finish_read_s`, Settings, 10 s by default, 0 to 600) says how long the live view may still read after a run. Such a run's `run.json` has `"waveforms_in_files": null`, `"live_stats_complete": false`, `waveforms_read`, `bytes_read` and `bytes_in_files`; its `NAME.conf` and the Run page say what part of the data was read, and the counters (Progress, Overview) say *counters incomplete*. The data files are complete all the same. A run read to its end shows exactly what it showed before; its `run.json` adds `"live_stats_complete": true`

## v1.0.34 (2026-12-17)

- Conversion to ROOT after a run is off by default (the user, 2026-12-17): a multi-thread run writes ~37 GB of .dat and the full .root added ~31 GB; the DAQ_YY analysis (`scripts/single_run_analysis.sh`, `combine_run_analysis.sh`) now makes from the .dat the reduced .root files it keeps. *Convert to ROOT after the run* (Run page, Settings) still switches it on. A server whose saved settings (`~/.config/xiaolab_daq_gui/web.json`) hold `convert_to_root: true` keeps converting until it is switched off there

## v1.0.33 (2026-12-16)

- testDAQ's multi-thread reading (2026-12-16): the setting *reading* on the Configuration page (`multiThread` in testdaq.conf, 1 = a reading thread per card and a writer thread, 0 = the cards in turn; default 1) is written into every configuration and checked (0 or 1, else testDAQ stops); a file without it reads as 1 and gives no note. The simulator prints the reading mode as testDAQ does; testDAQ's `warning: writing is slower than reading` shows as an error line in the log

## v1.0.32 (2026-12-14)

- The live plots (Channels and Combined) take the newest waveforms once a second, whatever the refresh setting (was every refresh, 0.5 s by default, down to 0.2 s): the means, FFT and histograms add one record a second. While following a run the server now reads the samples only of each channel's newest record in each read, the only ones a plot can show; every record is still counted (Progress, Overview), and nothing changes in what is written to disk (testDAQ's files, ROOT conversion, event building, run records). The Settings label says what the refresh does now: *counters refresh (ms); plots once a second*

## v1.0.31 (2026-12-11)

- The service runs with `UMask=0002` (build.sh's unit): new run folders and files are writable by the group, as the raw data folder, so the analysis of another group member can write its results into the run folder (runNNNNN/L0, L1, ...). With systemd's default 022 they were read-only for the group (runs made by the service). Private files keep their own modes (0600, folders 0700). Takes effect after `sudo ./build.sh` (rewrites and restarts the service); run folders made before need `chmod g+w` once by their owner

## v1.0.30 (2026-12-10)

- No personal names or paths in the code before the repository goes public: messages say "the server" (the ssh hint prints the real host name when it runs), examples use $YOUR_USER / $YOUR_SERVER
- build.sh --workspace DIR: the folder with ad9694daqtrigchain and SJTU_TOFmeter for the default program paths, kept in the service as XIAOLAB_DAQ_WORKSPACE (default: the installed one, else the folder above this one when ad9694daqtrigchain is there); without it the defaults come from the folder above the program, no longer from a fixed personal path
- Tests find the real data in XIAOLAB_DAQ_WORKSPACE (else the folder above), run00001 flat or in run folders (XIAOLAB_DAQ_TEST_RUN to name it)

## v1.0.29 (2026-12-10)

- README, INSTALL and CHANGELOG without personal details before the repository goes public: placeholders $YOUR_SERVER (the server name), $YOUR_USER (the service account), $YOUR_INSTALL_DIR, $YOUR_DATA_DIR and $YOUR_GROUP
- Tests find run00001 in its run folder (run00001/dat/) and skip the real-run checks when it is missing

## v1.0.28 (2026-11-26)

- **A folder for every run** (new setting *a folder for every run*, on): a run's files go to `<raw data folder>/runNNNNN/`, its `.dat` and `.conf` files to `dat/`, the `.root` and `_events.root` files the converter makes to `root/` (the paddle analysis writes `runNNNNN/muon/`). The server gives the run its number: 1 + the highest one anywhere in the raw data folder (also in an older folder of flat files below it, such as `raw/`), so a number is never given twice (testDAQ's own choice, the newest .dat, gave a number again when a run's .dat had been deleted). testDAQ takes the number from the configuration (`runNumber = N;` in the run's own testdaq.conf, not a setting of the page; testDAQ build of 2026-11-26, which without it numbers runs as before). The Start question shows the run's folder. Start is refused when the raw data folder holds no run but the folder above it does: the numbers would start again at 0 (after moving the runs up, take the folder above as the raw data folder). Files, Tools and the run records find a `.root`'s `.conf` in `dat/`. Setting off: every run's files side by side in the raw data folder, as before. Older runs: `SJTU_TOFmeter/DAQ_YY/scripts/organize_runs.py` moves them into run folders (a dry run first; only after this version runs with the new raw data folder).

## v1.0.27 (2026-11-16)

- **Live view without the .dat file:** with *raw file* off (`writeRawFile = 0`) the Run page still shows the waveforms, the per-card counters and the Combined view live, and nothing is kept. Before, it showed nothing: testDAQ then throws the data away after counting them, and the live view reads them from that file. testDAQ is unchanged. The server gives it a private folder (`display_only/<run>` in its state folder) and deletes each 2 GiB file once read: at most two wait on the disk, the oldest is skipped if the live view falls further behind, and the folder goes when the run ends. The newest waveforms of each channel stay in memory for the Combined view of the ended run. Nothing is converted to ROOT or built into events, and no `NAME.conf` is written. `run.json` gets `"display_only": true` and no data files. The page says "shown live, not kept". A missing raw data folder is only a warning while writing is off. Start refuses such a run with less than 6.4 GB free in the state folder. The simulator can split its output like testDAQ (`--part-bytes N`).

## v1.0.26 (2026-11-13)

- The units next to the settings (×2 samples, ×16 ns, …) are translated on the Chinese page (found by the robot pass of the debug check, repeated on v1.0.25).

## v1.0.25 (2026-11-13)

- Debug check of 2026-11-13 (reports/xiaolab_debug_report.md): four system tests (a fuzzer over every route and role, whole-run scenarios with restarts and failures, a robot clicking every control in English and Chinese) and four independent code reviews; every confirmed finding fixed, each fix with a regression test (tests/test_fixes_web.py, tests/test_fixes_core.py) that fails on v1.0.24. The most important:
  - **Security.** Save wrote any file the service account may write (users.json, data files, run records), and a setting with a line end could write a line of its own, such as an ssh key: Save now writes only NAME.conf files outside hidden folders of the home folder, the server's folders and run records, and strings are escaped; the programs and scripts the service account runs are the admins' settings only (an operator could run any program as the service account and make themselves admin); a raw data folder with blanks or shell characters is refused (testDAQ hands it to the shell); temporary files next to the data get names no one can guess and are never written through a link someone put there (the raw folder can be written by the whole group); the sign-in throttle holds against parallel guesses, keeps no junk names, and never locks a name out; a new password (also from the command line) ends the old sign-ins; pages whose rights change are disconnected; Python is started with -P; the server listens on loopback only; outputs cannot be reached through a linked user folder.
  - **Runs.** A run.json that could not be written (a full disk) left the run "active" for ever: the run now always ends, the record is kept in the state folder; the live follower started a file again from byte 0 after a read error (every record twice) or grew without bound after a damaged record; counting the waveforms blocked the server (33 s for run 50: mean and σ were worked out for every waveform), now done in chunks and only for the newest waveform; a second Stop no longer sends a second SIGTERM; a Stop right at the start is passed on; a restart no longer crashes on odd run records, picks the newest run by its time, shows its testDAQ output again, and keeps the end time of a run that ended meanwhile; a sequence with a run that fails to start no longer stays "running".
  - **Data.** One index of arrays for .dat and ROOT files (32 bytes a waveform instead of 280-680: a 2 GB file of short records needed several GB on the page and up to 9.5 GB in the event builder); the open files are bounded together and read once even when several requests come at once (6 requests on run 50 took 106 s); damaged .dat files are read up to the damage (raw2root_new's file is kept, "damaged") instead of being unreadable; trigger mode 2 no longer counts quiet channels as missing; the trigger count comes from the first card that records; a configure failure is shown on its own card; non-ASCII folder names are no longer garbled; values testDAQ would not read are refused; a relative raw data folder counts from the configuration's folder; in software-trigger mode the event window covers the cards' spread (10 ms); one card's text export counts that card's events.
  - **Page.** The card table, Setup and the live board lists use the run's own cards (they used the configuration being edited, so states could land on the wrong card); the Overview takes its rows from the data; a silent connection is noticed (15 s) and a page that may no longer look in shows the sign-in; the FFT mean of records of different lengths has the right level; edits are sent when the tab closes, masks merge bit by bit, the note's unsent text is kept; Kill and the sequence line use the server's clock; slow answers no longer override later choices in the tools; dialogs keep the keyboard; Settings asks before dropping unsaved changes; and more (see the report).
  - **Requests.** 23 odd requests that gave a 500 now give a clear 400; a paused text download no longer blocks every other export.

## v1.0.24 (2026-11-12)

- Short README + folder READMEs (as in Vx27webDAQ): the README is now what a lab user needs (install, open the page, a run in five steps, the pages, where things are, what to do when something goes wrong); the details moved to `INSTALL.md` (the build, the service, accounts, versions, safety, the folders), `src/xiaolab_daq_gui/web/README.md` (every control of every page, how a run works, the JSON interface, adding a tool), `src/xiaolab_daq_gui/core/README.md` (what the trigger settings do, the files of a run and their formats, every card per trigger) and `tests/README.md` (what the tests cover, what is verified and what is not).

## v1.0.23 (2026-11-12)

- Safe configuration edits (as in Vx27webDAQ): an edit names the version of the configuration it started from (`base` in `PUT /api/config` and `/api/note`); one made on an older version (someone else's edit, a note, a settings change, a server restart) is refused with the configuration as it is now (409), and the page puts its own changes onto that one, field by field (each threshold on its own; boards by place, or by brdID when they were added, removed or moved here) and sends them once more. Before, every edit sent the page's whole configuration, so two people editing at once undid each other's changes. An edit the server did not take is kept and marked *not sent to the server: why*, and sent again (with the next edit, or after 5 s when the server did not answer); a page that closes or loads again sends what waits (keepalive). **Open…** and **Reload from file** ask before they drop edits not yet sent (before, an edit made just before Reload could be sent after it, over the file just read), and **Save** sends what waits first and saves only when that worked. A newer configuration that comes while a field is being typed in is shown when the field is left. Every request now gives up after 30 s without an answer (3 minutes for data files), with *the server did not answer in time*. The server takes only whole numbers for the settings (true was taken as 1, 3.7 as 3) and at most 16 boards (more were dropped without a word). Checked in headless Chromium: another operator's edit during this page's, an edit while the server was down, and Reload with an edit waiting.

## v1.0.22 (2026-11-12)

- Every card per trigger (as in Vx27webDAQ, after WaveDump2's "multi-board single file"): `NAME_events.root` next to a `.dat` file holds one entry per trigger with the waveform of every channel of every card that has one (`core/eventbuild.py`, also `python -m xiaolab_daq_gui.core.eventbuild NAME.dat`). In time order an event begins at the first waveform in no event yet and takes the following ones within the window after it (1000 ns at first), until a channel comes again; so every waveform is in exactly one event, which the builder checks (exit code 1 when not). The cards' time tags are compared only in start mode 3; in another start mode with several cards each card has its own events. Tree `events`: `ttt`, `time_ns`, `n_channels`, `n_cards`, and per channel `ch<ID>_found`, `_ttt`, `_dt_ns`, `_tbusy`, `_baseline`, `_nsamps`, `_chdata[_nsamps]` (raw2root_new's names); a `settings` string with the window, the counts and the configuration. **Build events** on the Run page (and in Settings, with the *event window*) builds it after every run, after the ROOT conversion, in the same queue (one thread, lowest priority; run.json gets `event_files`); off at first. **Tools → Data file**: **Build events** for any `.dat` file (`POST /api/root/build`), and **Text file**: events as text, from event *k*, *n* events, one card or all, a column per channel (`GET /api/files/events_text`, checked first, sent while it is made, one export at a time, at most 20 million samples). Run 50 (1.67 million waveforms) builds in 20 s.

## v1.0.21 (2026-11-12)

- Run sequences (as in Vx27webDAQ, after WaveDump2's settings scripts): **Sequence…** on the Run page takes runs one after the other: *repeat* N runs, or *scan* the threshold of every read-out channel (of one board or of every board), pulse_pre, pulse_post, trig_pre or trig_post over a list of values (typed, or *from … to … in steps of …*), each value for R runs, each run of T s. Each run is an ordinary run of a copy of the configuration with the step's change (the configuration being edited is not changed); its note gets a line naming the sequence and the step, and its run.json a `"sequence"` entry. *Show the runs* lists every run, the time they take and the disk space; the line under the run bar shows the run going and the step (in English or Chinese), with **Stop after this run**; **Stop** ends the run and the sequence; Start is off meanwhile and the server refuses other runs. A failed run stops the sequence (unless asked not to); a testDAQ started by someone else is waited for (2 minutes). Kept in the state folder: after a server restart the sequence is *interrupted* (its run is followed to its end, no further run starts). `POST /api/sequence/plan`, `/start`, `/stop`. Fixed on the way: on the Setup tab, a change of the configuration or the settings did not update the Run page's summary line and card rows (since v1.0.17).

## v1.0.20 (2026-11-12)

- Combined view (as in Vx27webDAQ): the Plot tab's **View** is *Channels* (one board's channels, each in its own plot) or *Combined*: up to 16 channels of any boards in one plot, from one moment (`GET /api/files/combined`, `/api/live/combined`). The first channel chosen is the reference: from a file its record k (the Record stepper), live its newest record that the most other channels share; of every other channel the record nearest in time, within the matching window (±1 µs at first; otherwise its chip is faint and says why). **Time 0** at each trigger, or every channel placed by its trigger time tag against the reference (the boards' clocks start together), so a pulse split into the boards lines up: run 50's square wave shows the cards' ±5 ns offsets at a glance. Y axis: mV or ADC counts from each channel's baseline, or raw ADC; y range Auto, from–to or ± N; drag to zoom; point at the plot for every trace's value and sample number. The colors are the 8 categorical hues in their fixed order; traces 9 to 16 take the same hues dashed. Live, the server keeps the newest 512 record headers of each channel (not their samples) and reads the samples from the data file when asked.

## v1.0.19 (2026-11-12)

- Scope tools (as in Vx27webDAQ, after WaveDump2's plot panel): the Plot tab's **Plot** is Waveforms, **FFT** (each waveform's power spectrum, its mean taken off and a Hann window, in dB of full scale up to 250 MHz; the mean of the newest N records with Average) or **Histogram** (how often each ADC value came, over the records so far); **Average** shows each record or the mean of the newest 4, 16 or 64 (waveforms and FFT; Restart starts them again); **Y axis** in ADC counts or mV from each channel's baseline (about 0.11 mV a count, as testdaq.conf says). Each plot keeps its own means and histogram per channel, board and run (or file) and takes every record once. For these the server sends every sample (`full=1`, at most 65536 a channel) and the page works them out (`dsp.js`). **Pause** now keeps the newest record of each channel shown, every sample, so that zoom, the wheel and Measure work on that copy (before, a zoom while paused fetched a newer record). The Measure table gives the samples at both edges of the range and their difference (like two cursors).

## v1.0.18 (2026-11-12)

- Channels…, Close plot and Close file (as in Vx27webDAQ): the Plot tab's **Channels…** shows or hides each channel of the board (*All*, *Read out*, *None*; channels not read out are drawn faint), each board keeping its own choice in this browser; **×** on a plot closes it, and the server is asked only for the channels shown (`channels=` on `/api/files/waveforms` and `/api/live/waveforms`), nothing at all when no plot is open (the page says how to open them again). **Close file** beside Open file… lets go of the file: the plots show *No file is open* until Live or another file is chosen (also after a reload), and the server closes it (`POST /api/files/close`). An answer for another board, file, trigger or channel choice than the one now shown is dropped. Fixed on the way: the server's cache of 4 open files closed a file, when a fifth was opened or the file changed, even while another request was reading it; a file is now closed only when its last request is done.

## v1.0.17 (2026-11-12)

- Plots first, with tabs (as in Vx27webDAQ): the waveforms take the left of the Run page; the right column has the tabs **Plot** (every control of the plots: source, board, trigger, ADC range, lines, mouse), **Progress** (the tiles, the card table, the bandwidth plot and the ROOT conversion, as before) and **Setup**, above testDAQ's output; the tab is kept for this browser (Progress at first). **Setup** draws the cards from the configuration being edited: in chain order, the trigger master first, the TRIG2 → TRIG1 cable between them with what it carries in this setup (the start in start mode 3, the trigger in trigger modes 1 and 2), a pulser into the master for an external trigger, and per card its channels read out, its window, what it triggers on (its channels with their thresholds and pulse direction, TRIG1, or testDAQ's software trigger) and starts with, and the state, triggers, rate, short and missing waveforms of the run going or the last one. The cursor is one dashed line on all 8 plots at once, labelled with its sample and time; each plot's readout gives its value there.

## v1.0.16 (2026-11-12)

- Reload after an update: a page open while the server is updated (`sudo ./build.sh` restarts it) loads again by itself. Before, it came back with its old code (the "still v1.0.0" of 2026-11-06) and what was new was missing. The page compares its own version (of its HTML) with the server's at every connection; when they differ it first sends the edits the Configuration page still holds and then loads again, once per version, so that a cache in between cannot make it load again and again: the top bar then shows both versions (*v1.0.15 → v1.0.16*) and says to press Ctrl+Shift+R. The language switch and signing in or out send the held edits first too. Checked in headless Chromium against a demo server restarted as other versions.

## v1.0.15 (2026-11-07)

- Timestamps tool (Tools page): every waveform of a .dat or ROOT file in time order, from the trigger time tag (ttt) it carries: card, channel, ttt (the cards' clock in 2 ns ticks; the clocks start together) and its time in seconds, the interval to the previous waveform of the same channel, the record length and the channel's busy counter tbusy (4 ns ticks). One page at a time (50 to 500 rows; the server keeps the sorted list of the file), for one card and/or channel number if chosen; Go to time jumps to the page of the first waveform from then on and marks it. The line above the table gives the first and last trigger time and how far apart they are: run 39 shows 20 triggers per card 100 ms apart over 1.9 s (the 2 s run of a 1 s daqruntime), and run 42 at 10 kHz shows the pulses the cards missed (0.6–0.8 ms instead of 0.1 ms). For everyone, like the Overview (`GET /api/files/timestamps`, viewer role, data folders only).

## v1.0.14 (2026-11-07)

- Triggers tile of the master card: the Run page's Triggers tile says "of the master card" but showed the highest count of any card; in self-trigger mode the cards count their own triggers, and at the end of run 38 cards 7 and 8 had 3 while the master had 2 (testDAQ reads the cards one after another, so the last pulse reached only the cards read after it). It now shows the master card's count, as it says; the card table still has every card's.

## v1.0.13 (2026-11-07)

- Runs stop on time: testDAQ looked at the run time only when it printed its bandwidth, every 2 s, so a run lasted daqruntime rounded up to an even number of seconds: 1 s took 2 s and 5 s took 6 s, as the trigger times of runs 29–43 show (run 39: 20 triggers per card, 100 ms apart over 1.9 s, for a 1 s run at 10 Hz; with the pulse on 8 channels that is 160 waveforms). testDAQ (ad9694daqtrigchain/src/testDAQ.cpp, rebuilt in its build folder; the old program is kept as build/testDAQ.before_runtime_fix) now checks the time on every pass and prints a last `t N s … nEvtTot` line after its last read, so the Run page gets the real run time and the final waveform count (a run shorter than 2 s printed no such line before). The simulator does the same, a test checks it, and the explanation of the run time on the Configuration page and the README say so (a testDAQ built before 2026-11-07 still rounds up).

## v1.0.12 (2026-11-07)

- Explanations of the settings: the Configuration page says what every global setting does, from the comments of testdaq.conf, testDAQ.cpp and the board library: each number with its value in samples and time (pulse_pre 1000 = 2,000 samples = 4 µs before the trigger, trig_post in µs or ms, the run time in minutes), what the chosen trigger mode and start mode do (start mode 3 waits at most 10 s for the first trigger), which settings the mode leaves unused, where the raw files go (a new one every 2 GiB; without them no live waveforms), and the full waveform in time. The Boards card opens with **How the thresholds work** (closes, kept for each browser): a threshold counts from the channel's own baseline in the pulse's direction, not from an ADC level. Checked with the data: run 36 triggered at its baseline 8174 + 100, not at 8192 + 100; the baselines are 8173–8663; runs 27–33 with 8500–9000 recorded nothing. The Check warns once about all thresholds of 8192 or more (they can never be reached) in trigger modes 0 and 2, and refuses negative ones with the reason (testDAQ would send −100 as 65436). The Set all thresholds question and the comments in the written testdaq.conf say the same; the README has a section on it.

## v1.0.11 (2026-11-07)

- Room for the thresholds: on the Configuration page the 8 threshold boxes of a board overlapped (the page's general width of number boxes, 110 px, won over the table's own rule, so they ran into each other and the last one was cut off). Now each fills its own column with 8 px between them, without spinner arrows (the arrow keys still step the value), and the board cards are at least 590 px wide: 2 side by side from a 1280 px window, 3 at 1920 px; 5-digit values fit.

## v1.0.10 (2026-11-07)

- File chooser everywhere: **Open…** and **Save as…** of the Configuration page, its raw data folder (**Choose…**), and every file and folder of the Settings page (**Choose…**; the extra data folders get **Add folder…**) open a chooser on the server instead of a box to type a path into. It is for operators (`GET /api/browse`, operator role) and can look into any folder the service account can read: shortcuts to its home, the configuration's folder, testDAQ's folder, the data folders and the whole computer; folders first, a filter (.conf files, programs, .sh files, or all files) and hidden files on request; the path can still be typed or pasted (Enter goes there). Save as names a new file, or replaces an existing one after a second Save (the line under the path says so). The data-file chooser of the waveforms and the Tools stays as it was: everyone, the data folders only.

## v1.0.9 (2026-11-07)

- Time on the waveforms: the x axis of every waveform plot has a second label line, the time from the trigger (time 0 at sample 2 × pulse_pre of the settings the data were taken with, negative before it; 2 ns per sample), with the ticks where that time is round (2, 4, 10, 20, 50 ns … steps; µs once the times reach 1 µs). Data without their settings count the time from the first sample, and the line under the toolbar says which. The value under the pointer gives sample, time and ADC (a narrow plot leaves out the words), and the Measure range and its peak position give their times too. The mouse wheel over a plot zooms the time axis of all 8 plots around the pointer (about 1.25 times a notch, down to 10 samples; zooming out to the whole record ends the zoom), in Zoom and in Measure mode; the samples in full detail follow once the wheel rests for 0.15 s.

## v1.0.8 (2026-11-06)

- Note and settings kept with the data: a Note panel on the Configuration page (operators write, everyone
  reads) says what the runs are about. It belongs to the configuration: Save writes it into the file as `#`
  comment lines, and opening or reloading a file brings it back. The Start question shows it for a last edit,
  and the Run page shows the note of the run going, or the one the next run gets. Every run keeps it in its
  run folder (testdaq.conf, run.json). Next to each data file NAME.dat goes NAME.conf: the run's exact
  configuration (readable by testDAQ -c; libconfig skips the comments, checked with libconfig++ also for
  Chinese text) with the note and the run's facts on top. It is written when testDAQ opens the file, again
  when the note changes during the run, and at the end. A data file opened on the page shows its note, and a
  file copied with its NAME.conf to another folder is still compared with those settings.

## v1.0.7 (2026-11-06)

- Click a card to see its waveforms: a click (or Enter) on a card's row in the Run page's Progress table shows
  that card's 8 waveforms, and the row of the card shown is marked. In a narrow window, where the parts are
  stacked, the page scrolls up to the waveforms.
- Tests: the Kill test waits until its stand-in for testDAQ has started, instead of 1 s (it failed once on a
  busy computer).

## v1.0.6 (2026-11-06)

- Set all thresholds: a button on the Configuration page's Boards card sets one threshold for all 8 channels of
  every board (the dialog starts from the value most channels have, and refuses values outside 0–65535). Each
  board's own button is now called "Apply to this board".

## v1.0.5 (2026-11-06)

- Tools in sections: the Tools page is a list of tools, each a section with a title bar that opens and closes
  it (kept for each browser; Open all, Close all): Overview of all channels (the Overview page, which leaves
  the menu: an old #overview link opens it here), Data file (convert, analyze baseline, plot waveforms),
  ROOT conversions, Jobs and Your outputs. A closed section's title bar shows what is going on (jobs running
  and waiting, a conversion's percent). Queuing a job opens Jobs with that job chosen; a conversion opens ROOT
  conversions. Each tool is a module of its own in `web/static/js/tools/`, listed in order in `index.js`; the
  README says how to add one. The menu is now Run, Configuration, Tools, Settings (and Users for admins).

## v1.0.4 (2026-11-06)

- Trigger lines and measuring: **Lines** draws dashed lines (each one may be on or off, kept for each user) at
  the trigger time, sample 2 × pulse_pre, and at each channel's threshold: its baseline (the mean of the
  first 20 samples) − the threshold for negative pulses and + for positive ones (pulsePolarity), in ADC
  counts, and grey "not used" in trigger modes 1 and 3. They come from the settings the data were taken with
  (the run's testdaq.conf); a file without a run record has none. In Auto range the threshold stays in
  sight. **Mouse: Zoom | Measure**: in Measure mode a drag marks the same range on all 8 plots (a light band),
  and a table under the plots, behind a divider, gives per channel min, max, mean, σ, the peak against the
  baseline and where it is, and the area against the baseline in ADC·ns (2 ns per sample). The server
  computes these from all the samples (`m0`, `m1` in /api/files/waveforms and /api/live/waveforms), and they
  follow every new waveform. The waveform controls are in two rows: what to show, then how.
- Simulator: `--pulse AMP` puts pulses of up to AMP ADC counts at the trigger into half of the waveforms.

## v1.0.3 (2026-11-06)

- Card counters in Progress: one row per card with its state, triggers (the distinct trigger time tags of its
  channels, in every trigger mode), trigger rate in Hz over the newest 10 s, short and missing waveforms
  and busy rises (tbusy going up); short counts in orange, missing in red when they are not 0. A dot before
  the card's address shows the link check (grey not checked, green replies, red no reply; details in its
  tooltip), M marks the trigger master, and *quiet N s* a running card whose last trigger is more than 5 s
  (or 3 of its trigger intervals) old. New tiles: Triggers and Trigger rate of the master card. The server
  sends these counters with the live stats (`boards`, and `totals.trigger_rate`).

## v1.0.2 (2026-11-06)

- Waveforms on the front page: the Run page shows the 8 waveforms of one board, live or from a file, with all
  the controls of the old Waveforms page, in its big left part. Beside them are the progress of the run and
  testDAQ's output. The Waveforms page and its menu entry are gone (an old #waveforms link opens the Run
  page). The run's buttons, phase and progress bar are one bar on top. The cards are a table in the Progress
  box (number, address, link, state, and an error message under its card). The dividers between the
  waveforms and the right column, and between Progress and testDAQ's output, can be dragged (kept for each
  browser); in a window narrower than 900 pixels the parts stack. Plots: 4 a row from 760 pixels (2 from
  380, else 1), and at least 190 pixels high.

## v1.0.1 (2026-11-06)

- Short check uses the run's record length: a file opened on Waveforms or Overview was compared with the
  server's configuration of the moment (after a restart, the default testdaq.conf with 32042 samples), so
  every record of a run with another length, e.g. 4194 samples with pulse_post=2000, was "short". Now the
  server finds the run that wrote the file: its run.json in the save folder lists the data files (NAME.root
  belongs to NAME.dat; runs of the desktop window count too) and its testdaq.conf holds the exact settings.
  A file that no run record lists is compared with the server's configuration if that gives the file's most
  common record length, and otherwise with that length. The line under the page title says which, and
  warns when most records of a file are shorter than its run's configuration says.

## v1.0.0 (2026-11-06)

- Web app: the first release (major version, set by hand). The Qt desktop window gives way to the web page
  of v0.0.6; the desktop window stays in git (v0.0.5 and earlier) and in /opt/XIAOLAB_DAQ_GUI until it is
  removed. Gone with it: PySide6, pyqtgraph and colorama, and the libxcb-cursor that setup.sh fetched.
- `build.sh` builds the web app into /opt/XIAOLAB_DAQ_WEB, adds the command `xiaolab-daq-web` (run_web.sh), and
  installs the systemd service `xiaolab-daq-web`: it runs the server as the account given with
  `--service-user` (kept for later builds), on localhost port 8765 (`--port`), restarts it when it crashes and
  at boot, and stops only the server, never a run that is going (KillMode=process). `--admin NAME` makes the
  first admin account; `--no-service` and `--unit-dir` leave systemd alone.
- The server never runs as root. Analysis jobs load ROOT's thisroot.sh (a server setting), which a service
  needs for PyROOT.
- `./version.sh commit`: commits and tags the version number as it is, after it was changed by hand.
- README for the web app: opening the page through ssh -L, the roles, the pages, where files go, installing
  and updating, safety.

## v0.0.6 (2026-11-06)

- Web version: one shared server on $YOUR_SERVER (`python -m xiaolab_daq_gui.web serve`, port 8765 on $YOUR_SERVER's
  localhost only), opened in a browser through ssh -L port forwarding. Pages: Run, Configuration,
  Waveforms, Overview, Tools, Settings and Users; light and dark themes, English and 中文; everything live
  through one WebSocket per page. The waveforms come thinned by the server (the lowest and highest sample
  of each bin, so spikes stay), and a zoom fetches the samples of its window in full detail.
- Accounts with passwords (scrypt hashes) and three roles. Viewers watch and use the data tools (open data
  files, convert to ROOT, the analysis scripts, the link check); operators also control the DAQ (start, stop,
  kill, the configuration, the server settings); admins also manage the accounts and whether people who are
  not signed in may look in, as viewers (guests). Sign-in cookies are HttpOnly and SameSite=Strict, changes
  must come from the page itself, the server answers only to local addresses, 5 wrong passwords pause a
  name for 30 s, and an activity log says who did what. Command line: `xiaolab-daq-web user
  add|password|role|remove|list`.
- testDAQ runs apart from the server (web/wrapper.py, in a session of its own): a run goes on when the server
  stops or restarts, and the next server follows it again; after a restart the page shows the last run.
- Analysis jobs run one at a time, with ROOT's thisroot.sh (a service has no ROOT environment of its own);
  each user's outputs go to `<save folder>/users/<name>/`, where the Tools page shows the plots.
- New packages: aiohttp 3.14.5 with aiohappyeyeballs, aiosignal, attrs, frozenlist, multidict, propcache,
  typing-extensions, yarl and idna (pypi.org); uPlot 1.6.32 (MIT, from the npm registry, hash checked) in
  `web/static/vendor/uplot`. The desktop window is still here in this version.

## v0.0.5 (2026-11-06)

- Tests clear their old runs: the runs of the save folder test are removed when the tests start again, so
  `.test_tmp` no longer grows with every test run (the default save folder only inside the test home of
  run_tests.sh).

## v0.0.4 (2026-11-06)

- ADC range on the Waveforms page: Auto (fits each waveform), Full scale (0–16383, the 14 bits of the
  AD9694), Custom (from–to, in ADC counts), or Baseline ± N (each channel's baseline, the mean of its first
  20 samples as in raw2root_new, ± N counts; it follows every new waveform). One choice for all plots, kept
  for each user.
- A plot zoomed with the mouse keeps its zoom when new waveforms come; "Reset zoom" (was "Fit all") brings
  every plot back to the chosen ADC range.

## v0.0.3 (2026-11-06)

- ROOT is the default format: after every run, each of its .dat files is converted to NAME.root next to it
  (raw2root_new, lowest priority, one thread), checked against the .dat file (the same waveforms per
  channel), and only then given its name, so a NAME.root is always complete. The .dat file stays. The Run
  page shows the progress and the result, with "Stop converting"; "Convert to ROOT after the run" turns it
  off (kept for each user). run.json lists the result of every file (root_files); raw2root.log and
  NAME.info.txt in the run folder keep what raw2root_new printed and wrote. It converts about 6 MB/s: a 2 GB
  file takes about 5.5 minutes.
- The Waveforms and Overview pages open ROOT files (the first choice of "Open file…") as well as .dat files.
- New packages, to read ROOT files without ROOT: uproot 5.7.7 with awkward, awkward-cpp, cramjam, xxhash,
  fsspec, packaging, importlib-metadata and zipp (pinned in requirements.lock, from pypi.org).
- `python -m xiaolab_daq_gui.core.rootfile RUN.dat RUN.root` checks a ROOT file against its .dat file.

## v0.0.2 (2026-11-06)

- Resizable pages: dividers to drag between the sections of the Run page (cards | progress and testDAQ
  output), the Configuration page (settings | check) and the Tools page (forms | output); the board cards,
  the waveform plots and the board editors use fewer columns when the window is narrow (8, 4, 2 or 1 per
  row); a section scrolls when it gets smaller than its contents. The window can now be made as small as
  about 430 x 550 pixels (it needed about 1500 x 980 before).
- Double-click a waveform plot to see that channel alone in the whole page; again, or "Show all
  channels", for all of them.
- The window size and the dividers are kept for each user (gui.ini); Settings > Reset layout restores the
  defaults. Long paths in labels wrap instead of holding the window wide.

## v0.0.1 (2026-11-06)

- Version control: a git repository with one commit and tag per version, `./version.sh` to show the version
  and to step it (patch, minor, major), and this changelog.
- The version is shown in the window title, the header, `xiaolab-daq-gui --version`, and every run's
  `run.json` (`gui_version`).
- `build.sh` writes the version and the git commit into BUILD_INFO (and says when the folder has changes
  that are not committed), copies CHANGELOG.md into the build, says when the command `xiaolab-daq-gui`
  moves from one build to another, and has `--no-link` to make a build without moving the command.

## v0.0.0 (2026-11-06)

- Starting point: the GUI as it was built into /opt/XIAOLAB_DAQ_GUI on 2026-11-06 (it was numbered 0.2.0 before).
