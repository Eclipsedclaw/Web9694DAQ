"""Card D7Q6, group 3 (configuration and inputs) of the full check of v1.0.41 (report 261230_web9694daq_check,
section 3c: the reviewer's IDs B7, B8, B10, B11, B16, B19, D9, D10, D11, E16), each test failing on v1.0.89."""

import json
import os
import unittest

from xiaolab_daq_gui.core.daqconfig import check_config, valid_ip_suffix
from tests.test_core import lab_config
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


if __name__ == "__main__":
    unittest.main()
