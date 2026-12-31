"""Card D7Q6, group 3b (file access and writes) of the full check of v1.0.41 (report 261230_web9694daq_check: the
reviewers' IDs D12, B13, B14, D2, B6, and the overflows O1, O2), each test failing on the code before its fix."""

import os

from xiaolab_daq_gui.core.daqconfig import ConfigError, config_from_text
from xiaolab_daq_gui.web.files import DataFiles, FileAccessError
from tests.test_web import CHANGE, WebTestCase

SECRET = "hunter2Secret"            # a line of a file that is not a configuration, e.g. a key or a password


class DataFolderTests(WebTestCase):
    async def test_d12_whole_computer_never_a_data_folder(self):
        """D12: a data folder written "//" or /proc/self/root (or a link to /) passed the "never /" rule, which compared
        abspath, so guests could open every file the service account reads. Settings refuse it now, and one saved
        before is left out of the list, and out of the "inside a data folder" test."""
        await self.login("oper1")
        link = os.path.join(self.root, "to_root")
        os.symlink("/", link)
        for bad in ("//", "/proc/self/root", link, "/", "/proc/1/root"):
            r = await self.client.put("/api/settings", json={"changes": {"data_dirs": [bad]}}, headers=CHANGE)
            self.assertEqual(r.status, 400, bad)
            self.assertIn("data_dirs: " + bad, (await r.json())["error"])
        self.assertEqual(self.station.settings.data_dirs, [os.path.join(self.root, "data")])     # nothing saved
        good = os.path.join(self.root, "more")
        os.makedirs(good)
        r = await self.client.put("/api/settings", json={"changes": {"data_dirs": [good]}}, headers=CHANGE)
        self.assertEqual(r.status, 200, await r.text())
        self.station.settings.data_dirs = ["//", "/proc/self/root", link, good]      # saved by an older version
        self.station._roots_cache = None
        roots = [path for _, path in self.station.data_roots()]
        self.assertIn(good, roots)
        self.assertFalse({"//", "/proc/self/root", link} & set(roots), roots)
        for files in (self.station.files, DataFiles(lambda: [("data", "//"), ("data", "/proc/self/root"),
                                                             ("data", link)])):
            with self.assertRaises(FileAccessError):
                files.check("/etc", want_file=False)
        await self.logout()
        r = await self.client.get("/api/files/list", params={"dir": "/etc"})     # a guest
        self.assertEqual(r.status, 403, await r.text())


class ReadingErrorTests(WebTestCase):
    async def test_b13_errors_name_the_line_not_the_text(self):
        """B13: an error of Open… quoted the file it read (20 characters, a word, a value), so an operator could read
        pieces of any file the service account reads. The errors now give the line and the kind of problem; a name
        only when it is a setting of a configuration."""
        s = SECRET
        cases = {f"api_key: {s};\n": "line 1: expected a value, found a name",
                 f"user = 1;\npassword = ${s};\n": "line 2: a character a testdaq.conf does not use",
                 f'token = "{s}\n': "line 1: text in quotes that is not closed",
                 f"{s} {s}\n": "line 1: expected '=', found a name",
                 f"{s} = 1;\n{s} = 2;\n": "line 2: a setting is set a second time",
                 f"x = 1;\n{s} = (": "line 2: expected a value, found the end of the file",
                 f'global_config = {{ daqruntime = "{s}"; }};\nboard_config = ();\n':
                     "global_config.daqruntime: testDAQ reads a whole number here",
                 f'global_config = {{ }};\nboard_config = ({{ brdID = 1; IP = 7{len(s)}; }});\n':
                     "board 1.IP: testDAQ reads text in double quotes here",
                 f'global_config = {{ }};\nboard_config = ({{ brdID = 1; IP = "{s}"; pulse_lim = 9{len(s)}99999; }});\n':
                     "board 1.pulse_lim is outside"}
        for text, said in cases.items():
            with self.assertRaises(ConfigError, msg=text) as caught:
                config_from_text(text)
            self.assertIn(said, str(caught.exception))
            self.assertNotIn(s, str(caught.exception))
            self.assertNotIn(str(len(s)), str(caught.exception))
        with self.assertRaisesRegex(ConfigError, r"^line 3: daqruntime is set a second time"):     # a setting: named
            config_from_text("global_config = {\n daqruntime = 1;\n daqruntime = 2; };")
        await self.login("oper1")
        path = os.path.join(self.root, "keys.txt")
        with open(path, "w") as f:
            f.write(f"# the keys\npassword = {s};\n")
        r = await self.client.post("/api/config/open", json={"path": path}, headers=CHANGE)
        self.assertEqual(r.status, 400, await r.text())
        self.assertIn("line 2: expected a value, found a name", (await r.json())["error"])
        self.assertNotIn(s, await r.text())
