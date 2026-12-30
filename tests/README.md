# Tests

Back to the [README](../README.md).

```bash
./run_tests.sh                                 # this source folder (all tests: 164 in v1.0.71; the last line gives the number and the time)
./run_tests.sh -k NAME                         # only the tests whose name contains NAME
./run_tests.sh --build /opt/XIAOLAB_DAQ_WEB    # a build made by build.sh (its code and its environment)
```

They need no browser and no hardware: the server runs with the simulator (`src/xiaolab_daq_gui/testing/fake_testdaq.py`: simulated cards, `--short`, `--missing`, `--pulse AMP`, `--fail link:N`, `fw:N`, `trigger`), and the core tests also read run00001 and `testdaq.conf` (read-only). Everything they write stays in `.test_tmp/` (set `XIAOLAB_DAQ_TEST_TMP` for another place, e.g. when this folder is not yours).

- `test_core.py`: the configuration (reading, writing, the checks; the record limit `pulse_lim` with a lab run's file in `data/`, also against the file v1.0.40 saved from it), real runs read back, ROOT files, the `.dat` stream also while it grows, testDAQ's output, the simulator (also its run length), the system helpers, the version.
- `test_web.py`: the server without a browser: accounts and roles and the safety checks, whole runs with ROOT conversion, Stop and Kill, a server restart during a run, run sequences (the plan, a threshold scan, a failed run, Stop after this run, a restart), the tools, the command line, the note, configuration edits (versions and conflicts, whole numbers only), the record limit through the page's API and into a run and a sequence run, the cache of open data files, the plots' channels, the combined view, the full samples, every card per trigger (the grouping, the ROOT file read back, after a run, on request, as text), the timestamps, the file chooser, the page's files, and that every text of the page has its Chinese translation.
- `test_fixes_core.py`, `test_fixes_web.py`: one test for each defect of the debug check of 2026-11-13, each failing on the code before its fix.
- `test_d7q6_*.py` (`build`, `config`, `page`, `runs`, `seq`): one test or more for each item fixed after the full check of v1.0.41 (2026-12-30, card D7Q6), each failing on v1.0.41. `test_d7q6_build.py` runs build.sh as a normal user in a test folder, with a stand-in for systemd; `test_d7q6_page.py` runs the page's scripts in Node.js and is skipped without `node`.
- `test_livetail.py`: the live plot of the newest triggers, read from the end of the data file testDAQ writes, and their age.
- `test_d7q8.py`: the two answers of card D7Q8 for the live plot (the run's start, slow channels), in the page's own scripts in Node.js; skipped without `node`.

## What is verified and what is not

Verified with the simulator and the lab's recorded runs: the `.dat` reader and the ROOT conversion against raw2root_new (the same waveforms per channel), the live view following a growing file, Stop and Kill, a server restart during a run (and during a sequence), and the events built from run 50 (1.67 million waveforms, every one in an event).

**The page:** in these tests, every script of the page parses (`test_web.py`, `test_every_script_parses`), and `test_d7q6_page.py` and `test_d7q8.py` run parts of the page's own scripts in Node.js with a small stand-in for the browser (all three need `node`, else they are skipped). The page in a real browser, headless Chromium in English and Chinese (the controls of each version: the tabs, the setup drawing, the channel picker, the scope tools, the combined view, sequences, events, two people editing the configuration at once, an edit while the server was down), was checked by hand during the work on each version: those checks are not in this repository, and `./run_tests.sh` does not run them.

**Not verified here: the cards themselves.** The server only starts and follows the lab's `testDAQ`; its clean Stop and the run-length fix of 2026-11-07 were checked against a stand-in of the board library, not on the cards.
