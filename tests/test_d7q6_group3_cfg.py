"""Card D7Q6, group 3 (configuration and inputs) of the full check of v1.0.41 (report 261230_web9694daq_check,
section 3c: the reviewer's IDs B7, B8, B10, B11, B16, B19, D9, D10, D11, E16), each test failing on v1.0.89."""

import json
import os
import re
import threading
import unittest
from unittest import mock

import numpy as np

from xiaolab_daq_gui.core.rawstream import HEADER
from xiaolab_daq_gui.web import server
from xiaolab_daq_gui.core.daqconfig import ConfigError, check_config, config_from_text, config_to_text, valid_ip_suffix
from tests.test_core import lab_config
from tests.test_d7q6_page import PageScriptCase
from tests.test_web import CHANGE, WebTestCase


class IpDigitTests(unittest.TestCase):
    def test_b19_only_ascii_digits(self):
        """B19: after a first digit 1-9 the card address check took any Unicode digit ("6٣.19", "63.1９"), which testDAQ
        cannot read."""
        self.assertTrue(valid_ip_suffix("63.19"))
        for ip in ("٣.19", "6٣.19", "63.1９", "63.19\u0663"):
            self.assertFalse(valid_ip_suffix(ip), ip)
        cfg = lab_config()
        cfg.boards[0].IP = "6٣.19"
        self.assertIn("board 1.IP", {p.where for p in check_config(cfg, check_paths=False) if p.level == "error"})


class FileKeyTests(unittest.TestCase):
    def test_b16_duplicate_key_refused(self):
        """B16: a setting written twice in a group took the last value without a word; libconfig, testDAQ's reader,
        refuses the whole file (checked with libconfig 9.2.0), so the page's reader now does too, with the line."""
        text = config_to_text(lab_config())
        twice = text.replace("daqruntime=4;", "daqruntime=4;\n  daqruntime=9;", 1)
        with self.assertRaisesRegex(ConfigError, r"line \d+: daqruntime is set a second time in its group"):
            config_from_text(twice)
        board = re.sub(r"(brdID=\d+;)", r'\1\n    IP="63.19";', text, count=1)
        with self.assertRaisesRegex(ConfigError, "IP is set a second time"):
            config_from_text(board)

    def test_b16_unknown_keys_noted(self):
        """B16: settings this page does not know vanished on Save without a note; they are now named when the file
        is read (runNumber, which the server writes into a run's record, is not one of them)."""
        text = config_to_text(lab_config(), run_number=75)
        text = text.replace("daqruntime=4;", "daqruntime=4;\n  newSetting=1;", 1)
        text = re.sub(r"(brdID=\d+;)", r"\1\n    gain=3;", text, count=1) + "\nextra_group = { x = 1; };\n"
        cfg, notes = config_from_text(text)
        self.assertEqual(cfg, config_from_text(config_to_text(lab_config()))[0])      # the settings read as before
        self.assertEqual(notes, ["not settings this page knows, not kept when the file is saved: extra_group, "
                                 "global_config.newSetting, board 1.gain"])
        self.assertEqual(config_from_text(config_to_text(lab_config(), run_number=75))[1], [])


class RequestErrorTests(WebTestCase):
    async def test_d10_infinity_is_a_400(self):
        """D10: Infinity (JSON allows it) as a whole number gave a bare server error (500, OverflowError)."""
        await self.login("view1")
        for raw in ('{"id": Infinity}', '{"id": -Infinity}', '{"id": NaN}'):
            r = await self.client.post("/api/tools/cancel", data=raw,
                                       headers={**CHANGE, "Content-Type": "application/json"})
            self.assertEqual(r.status, 400, raw)
            self.assertIn("id must be a whole number", (await r.json())["error"])

    async def test_d11_unknown_charset_is_a_400(self):
        """D11: a request whose charset Python does not know gave a bare server error (500, LookupError), also the
        sign-in."""
        await self.login("view1")
        for path in ("/api/login", "/api/tools/cancel"):
            r = await self.client.post(path, data=b'{"name": "x", "password": "y"}',
                                       headers={**CHANGE, "Content-Type": "application/json; charset=x-no-such"})
            self.assertEqual(r.status, 400, path)
            self.assertEqual((await r.json())["error"], "the request is not JSON")


class SaveTests(WebTestCase):
    async def edit(self, change):
        """change(config dict) on the server's configuration, through the page's API"""
        c = await (await self.client.get("/api/config")).json()
        mine = json.loads(json.dumps(c["config"]))
        change(mine)
        r = await self.client.put("/api/config", json={"config": mine, "base": c["version"]}, headers=CHANGE)
        self.assertEqual(r.status, 200, await r.text())

    def file(self):
        with open(self.conf, "rb") as f:
            return f.read()

    async def test_b10_unreadable_file_not_saved(self):
        """B10: a mask of -1 (from a script; the page has no such field) was saved as "channelenable=0x-1;", a file
        no reader takes (the server's next start fell back to its defaults). Save now refuses it and keeps the file."""
        await self.login("oper1")
        before = self.file()
        await self.edit(lambda c: c["boards"][0].update(channelenable=-1))
        r = await self.client.post("/api/config/save", json={}, headers=CHANGE)
        self.assertEqual(r.status, 400, await r.text())
        self.assertIn("not saved: the file would not read back", (await r.json())["error"])
        self.assertIn("8-bit mask", (await r.json())["error"])
        self.assertEqual(self.file(), before)
        await self.edit(lambda c: c["boards"][0].update(channelenable=0xFF))      # a good one is saved as before
        r = await self.client.post("/api/config/save", json={}, headers=CHANGE)
        self.assertEqual(r.status, 200, await r.text())

    async def test_b11_read_only_file_kept(self):
        """B11: Save replaces the file through its folder (a new file put in its place), so a file made read-only in
        a writable folder was replaced all the same; and the page's question (save_check) looked at the file's right,
        not the folder's, so it said yes for a writable file in a folder the server may not write."""
        await self.login("oper1")
        await self.edit(lambda c: c["global"].update(daqruntime=7))
        before = self.file()
        os.chmod(self.conf, 0o444)
        self.addCleanup(os.chmod, self.conf, 0o644)
        r = await self.client.post("/api/config/save", json={}, headers=CHANGE)
        self.assertEqual(r.status, 400, await r.text())
        self.assertIn("is read-only", (await r.json())["error"])
        self.assertEqual((self.file(), os.stat(self.conf).st_mode & 0o777), (before, 0o444))
        target = await (await self.client.get("/api/config/target")).json()
        self.assertFalse(target["ok"])
        os.chmod(self.conf, 0o644)                      # a writable file in a folder the server may not write
        folder = os.path.dirname(self.conf)
        os.chmod(folder, 0o555)
        self.addCleanup(os.chmod, folder, 0o755)
        target = await (await self.client.get("/api/config/target")).json()
        self.assertEqual((target["ok"], target["why"]), (False, f"the server may not write {os.path.realpath(folder)}"))
        os.chmod(folder, 0o755)
        r = await self.client.post("/api/config/save", json={}, headers=CHANGE)      # writable again: saved
        self.assertEqual(r.status, 200, await r.text())
        self.assertNotEqual(self.file(), before)

    async def test_e16_relative_path_refused(self):
        """E16 (server part): a relative path counted from the server's working folder; Save now wants the whole
        path, and writes nothing."""
        await self.login("oper1")
        name = "e16_relative_save_test.conf"
        here = os.path.join(os.getcwd(), name)
        self.addCleanup(lambda: os.path.exists(here) and os.remove(here))
        for path in (name, "./" + name):
            r = await self.client.post("/api/config/save", json={"path": path}, headers=CHANGE)
            self.assertEqual(r.status, 400, await r.text())
            self.assertIn("give the whole path of the file", (await r.json())["error"])
            self.assertFalse(os.path.exists(here))
        target = await (await self.client.get("/api/config/target", params={"path": name})).json()
        self.assertFalse(target["ok"])


class TypedPathTests(PageScriptCase):
    def test_e16_typed_path_from_the_folder_shown(self):
        """E16 (page part): a path typed in the file chooser counts from the folder shown ("sub/x.conf" went to the
        server's working folder)."""
        got = self.run_page("""import "./browser.js";
import { typedPath } from "./js/ui.js";
console.log("RESULT " + JSON.stringify([typedPath("/data/conf", "sub/x.conf"), typedPath("/data/conf/", "x.conf"),
  typedPath("/", "x.conf"), typedPath("/data/conf", "/etc/y.conf"), typedPath("/data/conf", "~/z.conf"),
  typedPath("/data/conf", "")]));
""")
        self.assertEqual(got, ["/data/conf/sub/x.conf", "/data/conf/x.conf", "/x.conf", "/etc/y.conf", "~/z.conf", ""])


class SequenceFolderTests(WebTestCase):
    async def test_b8_relative_folder_fixed_at_the_start(self):
        """B8: a relative raw data folder was counted at every run of a sequence from the file loaded at that moment
        (another file opened during the sequence moved the later runs' data). It now counts from the file loaded
        when the sequence starts: the runs' configurations, and the one kept for a restart, carry the whole path."""
        st = self.station
        st.cfg.global_config.rawdataFileDir = "rel_raw"
        folder = os.path.dirname(os.path.abspath(st.cfg_path))
        spec = st.sequence.clean({"kind": "repeat", "count": 2, "duration_s": 1})
        base = st.sequence.base(spec)
        self.assertEqual(base.global_config.rawdataFileDir, os.path.join(folder, "rel_raw"))
        _, cfgs, _ = st.sequence.plan(spec, base, check=False)
        self.assertEqual({c.global_config.rawdataFileDir for c in cfgs}, {os.path.join(folder, "rel_raw")})
        self.assertEqual(st.cfg.global_config.rawdataFileDir, "rel_raw")          # the edited one is not changed


class BoardMergeTests(PageScriptCase):
    def test_b7_two_board_list_changes_not_merged(self):
        """B7: when this page added, removed or moved a board and someone else did too, this page's list won and the
        other's change was lost without a word. mergeBoards now gives null then (the page shows theirs and says so);
        one side's list change and edits of the same boards are merged as before."""
        got = self.run_page("""import "./browser.js";
import { mergeBoards } from "./js/pages/config.js";
const b = (id, thr = 100) => ({ brdID: id, IP: id + ".19", thresholds: [thr] });
const base = [b(1), b(2)];
const both = mergeBoards([b(1), b(2), b(9)], base, [b(1)]);                 // they added 9, I removed 2
const mineOnly = mergeBoards([b(1, 150), b(2)], base, [b(1), b(2), b(3)]);  // they edited 1, I added 3
const theirsOnly = mergeBoards([b(1), b(2), b(9)], base, [b(1, 120), b(2)]);   // they added 9, I edited 1
console.log("RESULT " + JSON.stringify({ both, mineOnly: mineOnly.map((x) => [x.brdID, x.thresholds[0]]),
  theirsOnly: theirsOnly.map((x) => [x.brdID, x.thresholds[0]]) }));
""")
        self.assertIsNone(got["both"])
        self.assertEqual(got["mineOnly"], [[1, 150], [2, 100], [3, 100]])
        self.assertEqual(got["theirsOnly"], [[1, 120], [2, 100], [9, 100]])


class FullSamplesThreadTests(WebTestCase):
    async def test_d9_full_samples_encoded_off_the_event_loop(self):
        """D9: the JSON of a full-resolution file waveform (every sample) is made in a worker thread, so a big
        answer does not hold up the server's event loop; the answer itself is the same."""
        dat = os.path.join(self.root, "data", "run00098.dat")
        with open(dat, "wb") as f:
            y = (8192 + np.arange(3000) % 7).astype("<u2")
            f.write(HEADER.pack((0xB1 << 24) | (24 + 2 * len(y)), 10010, 100, 0) + y.tobytes())
        loop_thread, where, real = threading.current_thread(), [], json.dumps

        def dumps(obj, *a, **k):
            text = real(obj, *a, **k)
            if '"raw"' in text:
                where.append(threading.current_thread())
            return text
        q = {"path": dat, "board": "1", "trigger": "0", "bins": "100", "channels": "0", "full": "1"}
        with mock.patch.object(server.json, "dumps", dumps), mock.patch.object(server.web, "json_response",
                                                                                 self.loop_json(loop_thread, where)):
            r = await self.client.get("/api/files/waveforms", params=q)
            self.assertEqual(r.status, 200)
            data = (await r.json())["channels"][0]["data"]
        self.assertEqual((data["mode"], len(data["y"])), ("raw", 3000))
        self.assertTrue(where, "the full answer was not encoded")
        self.assertNotIn(loop_thread, where, "the full answer was encoded in the event loop")

    @staticmethod
    def loop_json(loop_thread, where):
        real = server.web.json_response

        def json_response(data=None, **k):
            if '"raw"' in json.dumps(data):
                where.append(threading.current_thread())
            return real(data, **k)
        return json_response


if __name__ == "__main__":
    unittest.main()
