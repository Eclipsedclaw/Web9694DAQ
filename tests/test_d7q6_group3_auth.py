"""The fixes of sign-in and request limits from group 3 of the full check of v1.0.41 (report 261230_web9694daq_check,
section 3b; the user's card D7Q6, 2026-12-30: fix all), each test failing on the code before its fix. The IDs are the
reviewers' findings (D: the server). None was open to anyone in this installation (the page is reached only through
ssh -L on localhost): they are hardening, and normal use behaves as before."""

import asyncio
import json
import os
import shutil
import time
import unittest
from unittest import mock

from xiaolab_daq_gui.web import server
from xiaolab_daq_gui.web.accounts import SESSION_IDLE_S, SESSION_MAX_S, Sessions
from tests.test_web import CHANGE, PASSWORD, TMP, WebTestCase


class PasswordChangeLimitTests(WebTestCase):
    async def test_d7_present_password_tries_wait(self):
        """D7: the present password of a password change was checked without a limit (scrypt, 16 MB each, as many at
        once as were sent). It now has the limit of sign-ins, counted with them: one check of a name at a time, a
        try before the name's next allowed time is refused at once (429, with the wait), and a wrong one makes the
        next try wait; the right password works at the first try after the wait (never a lock-out, D6)."""
        await self.login("view1")

        async def change(old, new="a new password 1"):
            return await self.client.post("/api/password", json={"old": old, "new": new}, headers=CHANGE)
        with mock.patch.object(server, "LOGIN_WAIT_MAX_S", 0.5):          # the waits short: 0.5 s at most
            for _ in range(2):
                answers = await asyncio.gather(*(change(f"wrong {k}") for k in range(3)))   # at once
                self.assertEqual(sorted(a.status for a in answers), [403, 429, 429])
                self.assertIn("try again in", (await next(a for a in answers if a.status == 429).json())["error"])
            self.assertEqual(self.client.app["login_fails"].get("view1"), 2)    # the refused tries were not checked
            # the answer to a wrong password comes when the next try is allowed: the right one works now
            r = await change(PASSWORD)
            self.assertEqual(r.status, 200, await r.text())
        self.assertNotIn("view1", self.client.app["login_fails"])
        self.assertNotIn("view1", self.client.app["login_next"])
        failed = [a for a in self.station.activity_log if a["action"] == "failed own password change"]
        self.assertEqual([a["user"] for a in failed], ["view1", "view1"])
        self.assertEqual((await (await self.client.get("/api/me")).json())["user"], "view1")    # still signed in
        self.assertTrue(self.station.accounts.verify("view1", "a new password 1"))


class SessionStoreTests(unittest.TestCase):
    def test_d13_expired_sign_ins_are_dropped(self):
        """D13: a sign-in idle longer than SESSION_IDLE_S or older than SESSION_MAX_S was removed only when its token
        came again, so that sessions.json only grew. Expired ones are now dropped when the store loads and saves."""
        folder = os.path.abspath(os.path.join(TMP, "d7q6_group3_auth", "sessions"))
        shutil.rmtree(folder, ignore_errors=True)
        os.makedirs(folder)
        path = os.path.join(folder, "sessions.json")
        store = Sessions(path)
        live, idle, old = store.create("view1"), store.create("view1"), store.create("oper1")
        now = time.time()
        store._by_hash[store._key(idle)]["seen"] = now - SESSION_IDLE_S - 60
        store._by_hash[store._key(old)]["created"] = now - SESSION_MAX_S - 60
        store.save()                                                # when it saves
        with open(path, encoding="utf-8") as f:
            kept = json.load(f)["sessions"]
        self.assertEqual(list(kept), [store._key(live)])
        # when it loads: a file with expired sign-ins (as older versions left them), and an entry that is no sign-in
        kept[store._key(idle)] = {"name": "view1", "created": now - 100, "seen": now - SESSION_IDLE_S - 60, "stamp": None}
        kept[store._key(old)] = {"name": "oper1", "created": now - SESSION_MAX_S - 60, "seen": now, "stamp": None}
        kept["not a sign-in"] = {"name": "view1"}
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"sessions": kept}, f)
        again = Sessions(path)
        self.assertEqual(list(again._by_hash), [store._key(live)])
        self.assertEqual((again.user(live), again.user(idle), again.user(old)), ("view1", None, None))
