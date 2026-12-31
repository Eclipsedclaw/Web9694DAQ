"""build.sh checks of group 3e (card D7Q6, the check of 2026-12-30): F8, a trial build in another folder leaves the
installed service alone, and a build without a restart never replaces the code under the running server; F14, FOLDER
without blanks or special characters, and a --workspace that holds ad9694daqtrigchain. The same test mode and
stand-ins as tests/test_d7q6_build.py (XIAOLAB_BUILD_TEST: never the real /opt or systemd)."""

import os

from tests import test_d7q6_build as base      # not "from ... import BuildScriptTests": its tests would run here too
from tests.test_d7q6_build import ME, read


class BuildChecksGroup3Tests(base.BuildScriptTests):
    # only the tests below: the inherited ones run in tests/test_d7q6_build.py
    for _name in [n for n in vars(base.BuildScriptTests) if n.startswith("test_")]:
        locals()[_name] = None
    del _name

    def unchanged(self):
        """what an install leaves behind: the service file, the command and the install folder"""
        link = os.path.join(self.sys, "usr", "local", "bin", "xiaolab-daq-web")
        return read(self.unit), os.readlink(link), self.installed(), self.opt(), len(self.started())

    def test_f8_trial_build_in_another_folder(self):
        """F8: with the service, a build into another FOLDER is refused before anything changes, and says how to
        try a build; with --no-service --no-link it is built there and the service, its file and the command stay
        as they were."""
        self.build("--service-user", ME.pw_name)
        before = self.unchanged()
        self.version("1.0.1")
        for args in (["TRIAL"], ["TRIAL", "--no-link"]):
            p = self.build(*args, ok=False)
            self.assertIn(f"runs from {self.dest}", p.stderr)
            self.assertIn("--no-service --no-link", p.stderr)
            self.assertEqual(self.unchanged(), before)
        self.build("TRIAL", "--no-service", "--no-link")
        self.assertEqual(self.unchanged()[:3], before[:3])
        self.assertEqual(self.opt(), ["TRIAL", "XIAOLAB_DAQ_WEB"])
        self.assertEqual(len(self.started()), 1)

    def test_f8_no_restart_in_the_service_folder(self):
        """F8: --no-service, or --unit-dir, on the FOLDER the installed service runs from is refused (the running
        server would go on with its code replaced); without them the update restarts the server as before."""
        self.build("--service-user", ME.pw_name)
        before = self.unchanged()
        self.version("1.0.1")
        check = os.path.join(self.sys, "check")
        os.makedirs(check)
        for args, how in ((["--no-service", "--no-link"], "--no-service"), (["--unit-dir", check], "--unit-dir")):
            p = self.build(*args, ok=False)
            self.assertIn(f"runs from {self.dest}: with {how} its code would change under the running server",
                          p.stderr)
            self.assertEqual(self.unchanged(), before)
        self.assertEqual(os.listdir(check), [])
        self.build()
        self.assertEqual((self.installed(), len(self.started())), ("v1.0.1", 2))

    def test_f8_help_agrees(self):
        """F8: the help no longer offers --no-link alone for a trial build."""
        p = self.build("--help")
        self.assertNotIn("e.g. to try a build in another FOLDER", p.stdout)
        self.assertIn("To try a build in another FOLDER: --no-service --no-link", p.stdout)

    def test_f14_folder_without_blanks_or_specials(self):
        """F14: a FOLDER with a blank or % (systemd's specifier sign) is refused before anything is made."""
        for name in ("XIAOLAB DAQ", "XIAOLAB%i", os.path.join(self.sys, "opt", "a b")):
            p = self.build(name, "--service-user", ME.pw_name, ok=False)
            self.assertIn("FOLDER: use a folder without blanks or special characters", p.stderr)
        self.assertEqual(self.opt(), [])
        self.assertFalse(os.path.exists(self.unit))

    def test_f14_workspace_holds_ad9694daqtrigchain(self):
        """F14: a --workspace without ad9694daqtrigchain is refused before anything is made; with it, the service
        gets it; a workspace taken over from the installed service that lost it only gets a note."""
        ws = os.path.join(self.dir, "workspace")
        os.makedirs(ws)
        p = self.build("--service-user", ME.pw_name, "--workspace", ws, ok=False)
        self.assertIn(f"--workspace {ws} does not hold ad9694daqtrigchain", p.stderr)
        self.assertEqual(self.opt(), [])
        os.makedirs(os.path.join(ws, "ad9694daqtrigchain"))
        self.build("--service-user", ME.pw_name, "--workspace", ws)
        self.assertIn(f"\nEnvironment=XIAOLAB_DAQ_WORKSPACE={ws}\n", read(self.unit))
        os.rmdir(os.path.join(ws, "ad9694daqtrigchain"))
        self.version("1.0.1")
        p = self.build()
        self.assertIn("does not hold ad9694daqtrigchain", p.stdout)
        self.assertEqual(self.installed(), "v1.0.1")
