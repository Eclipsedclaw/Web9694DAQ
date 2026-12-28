# Tests

Back to the [README](../README.md).

```bash
./run_tests.sh                                 # this source folder (47 tests, about two minutes)
./run_tests.sh -k NAME                         # only the tests whose name contains NAME
./run_tests.sh --build /opt/XIAOLAB_DAQ_WEB    # a build made by build.sh (its code and its environment)
```

They need no browser and no hardware: the server runs with the simulator (`src/xiaolab_daq_gui/testing/fake_testdaq.py`: simulated cards, `--short`, `--missing`, `--pulse AMP`, `--fail link:N`, `fw:N`, `trigger`), and the core tests also read run00001 and `testdaq.conf` (read-only). Everything they write stays in `.test_tmp/` (set `XIAOLAB_DAQ_TEST_TMP` for another place, e.g. when this folder is not yours).

- `test_core.py`: the configuration (reading, writing, the checks; the record limit `pulse_lim` with a lab run's file in `data/`, also against the file v1.0.40 saved from it), real runs read back, ROOT files, the `.dat` stream also while it grows, testDAQ's output, the simulator (also its run length), the system helpers, the version.
- `test_web.py`: the server without a browser: accounts and roles and the safety checks, whole runs with ROOT conversion, Stop and Kill, a server restart during a run, run sequences (the plan, a threshold scan, a failed run, Stop after this run, a restart), the tools, the command line, the note, configuration edits (versions and conflicts, whole numbers only), the record limit through the page's API and into a run and a sequence run, the cache of open data files, the plots' channels, the combined view, the full samples, every card per trigger (the grouping, the ROOT file read back, after a run, on request, as text), the timestamps, the file chooser, the page's files, and that every text of the page has its Chinese translation.

## What is verified and what is not

Verified with the simulator and the lab's recorded runs: the `.dat` reader and the ROOT conversion against raw2root_new (the same waveforms per channel), the live view following a growing file, Stop and Kill, a server restart during a run (and during a sequence), the events built from run 50 (1.67 million waveforms, every one in an event), and the page in headless Chromium in English and Chinese (the controls of each version: the tabs, the setup drawing, the channel picker, the scope tools, the combined view, sequences, events, two people editing the configuration at once, an edit while the server was down).

**Not verified here: the cards themselves.** The server only starts and follows the lab's `testDAQ`; its clean Stop and the run-length fix of 2026-11-07 were checked against a stand-in of the board library, not on the cards.
