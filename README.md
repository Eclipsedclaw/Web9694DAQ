# XIAOLAB DAQ

A web page for the 8-card AD9694 readout on $YOUR_SERVER. It edits `testdaq.conf`, checks the card links, runs `testDAQ` (from `ad9694daqtrigchain`, the readout program: a separate repository, in the folder next to this one), shows the run live, converts the data to ROOT when asked (off by default since v1.0.34: the DAQ_YY analysis makes the reduced ROOT files it keeps from the `.dat` itself; also with every card per trigger in one file), and runs the DAQ_YY analysis scripts on it (`SJTU_TOFmeter/DAQ_YY/scripts`, also a separate repository next to this one). One server runs on $YOUR_SERVER for the whole lab; everyone opens it in their own browser.

**State:** tested with the simulator and the lab's recorded runs (see [tests](tests/README.md)); the real runs are taken by the lab's `testDAQ`, which the server only starts and follows.

## Install and update (on $YOUR_SERVER)

```bash
cd $YOUR_INSTALL_DIR/Web9694DAQ                    # the folder of this repository
./setup.sh                                          # once, as yourself: the packages and the Python environment
sudo ./build.sh --service-user $YOUR_USER --admin $YOUR_USER   # the first build: /opt/XIAOLAB_DAQ_WEB + the service
sudo ./build.sh                                     # every update (a single run going goes on; refused during a run sequence, unless --force)
```

Accounts: `sudo -u $YOUR_USER xiaolab-daq-web user add NAME --role operator`. Everything else (the service, the versions, removing it, trying it without the service): [INSTALL.md](INSTALL.md).

## Open the page

```bash
ssh -L 8765:localhost:8765 $YOUR_SERVER          # on your computer; keep it open
```

Then open **http://localhost:8765** (VS Code Remote-SSH: add port 8765 on the **Ports** tab). Without signing in you watch; **Sign in** (top right) gives you your account's role:

| Role | May |
|---|---|
| **viewer** | watch everything, open data files, convert a file to ROOT, run the analysis scripts |
| **operator** | also start and stop runs and sequences, edit the configuration and the settings (not the programs) |
| **admin** | also manage the accounts, decide whether guests may look in, choose the programs the server runs, read the activity log |

## A run in five steps

1. **Configuration**: the trigger and start mode, the record window, the raw data folder, whether testDAQ reads every card in a thread of its own (*reading*, on by default), and each card (in chain order, the first is the trigger master) with its channels, pulse directions and thresholds. Write a **Note** about the runs. Edits are kept on the server for the next run; **Save** writes them into the file.
2. **Run** → **Check links**: each card's dot turns green.
3. **Start run** (the note can be edited once more; the switches beside it: **Write the .dat file**, off = shown live only, **Convert to ROOT after the run**, **Build events**), or **Sequence…** for several runs one after the other (repeats, or a scan of the thresholds or the record window).
4. Watch it: the waveforms on the left; the tabs **Plot** (what the plots show), **Progress** (each card's state, triggers, rates) and **Setup** (the cards and their cables). **Stop** ends it cleanly.
5. The data: a folder for every run in the raw data folder, `run#####/dat/run#####_file####_DATE_TIME.dat` (a new file every 2 GiB, each with its `.conf`), and, only when **Convert to ROOT after the run** is on (off by default), `run#####/root/` with a `.root` for every `.dat` after the run (and `_events.root`, every card per trigger, when **Build events** is on). Open them on the Run page (**Source: File**) or in **Tools**.

**Without the cards:** Settings → *simulator* on → Save settings: runs then use simulated cards, and their data stay in the run folder.

## The pages

| Page | Use it to |
|---|---|
| **Run** | check the links, start and stop runs and sequences; the waveforms of one card (or channels of several cards in one plot), live or from a file, with FFT, histograms, means, zoom and measurements; each card's progress; the setup drawn from the configuration |
| **Configuration** | every setting of `testdaq.conf` (but whether the .dat file is written: Run page) with its range and what it does, and a check of what testDAQ would refuse |
| **Tools** | an overview of all channels, the timestamps of a file, a data file (ROOT, every card per trigger, text export, analysis scripts), the ROOT conversions, jobs and your outputs |
| **Settings** | the server's settings (programs, folders, simulator, ROOT and events after the run) and this browser's theme, language (English, 中文) and layout |
| **Users** | (admins) the accounts and the activity log |

Every control in detail: [src/xiaolab_daq_gui/web/README.md](src/xiaolab_daq_gui/web/README.md).

## Where things are

| What | Where |
|---|---|
| The data | the raw data folder of the configuration, a folder per run: `run#####/dat/` with `NAME.dat` and `NAME.conf` (the run's exact configuration and note), `run#####/root/` with `NAME.root` and `NAME_events.root` when they were made (after the run when **Convert to ROOT after the run** or **Build events** is on, or from Tools); with the setting *a folder for every run* off, all side by side in the raw data folder |
| Run records | `<save folder>/<date>_<time>/`: `testdaq.conf`, `testdaq.log`, `run.json` (default save folder `~/XIAOLAB_DAQ_runs` of the service account) |
| Simulator data | inside the run folder (`raw/`), never in a real raw data folder |
| Your outputs from the Tools page | `<save folder>/users/<your name>/` |

The file formats and the trigger settings: [src/xiaolab_daq_gui/core/README.md](src/xiaolab_daq_gui/core/README.md).

## If something goes wrong

| What you see | What to do |
|---|---|
| The page does not open | Is the `ssh -L` still open? Does the server run: `sudo systemctl status xiaolab-daq-web`? |
| "open the page as http://localhost:PORT" | Use `localhost` or `127.0.0.1` in the address (through ssh -L), not $YOUR_SERVER's name |
| The dot next to the run state, top right, is not green | The connection to the server is lost; the page connects again by itself |
| Start, Stop and Configuration are greyed out | You are a viewer: sign in as an operator |
| A card stays red after **Check links** | Follow the link runbook in `SJTU_TOFmeter/DAQ_YY/README.md` (in the analysis repository, not in this one) |
| testDAQ ends with an error | Its last lines are red in the testDAQ output, and in `<save folder>/<run>/testdaq.log` |
| *not sent to the server* on the Configuration page | The server did not take the edit (the reason follows); it is sent again by itself, or with your next edit |
| A red ROOT line | The `.dat` file is fine; see `raw2root.log` in the run folder, and convert the file again in Tools |
| A ROOT line *damaged* | The `.dat` file has a damaged part (e.g. a tail of zeros): the ROOT file holds the waveforms before it, checked |
| "the raw data folder must not contain blanks …" | testDAQ hands the folder to the shell: choose a folder without blanks or `; $ ( ) & | * ? ~ #` … |
| An analysis job fails with "No module named ROOT" | Check "ROOT setup (thisroot.sh)" on the Settings page |
| Saving the configuration fails | The service account cannot write that file: **Save as…** into a folder it can write |
| A button or change is not there after an update | The page loads again by itself when the server is back; if the top bar shows two versions (*v1.0.20 → v1.0.21*), press Ctrl+Shift+R |

More: [installing](INSTALL.md) · [the page and the server](src/xiaolab_daq_gui/web/README.md) · [the data and the configuration](src/xiaolab_daq_gui/core/README.md) · [tests](tests/README.md) · [what changed](CHANGELOG.md)

## License

[MIT](LICENSE): anyone may use, change and share this software, as long as the copyright notice stays with it; it
comes without any warranty.
