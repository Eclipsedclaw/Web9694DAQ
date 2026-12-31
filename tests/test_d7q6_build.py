"""build.sh in a test folder (card D7Q6, the check of 2026-12-30: 1.1, 1.2, 1.8, and the sentences about building
during a run). build.sh runs as a normal user with XIAOLAB_BUILD_TEST=DIR: every place of the computer it uses is
then inside DIR, and DIR/systemctl, a stand-in, answers instead of systemd: its start runs the service's ExecStart
once, and the stand-in package prints its version and where its Python environment is; its stop notes which version
the install folder holds at that moment. The source folder is a
stand-in too: a copy of build.sh and run_web.sh with a small package; its Python makes the environment without pip,
and the pip put there installs nothing (it notes which version the install folder holds at that moment).

Never as root, and never with a build.sh without the test mode: then the tests do not run it at all."""

import json
import os
import pwd
import shutil
import subprocess
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = os.environ.get("XIAOLAB_DAQ_TEST_TMP", os.path.join(ROOT, ".test_tmp"))
ME = pwd.getpwuid(os.getuid())          # the service account in the tests: build.sh refuses root

SYSTEMCTL = r'''#!/usr/bin/python3 -I
"""Stand-in for systemctl in the build.sh tests: notes every call in systemctl.log. start (and restart) runs the
unit's ExecStart once (the stand-in package prints its version and its environment); stop notes the version in the
install folder at that moment; is-active: the last start printed a version that is not in the file fails_to_start.
A line "start vX" or "stop vX" in the file killed_at: right after that start or stop, build.sh gets a SIGTERM."""
import os, re, signal, subprocess, sys
here = os.path.dirname(os.path.abspath(__file__))


def note(line):
    with open(os.path.join(here, "systemctl.log"), "a") as f:
        f.write(line + "\n")


def read(path, default=""):
    try:
        with open(os.path.join(here, path)) as f:
            return f.read()
    except FileNotFoundError:
        return default


note(" ".join(sys.argv[1:]))
if sys.argv[1] in ("start", "restart", "stop"):
    unit = read(os.path.join("etc", "systemd", "system", sys.argv[2]))
    cmd = re.search(r"^ExecStart=(.*)$", unit, re.M).group(1).split()
if sys.argv[1] in ("start", "restart"):
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=60).stdout.strip()
    note("started: " + out)
    with open(os.path.join(here, "running"), "w") as f:
        f.write(out)
    version = (out.split() or [""])[0]
elif sys.argv[1] == "stop":
    info = read(os.path.join(os.path.dirname(cmd[0]), "BUILD_INFO"), "\nversion: nothing").splitlines()
    version = info[1].split()[1]
    note("stopped: " + version + " in place")
    open(os.path.join(here, "running"), "w").close()
elif sys.argv[1] == "is-active":
    version = (read("running").split() or [""])[0]
    sys.exit(0 if version and version not in read("fails_to_start").split() else 3)
if sys.argv[1] in ("start", "stop") and f"{sys.argv[1]} {version}" in read("killed_at").splitlines():
    os.kill(os.getppid(), signal.SIGTERM)       # a kill (as a Ctrl-C or a dropped ssh session) at this moment
'''

PYTHON = r'''#!/bin/sh
# stand-in for /usr/bin/python3: the environment is made without pip and gets the stand-in pip; all else is python3
if [ "$1" = -m ] && [ "$2" = venv ]; then
    shift 2
    for env; do :; done
    /usr/bin/python3 -m venv --without-pip "$@" || exit 1
    lib="$("$env/bin/python" -I -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')" || exit 1
    mkdir -p "$lib/pip" && touch "$lib/pip/__init__.py" && cp "$(dirname "$0")/pip_main.py" "$lib/pip/__main__.py"
    exit
fi
exec /usr/bin/python3 "$@"
'''

PIP = '''"""Stand-in for pip in the build.sh tests: installs nothing, notes the version the install folder holds now, and
fails if the file pip_fails is in the test folder. A file during_build.json there becomes the service account's
sequence file now: a sequence started on the page while the build is made."""
import os, pwd, sys
top = os.environ["XIAOLAB_BUILD_TEST"]
try:
    with open(os.path.join(top, "opt", "XIAOLAB_DAQ_WEB", "BUILD_INFO")) as f:
        seen = f.read().splitlines()[1].split()[1]
except (OSError, IndexError):
    seen = "nothing"
with open(os.path.join(top, "pip.log"), "a") as f:
    f.write(seen + "\\n")
if os.path.exists(os.path.join(top, "during_build.json")):
    state = os.path.join(top + pwd.getpwuid(os.getuid()).pw_dir, ".local", "state", "xiaolab_daq_gui")
    os.makedirs(state, exist_ok=True)
    os.replace(os.path.join(top, "during_build.json"), os.path.join(state, "sequence.json"))
sys.exit(1 if os.path.exists(os.path.join(top, "pip_fails")) else 0)
'''

PACKAGE = {
    "__init__.py": '"""Stand-in package for the build.sh tests."""\nimport sys, types\n\n__version__ = "{version}"\n'
                   'for _name in ("uproot", "aiohttp"):         # build.sh checks that they load; not here\n'
                   '    sys.modules.setdefault(_name, types.ModuleType(_name))\n',
    "web/__init__.py": "",
    "web/__main__.py": "import sys\n\nimport xiaolab_daq_gui\n\nprint('v' + xiaolab_daq_gui.__version__, sys.prefix)\n",
    "web/server.py": "from pathlib import Path\n\nSTATIC = Path(__file__).parent / 'static'\n\n\n"
                     "def create_app():\n    pass\n",
    "web/static/index.html": "<!doctype html>\n",
    "web/static/js/app.js": "\n",
    "web/static/i18n/zh.json": "{}\n",
    "web/static/vendor/uplot/uPlot.iife.min.js": "\n",
}


def write(path, text, mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)
    if mode is not None:
        os.chmod(path, mode)


def read(path):
    with open(path) as f:
        return f.read()


class BuildScriptTests(unittest.TestCase):
    def setUp(self):
        if os.geteuid() == 0:
            self.skipTest("the build.sh tests never run as root")
        self.dir = os.path.realpath(os.path.join(TMP, "d7q6_build", self._testMethodName))
        shutil.rmtree(self.dir, ignore_errors=True)
        self.sys = os.path.join(self.dir, "sys")            # the computer, for build.sh (XIAOLAB_BUILD_TEST)
        self.src = os.path.join(self.dir, "source")         # the source folder
        self.dest = os.path.join(self.sys, "opt", "XIAOLAB_DAQ_WEB")
        self.unit = os.path.join(self.sys, "etc", "systemd", "system", "xiaolab-daq-web.service")
        for d in ("opt", "usr/local/bin", "etc/systemd/system", "run/systemd/system"):
            os.makedirs(os.path.join(self.sys, d))
        write(os.path.join(self.sys, "systemctl"), SYSTEMCTL, 0o755)
        write(os.path.join(self.dir, "python3"), PYTHON, 0o755)
        write(os.path.join(self.dir, "pip_main.py"), PIP)
        os.makedirs(self.src)
        for name in ("build.sh", "run_web.sh"):
            shutil.copy(os.path.join(ROOT, name), self.src)             # with their modes: executable
        for name in ("README.md", "INSTALL.md", "CHANGELOG.md"):
            write(os.path.join(self.src, name), "stand-in\n")
        write(os.path.join(self.src, "requirements.lock"), "# stand-in\nstand-in==1.0\n")
        write(os.path.join(self.src, "wheels", "stand_in-1.0-py3-none-any.whl"), "")
        self.version("1.0.0")

    def version(self, version):
        for name, text in PACKAGE.items():
            write(os.path.join(self.src, "src", "xiaolab_daq_gui", name), text.replace("{version}", version))

    def build(self, *args, ok=True):
        """build.sh of the stand-in source folder, in the test mode; ok: whether it must succeed"""
        script = os.path.join(self.src, "build.sh")
        if "XIAOLAB_BUILD_TEST" not in read(script):
            self.fail("this build.sh has no test mode (XIAOLAB_BUILD_TEST): not run")
        env = dict(os.environ, XIAOLAB_BUILD_TEST=self.sys, PYTHON=os.path.join(self.dir, "python3"),
                   PATH=self.sys + os.pathsep + os.environ["PATH"])     # the stand-in systemctl also comes first
        p = subprocess.run([script, *args], env=env, capture_output=True, text=True, timeout=300)
        self.assertEqual(p.returncode == 0, ok, f"build.sh {' '.join(args)}: exit {p.returncode}\n"
                                                f"{p.stdout}{p.stderr}")
        return p

    def installed(self):
        """the version in the install folder (None: none there)"""
        try:
            return read(os.path.join(self.dest, "BUILD_INFO")).splitlines()[1].split()[1]
        except OSError:
            return None

    def states(self):
        """what the stand-in systemctl noted: 'started: vVERSION PREFIX-OF-ITS-ENVIRONMENT', 'stopped: vVERSION in
        place' (the version in the install folder when the service stopped)"""
        try:
            lines = read(os.path.join(self.sys, "systemctl.log")).splitlines()
        except FileNotFoundError:
            return []
        return [line for line in lines if line.startswith(("started: ", "stopped: "))]

    def started(self):
        """what each start started: 'vVERSION PREFIX-OF-ITS-ENVIRONMENT'"""
        return [line[len("started: "):] for line in self.states() if line.startswith("started: ")]

    def opt(self):
        return sorted(os.listdir(os.path.join(self.sys, "opt")))

    def sequence(self, **seq):
        """the sequence file in the service account's state folder, as web/sequence.py writes it"""
        path = os.path.join(self.sys + ME.pw_dir, ".local", "state", "xiaolab_daq_gui", "sequence.json")
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        write(path, json.dumps(seq), 0o600)
        return path

    def test_build_sh_in_a_test_folder(self):
        """The test mode: a first install and an update stay inside the test folder, and systemd's part is the
        stand-in's: the service started each new build, from its install folder."""
        self.build("--service-user", ME.pw_name)
        self.assertEqual(self.installed(), "v1.0.0")
        unit = read(self.unit)
        self.assertIn(f"\nUser={ME.pw_name}\n", unit)
        self.assertIn(f"\nExecStart={self.dest}/run_web.sh serve --host 127.0.0.1 --port 8765\n", unit)
        self.assertEqual(os.readlink(os.path.join(self.sys, "usr", "local", "bin", "xiaolab-daq-web")),
                         self.dest + "/run_web.sh")
        self.assertEqual(self.started(), [f"v1.0.0 {self.dest}/SJTU_XIAOLAB"])
        self.version("1.0.1")
        self.build()                                    # the account and the port from the installed service
        self.assertEqual(self.installed(), "v1.0.1")
        self.assertEqual(self.started(), [f"v1.0.0 {self.dest}/SJTU_XIAOLAB", f"v1.0.1 {self.dest}/SJTU_XIAOLAB"])
        self.assertEqual(self.opt(), ["XIAOLAB_DAQ_WEB"])

    def test_service_unit(self):
        """The service unit build.sh writes (F6): a restart stops only the server, never testDAQ (KillMode=process:
        a run goes on over an update), files shared with the group (UMask=0002), restarted after a crash, the
        account, the port and the workspace given; an update without options keeps all of them."""
        ws = os.path.join(self.dir, "workspace")
        os.makedirs(os.path.join(ws, "ad9694daqtrigchain"))
        self.build("--service-user", ME.pw_name, "--port", "8799", "--workspace", ws)

        def lines():
            return [line for line in read(self.unit).splitlines() if line and not line.startswith("#")]
        first = lines()
        for line in (f"User={ME.pw_name}", f"ExecStart={self.dest}/run_web.sh serve --host 127.0.0.1 --port 8799",
                     "KillMode=process", "UMask=0002", "Restart=on-failure", "Type=simple",
                     f"Environment=XIAOLAB_DAQ_WORKSPACE={os.path.realpath(ws)}", "WantedBy=multi-user.target"):
            self.assertIn(line, first)
        self.assertEqual(len([line for line in first if line.startswith("ExecStart=")]), 1)
        self.assertFalse([line for line in first if line.startswith(("KillMode=", "UMask=")) and
                          line not in ("KillMode=process", "UMask=0002")])
        self.version("1.0.1")
        self.build()                                    # an update: the same unit, account, port and workspace
        self.assertEqual((self.installed(), lines()), ("v1.0.1", first))

    def test_build_sh_test_mode_stays_inside(self):
        """In the test mode build.sh refuses every folder outside the test folder, before it changes anything."""
        outside = os.path.join(self.dir, "outside")
        os.makedirs(outside)
        for args in ([outside + "/XIAOLAB_DAQ_WEB"], ["--bin-dir", outside], ["--unit-dir", outside]):
            p = self.build("--service-user", ME.pw_name, *args, ok=False)
            self.assertIn("is outside " + self.sys, p.stderr)
        self.assertEqual((os.listdir(outside), self.opt(), self.started()), ([], [], []))

    def test_1_1_no_install_during_a_sequence(self):
        """1.1: while a run sequence is going, build.sh refuses and says what to do (an install restarts the server,
        in the middle of the sequence), also when it cannot tell; --force builds anyway; after the sequence it
        builds as usual."""
        self.build("--service-user", ME.pw_name)
        going = dict(id="20261230_200000", by="alice", state="running", index=4, labels=["repeat"] * 40, runs=[])
        path = self.sequence(**going)
        self.version("1.0.1")
        p = self.build(ok=False)
        self.assertIn("a run sequence is going (sequence 20261230_200000 by alice, run 5 of 40)", p.stderr)
        for what in ("wait until it has ended", "Stop after this run", "--force"):
            self.assertIn(what, p.stderr)
        self.assertEqual((self.installed(), len(self.started()), self.opt()), ("v1.0.0", 1, ["XIAOLAB_DAQ_WEB"]))
        os.chmod(path, 0)                                       # it cannot tell: refused too
        p = self.build(ok=False)
        self.assertIn("cannot tell whether a run sequence is going", p.stderr)
        self.assertIn("--force", p.stderr)
        os.chmod(path, 0o600)
        write(path, '{"state": "runn')                          # cut off
        self.assertIn("cannot tell whether a run sequence is going", self.build(ok=False).stderr)
        self.assertEqual((self.installed(), len(self.started())), ("v1.0.0", 1))
        self.sequence(**going)
        p = self.build("--force")                               # built and restarted anyway, with a note
        self.assertIn("a run sequence is going", p.stdout)
        self.assertEqual((self.installed(), len(self.started())), ("v1.0.1", 2))
        self.sequence(**dict(going, state="finished", ended=1767100000.0))     # it has ended: built as usual
        self.version("1.0.2")
        self.build()
        self.assertEqual(self.installed(), "v1.0.2")

    def pip_saw(self):
        """the version the install folder held while the last build installed its packages"""
        return read(os.path.join(self.sys, "pip.log")).splitlines()[-1]

    def test_1_2_new_build_beside_the_running_one(self):
        """1.2: an update is built in FOLDER.new while the running build stays in FOLDER; the two change places while
        the service is stopped for the restart (the earlier server stops with its own build in place), and the
        earlier build goes once the new server runs. The new environment works from FOLDER, and its scripts name
        FOLDER, not FOLDER.new."""
        self.build("--service-user", ME.pw_name)
        self.version("1.0.1")
        self.build()
        self.assertEqual(self.pip_saw(), "v1.0.0")              # during the update the running build was there
        self.assertEqual(self.installed(), "v1.0.1")
        self.assertEqual(self.states()[-2:], ["stopped: v1.0.0 in place", f"started: v1.0.1 {self.dest}/SJTU_XIAOLAB"])
        activate = read(os.path.join(self.dest, "SJTU_XIAOLAB", "bin", "activate"))
        self.assertIn(f"{self.dest}/SJTU_XIAOLAB", activate)
        self.assertNotIn(".new", activate)
        self.assertEqual(self.opt(), ["XIAOLAB_DAQ_WEB"])
        self.version("1.0.2")                                   # no restart: swapped at the end (in a trial
        self.build("--no-service", "--no-link", "TRIAL")       # folder: F8 refuses it in the service's folder)
        self.version("1.0.3")
        self.build("--no-service", "--no-link", "TRIAL")
        trial = read(os.path.join(self.sys, "opt", "TRIAL", "BUILD_INFO")).splitlines()[1].split()[1]
        self.assertEqual((trial, self.installed(), len(self.started())), ("v1.0.3", "v1.0.1", 2))
        self.assertEqual(self.opt(), ["TRIAL", "XIAOLAB_DAQ_WEB"])

    def test_1_2_back_to_the_earlier_build(self):
        """1.2: when the new server does not start, the earlier build and its service file go back, and the earlier
        server is started again; when the build itself fails, the running build is not moved and nothing restarts."""
        self.build("--service-user", ME.pw_name)
        unit = read(self.unit)
        self.version("1.0.1")
        write(os.path.join(self.sys, "fails_to_start"), "v1.0.1\n")
        p = self.build("--port", "8799", ok=False)              # a new port: its service file goes back as well
        self.assertIn("the new server did not start", p.stderr)
        self.assertIn(f"the earlier build is back in {self.dest}, and the server runs again", p.stderr)
        self.assertEqual(self.installed(), "v1.0.0")
        self.assertEqual(self.started(), [f"v{v} {self.dest}/SJTU_XIAOLAB" for v in ("1.0.0", "1.0.1", "1.0.0")])
        self.assertEqual(self.states()[2:], ["stopped: v1.0.0 in place", f"started: v1.0.1 {self.dest}/SJTU_XIAOLAB",
                                             "stopped: v1.0.1 in place", f"started: v1.0.0 {self.dest}/SJTU_XIAOLAB"])
        self.assertEqual(read(self.unit), unit)
        self.assertEqual(self.opt(), ["XIAOLAB_DAQ_WEB"])
        os.remove(os.path.join(self.sys, "fails_to_start"))
        write(os.path.join(self.sys, "pip_fails"), "")
        p = self.build(ok=False)
        self.assertIn("nothing was installed", p.stderr)
        self.assertEqual(self.pip_saw(), "v1.0.0")
        self.assertEqual((self.installed(), len(self.started()), self.opt()), ("v1.0.0", 3, ["XIAOLAB_DAQ_WEB"]))

    def test_d7q8_sequence_started_during_the_build(self):
        """D7Q8 (senior): a sequence started on the page while the update is built (about a minute) is seen too:
        build.sh looks again right before it stops the service; then nothing is installed and nothing restarts."""
        self.build("--service-user", ME.pw_name)
        unit = read(self.unit)
        going = dict(id="20261231_000000", by="bob", state="running", index=0, labels=["repeat"] * 3, runs=[])
        write(os.path.join(self.sys, "during_build.json"), json.dumps(going))
        self.version("1.0.1")
        p = self.build(ok=False)
        self.assertIn("a run sequence is going (sequence 20261231_000000 by bob, run 1 of 3)", p.stderr)
        self.assertIn("nothing was installed", p.stderr)
        self.assertEqual((self.installed(), self.opt()), ("v1.0.0", ["XIAOLAB_DAQ_WEB"]))
        self.assertEqual(self.states(), ["stopped: nothing in place", f"started: v1.0.0 {self.dest}/SJTU_XIAOLAB"])
        self.assertEqual(read(self.unit), unit)

    def test_d7q8_second_signal_during_the_putting_back(self):
        """D7Q8 (senior): a second Ctrl-C, kill or dropped ssh session while build.sh puts the earlier build back no
        longer ends that half way. Here build.sh gets a SIGTERM right after the new server starts (the first: build.sh
        puts the earlier build back) and another when that putting back stops the new server; the earlier build, its
        service file and its server are all back, and build.sh ends as after a Ctrl-C (exit 130)."""
        self.build("--service-user", ME.pw_name)
        unit = read(self.unit)
        self.version("1.0.1")
        write(os.path.join(self.sys, "killed_at"), "start v1.0.1\nstop v1.0.1\n")
        p = self.build("--port", "8799", ok=False)              # a new port: its service file goes back as well
        self.assertEqual((self.installed(), self.opt(), self.states()[-1]),
                         ("v1.0.0", ["XIAOLAB_DAQ_WEB"], f"started: v1.0.0 {self.dest}/SJTU_XIAOLAB"))
        self.assertIn(f"the earlier build is back in {self.dest}, and the server runs again", p.stderr)
        self.assertEqual(self.states()[2:], ["stopped: v1.0.0 in place", f"started: v1.0.1 {self.dest}/SJTU_XIAOLAB",
                                             "stopped: v1.0.1 in place", f"started: v1.0.0 {self.dest}/SJTU_XIAOLAB"])
        self.assertEqual((read(self.unit), p.returncode), (unit, 130))

    def test_d7q8_cut_off_between_the_two_moves(self):
        """D7Q8 (senior): an install cut off between the two moves of the swap (a power cut, a kill -9) leaves the
        earlier build in FOLDER.previous, the new one in FOLDER.new and nothing in FOLDER. The next build.sh moves the
        earlier build back into FOLDER first, so that it is in place while the new one is made, and there to go back
        to; here that next build fails, and the earlier build is in place (it was deleted with FOLDER.previous)."""
        self.build("--service-user", ME.pw_name)
        os.rename(self.dest, self.dest + ".previous")           # cut off after the first move
        shutil.copytree(self.dest + ".previous", self.dest + ".new", symlinks=True)
        self.version("1.0.1")
        write(os.path.join(self.sys, "pip_fails"), "")
        p = self.build(ok=False)
        self.assertEqual((self.pip_saw(), self.installed(), self.opt()), ("v1.0.0", "v1.0.0", ["XIAOLAB_DAQ_WEB"]))
        self.assertIn("nothing was installed", p.stderr)


class BuildDocsTests(unittest.TestCase):
    """What build.sh's help, README and INSTALL say about building (read only: build.sh is not run)."""

    def test_building_during_a_sequence_said_right(self):
        """1.1: build.sh's help, README and INSTALL said that building again during a run is safe; true for a single
        run (testDAQ goes on), not for a sequence. Each says now that build.sh refuses during a sequence (--force)."""
        lines = read(os.path.join(ROOT, "build.sh")).splitlines()[1:]
        help_text = "\n".join(lines[:next(k for k, line in enumerate(lines) if not line.startswith("#"))])
        texts = [p for p in help_text.split("\n#\n") if "KillMode=process" in p]
        texts += [line for line in read(os.path.join(ROOT, "README.md")).splitlines() if "# every update" in line]
        texts += [p for p in read(os.path.join(ROOT, "INSTALL.md")).split("\n\n") if p.startswith("3. Every update")]
        self.assertEqual(len(texts), 3)
        for text in texts:
            self.assertNotIn("during a run is safe", text)
            self.assertIn("sequence", text)
            self.assertIn("--force", text)

    def test_1_8_older_version_recipe(self):
        """1.8: INSTALL's recipe for building an older version ended with git checkout main (main is an old version,
        so the next routine build installed it); it ends with git checkout - (back to where you were), also when the
        build fails or is refused."""
        text = read(os.path.join(ROOT, "INSTALL.md"))
        self.assertFalse("git checkout main" in text, "INSTALL.md still says git checkout main")
        recipe = text.split("To build an older version: `", 1)[1].split("`", 1)[0]
        self.assertEqual(recipe, "git checkout vX.Y.Z && { ./setup.sh && sudo ./build.sh ...; git checkout -; }")


if __name__ == "__main__":
    unittest.main()
