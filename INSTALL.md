# Installing XIAOLAB DAQ

Back to the [README](README.md).

## Install and update (on $YOUR_SERVER)

1. Once, as your normal user (no sudo), set up this folder: it downloads the exact packages of `requirements.lock` from the official PyPI server into `wheels/` and makes the Python environment `SJTU_XIAOLAB/` with `/usr/bin/python3`, the Python that build.sh uses for the service, whatever `python3` your PATH finds first (for another one, give both the same: `PYTHON=/path/to/python3 ./setup.sh`, `sudo env PYTHON=/path/to/python3 ./build.sh`). An environment made earlier with another Python is kept, and setup.sh says so.

   ```bash
   cd $YOUR_INSTALL_DIR/Web9694DAQ        # the folder of this repository
   ./setup.sh
   ```

2. The first build: it goes to `/opt/XIAOLAB_DAQ_WEB`, adds the command `xiaolab-daq-web`, installs the systemd service `xiaolab-daq-web` that runs the server as the account you name (it needs the raw data folder, so the owner of `DAQ_yy_data/raw`), and makes the first admin account (it asks for the password):

   ```bash
   sudo ./build.sh --service-user $YOUR_USER --admin $YOUR_USER
   ```

   The default program paths (testDAQ, raw2root_new, the analysis scripts) come from the folder that holds `ad9694daqtrigchain` and `SJTU_TOFmeter`: by default the folder above this one, if `ad9694daqtrigchain` is there; elsewhere add `--workspace $YOUR_WORKSPACE`. The service keeps it (as `XIAOLAB_DAQ_WORKSPACE`), and paths set on the Settings page always win.

3. Every update: `sudo ./build.sh` (the service keeps its account, port and workspace; a single run that is going goes on, and open pages load again by themselves). **Not during a run sequence:** an install restarts the server, which must not happen in the middle of a sequence, so build.sh refuses while one is going and says which: wait until it has ended, or end it on the Run page (*Stop after this run*, or *Stop*), then build; `sudo ./build.sh --force` builds anyway. Check a build with `./run_tests.sh --build /opt/XIAOLAB_DAQ_WEB`; `BUILD_INFO` in the build says its version and git commit.
4. **Updating to v1.0.28 (a folder for every run)**, in this order: (1) `sudo ./build.sh`; (2) on the Configuration page set the raw data folder to the folder the run folders go in, `$YOUR_DATA_DIR/DAQ_yy_data` (not `…/raw`), and Save; (3) take a short run: it appears as `DAQ_yy_data/run#####/dat` with the number after the last one in `raw/`; (4) only then move the older runs: `python3 SJTU_TOFmeter/DAQ_YY/scripts/organize_runs.py $YOUR_DATA_DIR/DAQ_yy_data/raw` (a dry run), then the same with `--do`. Moved the other way round, testDAQ would find no .dat left in `raw/` and number the next run 0 (Start refuses that case).

4. Accounts from the command line, as the service account:

   ```bash
   sudo -u $YOUR_USER xiaolab-daq-web user add alice --role operator     # asks for the password
   sudo -u $YOUR_USER xiaolab-daq-web user list
   sudo -u $YOUR_USER xiaolab-daq-web user password alice
   sudo -u $YOUR_USER xiaolab-daq-web user role alice viewer
   ```

5. The service: `sudo systemctl status xiaolab-daq-web`, `sudo systemctl restart xiaolab-daq-web`, its log `sudo journalctl -u xiaolab-daq-web`. Remove everything with `sudo systemctl disable --now xiaolab-daq-web; sudo rm -rf /opt/XIAOLAB_DAQ_WEB /usr/local/bin/xiaolab-daq-web /etc/systemd/system/xiaolab-daq-web.service`.

`./build.sh --help` lists the options (another folder, `--port`, `--no-service`, ...). The build installs only the files in `wheels/`, so it needs no network, and it never writes into this folder. A new build is made beside the running one (`/opt/XIAOLAB_DAQ_WEB.new`) and takes its place while the service is stopped for the restart; if the build fails, or the new server does not start, the earlier one is put back (and started again). The desktop window of v0.0.5 and earlier (`/opt/XIAOLAB_DAQ_GUI`, command `xiaolab-daq-gui`) is not touched; remove it with `sudo rm -rf /opt/XIAOLAB_DAQ_GUI /usr/local/bin/xiaolab-daq-gui` when nobody needs it.

To try the page from this folder without the service, as yourself and on another port: `./run_web.sh serve --port 8766` (your own settings and accounts; turn on the simulator on the Settings page to run without the cards).
If the service runs as your own account, the trial needs its own state folder, or it does not start (one server per state folder), and its own settings, so that a setting changed in the trial (the simulator, say) never reaches the service: `XDG_STATE_HOME=~/xiaolab-trial XDG_CONFIG_HOME=~/xiaolab-trial ./run_web.sh serve --port 8766`, its first account with `XDG_STATE_HOME=~/xiaolab-trial XDG_CONFIG_HOME=~/xiaolab-trial ./run_web.sh user add NAME --role admin`.

## Where the server keeps its own files

All files of the server belong to the account it runs as (the service account, e.g. $YOUR_USER):

| What | Where |
|---|---|
| Server settings | `~/.config/xiaolab_daq_gui/web.json` |
| Accounts, sign-ins, the activity log, the run being followed, the ROOT queue, the run sequence | `~/.local/state/xiaolab_daq_gui/` (only that account can read it) |
| Run records and users' outputs | the save folder (a setting; default `~/XIAOLAB_DAQ_runs`) |

How much data a run writes depends mostly on the thresholds and the noise: the 30-minute runs of the 8 cards on 2026-12-30 wrote about 96 GB of `.dat` files each (about 190 GB per hour); look at the size of a recent run's `dat/` folder. A full ROOT conversion (**Convert to ROOT after the run**, off by default) adds about 85 % of that (31 GB for a run of 37 GB, see the CHANGELOG of v1.0.34), and `NAME_events.root` (**Build events**) adds a file of its own.

## Versions

The version is vMAJOR.MINOR.PATCH (on the page, top left; in `xiaolab-daq-web --version`, `BUILD_INFO` and every `run.json`). Every change adds 1 to PATCH. MINOR (a bigger step) and MAJOR (major changes, releases) change only when you choose so. Each version is one commit with the tag `vX.Y.Z` in the git repository of this folder (version.sh never pushes; the repository's remote, `origin`, is on GitHub, so look at what a commit holds before you push it), and [CHANGELOG.md](CHANGELOG.md) says what changed.

```bash
./version.sh                                   # the version, its commit, and what changed since
./version.sh minor -m "Used for the first beam test"     # e.g. v1.0.7 -> v1.1.0, and commit + tag
./version.sh major -m "Second release"         # e.g. v1.3.2 -> v2.0.0
./version.sh commit -m "..."                   # after you changed the number in __init__.py by hand
git log --oneline --decorate                   # every version
git diff v1.0.40 v1.0.41 --stat                # the files one version changed
```

The tags exist only in the repository where the versions are made; a copy cloned from GitHub has no tags, and its history starts with v1.0.30 (the first public version, one commit). There, find a version's commit with `git log --all --oneline --grep '^v1.0.41:'` and use the commit's id where the commands here say `vX.Y.Z`.

A step takes the notes under "Unreleased" in CHANGELOG.md (and each `-m NOTE`), puts them under the new version, writes the number into `src/xiaolab_daq_gui/__init__.py`, and commits the changes of the files git already tracks (and whatever is staged, such as a merge in progress). New files are never committed by a step: `./version.sh` and each step list them, and `git add FILE` puts one into the next step, so that a local configuration, data or a key cannot reach the repository unseen (`.gitignore` also keeps data, logs, top-level `.conf` files and editor files out). To build an older version: `git checkout vX.Y.Z && { ./setup.sh && sudo ./build.sh ...; git checkout -; }` (only between two sequences: the build.sh of an older version may not check). Its last step, `git checkout -`, brings this folder back to where you were, also when the build fails or is refused, so that the next routine `sudo ./build.sh` builds what you had before, not the older version (nor `main`, which may hold an older version). The desktop versions, v0.0.5 and earlier, are not in this repository.

## Safety

The server listens on 127.0.0.1 only and answers only to local addresses, so it is reached through ssh (where your $YOUR_SERVER login is checked) and cannot be tricked into answering another website. Passwords are kept as salted scrypt hashes; the sign-in cookie cannot be read by scripts and is never sent by other websites; every change must come from the page itself; the passwords of a name are tried one at a time, and after a wrong one the next waits longer (0.5 s, 1 s, 2 s, … up to 30 s), so guessing is slow while the right password always signs in. A new password, or an account removed and made again (also from the command line), ends the sign-ins made before, and a page whose rights changed is disconnected and checked again. The server runs as the service account, never as root, and starts testDAQ as that account. Only admins choose the programs it runs. **Save** writes only `NAME.conf` files, never into a hidden folder of the home folder, the server's own folders or over a run's records; the files the server writes next to the data get names no one can guess and are never written through a link.

**The raw data folder is writable by the whole group ($YOUR_GROUP) and has no sticky bit**, so any member could delete or rename the files of others there. Recommended, once, by its owner: `chmod +t $YOUR_DATA_DIR/DAQ_yy_data/raw` (then only a file's owner may delete or rename it). The service runs with `UMask=0002`: the run folders and files it and testDAQ make are writable by the group too, so the analysis of another group member can put its results into the run folder (`runNNNNN/L0`, `L1`, …). That works only when they belong to the shared group: a new file gets the primary group of the account that makes it (usually a group of its own, holding only that account), unless its folder is set-group-ID. So the raw data folder must be of $YOUR_GROUP and set-group-ID, once, by its owner: `chgrp $YOUR_GROUP $YOUR_DATA_DIR/DAQ_yy_data/raw && chmod g+s $YOUR_DATA_DIR/DAQ_yy_data/raw` (`ls -ld` then shows `drwxrwsr-x`); the folders made in it take its group and pass the bit on. Run folders made before (with the default 022) need it once, by their owner: `chmod g+w $YOUR_DATA_DIR/DAQ_yy_data/raw/runNNNNN`.

## The folders

| Path | Content |
|---|---|
| `setup.sh`, `build.sh`, `run_web.sh`, `run_tests.sh` | setup, build and service, start (or the account commands), tests |
| `version.sh`, `CHANGELOG.md` | the version number and what changed in each version |
| `requirements.lock` | the exact package versions the server is tested with |
| `src/xiaolab_daq_gui/core/` | no web: the configuration, the data files, the event builder ([README](src/xiaolab_daq_gui/core/README.md)) |
| `src/xiaolab_daq_gui/web/` | the server and the page ([README](src/xiaolab_daq_gui/web/README.md)) |
| `src/xiaolab_daq_gui/testing/fake_testdaq.py` | the simulator (`--short`, `--missing`, `--pulse AMP`, `--fail link:N`, `fw:N`, `trigger`) |
| `tests/` | automatic tests ([README](tests/README.md)) |
| `wheels/`, `SJTU_XIAOLAB/` | made by `setup.sh`: the packages and the Python environment |
