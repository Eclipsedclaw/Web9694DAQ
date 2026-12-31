"""The fixes of sign-in and request limits from group 3 of the full check of v1.0.41 (report 261230_web9694daq_check,
section 3b; the user's card D7Q6, 2026-12-30: fix all), each test failing on the code before its fix. The IDs are the
reviewers' findings (D: the server). None was open to anyone in this installation (the page is reached only through
ssh -L on localhost): they are hardening, and normal use behaves as before."""

import asyncio
import json
import os
import shutil
import threading
import time
import unittest
from unittest import mock

import aiohttp
from aiohttp import WSCloseCode
from aiohttp.test_utils import TestClient

from xiaolab_daq_gui.web import server
from xiaolab_daq_gui.web.accounts import SESSION_IDLE_S, SESSION_MAX_S, Sessions
from tests.test_d7q6_page import PAGE_STUBS, PageScriptCase
from tests.test_web import CHANGE, PASSWORD, STATIC, TMP, WebTestCase, write_dat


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

    def test_n2_sessions_file_that_is_no_object(self):
        """n2: a sessions.json whose top level is not an object (a list) stopped the server at start (AttributeError of
        json.load(f).get); it is now read as no sign-ins, and written anew at the next save."""
        folder = os.path.abspath(os.path.join(TMP, "d7q6_group3_auth", "sessions_list"))
        shutil.rmtree(folder, ignore_errors=True)
        os.makedirs(folder)
        path = os.path.join(folder, "sessions.json")
        for text in ("[1, 2]\n", "3\n", '"x"\n', '{"sessions": [1]}\n'):
            with self.subTest(text):
                with open(path, "w", encoding="utf-8") as f:
                    f.write(text)
                store = Sessions(path)
                self.assertEqual(store._by_hash, {})
                token = store.create("view1")
                self.assertEqual(Sessions(path).user(token), "view1")

    def test_reader3_entry_without_a_name(self):
        """Reader 3, finding 4: an entry with "seen" and "created" but no "name" (or one that is no text) was kept; a
        request with its token, and another account's password change (end_user), then gave a 500 (KeyError). It is
        now dropped when the store loads; the other sign-ins stay."""
        folder = os.path.abspath(os.path.join(TMP, "d7q6_group3_auth", "sessions_noname"))
        shutil.rmtree(folder, ignore_errors=True)
        os.makedirs(folder)
        path = os.path.join(folder, "sessions.json")
        store = Sessions(path)
        good, now = store.create("view1"), time.time()
        bad = {store._key(f"token {k}"): {**extra, "created": now, "seen": now, "stamp": None}
               for k, extra in enumerate(({}, {"name": None}, {"name": 7}))}
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"sessions": {**store._by_hash, **bad}}, f)
        again = Sessions(path)
        self.assertEqual(list(again._by_hash), [store._key(good)])
        self.assertEqual([again.user(f"token {k}") for k in range(3)], [None] * 3)
        again.end_user("oper1")                                     # another account's password change
        self.assertEqual(again.user(good), "view1")


class LiveConnectionEndTests(WebTestCase):
    """D15: sign-out and a password change ended sign-ins, but not their pages' open live connections (the WebSocket
    of /api/events), which went on getting everything. Those are now closed as for a changed role ("sign in again":
    the page connects again and is checked again); the browser that made the change keeps its connection."""

    async def browser(self, name=None, client=None):
        """A browser on this server (another one unless client is given), signed in as name (None: a guest), with
        its live connection open."""
        if client is None:
            client = TestClient(self.client.server)
            self.addAsyncCleanup(client.close)
        if name:
            await self.login(name, client=client)
        ws = await client.ws_connect("/api/events")
        self.assertEqual((await ws.receive_json())["type"], "hello")
        return client, ws

    async def closed(self, ws):
        """(code, reason) of the server's closing of a live connection (its other messages are skipped)."""
        async def close_frame():
            while True:
                msg = await ws.receive()
                if msg.type == aiohttp.WSMsgType.CLOSE:
                    return msg.data, msg.extra
                if msg.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.CLOSING, aiohttp.WSMsgType.ERROR):
                    return msg.type
        return await asyncio.wait_for(close_frame(), 10)

    async def settled(self, n):
        """Until the server has n live connections, none of them being closed."""
        async def done():
            return len(self.station.clients) == n and not any(c.closing for c in self.station.clients)
        await self.wait(done, 10, f"{n} open live connections")

    async def test_d15_sign_out_closes_its_live_connections(self):
        _, mine = await self.browser("view1", self.client)
        _, theirs = await self.browser("view1")                     # the same name in another browser
        _, guest = await self.browser()
        r = await self.client.post("/api/logout", headers=CHANGE)
        self.assertEqual(r.status, 200)
        self.assertEqual(await self.closed(mine), (WSCloseCode.POLICY_VIOLATION, "sign in again"))
        await self.settled(2)
        self.assertFalse(theirs.closed or guest.closed)

    async def test_d15_password_change_closes_the_other_sign_ins(self):
        _, mine = await self.browser("view1", self.client)
        other, theirs = await self.browser("view1")
        _, someone = await self.browser("oper1")
        r = await self.client.post("/api/password", json={"old": PASSWORD, "new": "a new password 1"}, headers=CHANGE)
        self.assertEqual(r.status, 200, await r.text())
        self.assertEqual(await self.closed(theirs), (WSCloseCode.POLICY_VIOLATION, "sign in again"))
        await self.settled(2)
        self.assertFalse(mine.closed or someone.closed)
        self.assertIsNone((await (await other.get("/api/me")).json())["user"])      # signed out there (A11)
        self.assertEqual((await (await self.client.get("/api/me")).json())["user"], "view1")
        # an admin's own new password, set on the Users page: the same
        await mine.close()
        await self.settled(1)                                       # someone's
        _, mine = await self.browser("admin1", self.client)
        _, theirs = await self.browser("admin1")
        r = await self.client.put("/api/users/admin1", json={"password": "a new password 2"}, headers=CHANGE)
        self.assertEqual(r.status, 200, await r.text())
        self.assertEqual(await self.closed(theirs), (WSCloseCode.POLICY_VIOLATION, "sign in again"))
        await self.settled(2)               # this browser's (now admin1) and someone's
        self.assertFalse(mine.closed or someone.closed)


class CrossSiteTests(WebTestCase):
    async def test_d17_reads_from_other_pages_refused(self):
        """D17: GET and HEAD of /api/ had no cross-site check (only changes had one), so that another site's page, or
        another program's on this computer (another port is the same site), could have the browser read them with
        its sign-in. Now a request the browser marks cross-site or same-site, or with an Origin of another host, is
        refused; the page's own requests (same-origin), an address typed (none), and scripts or curl (no such
        header) pass as before."""
        await self.login("view1")
        own = str(self.client.make_url("/").origin())
        for headers, status in (({"Sec-Fetch-Site": "cross-site"}, 403), ({"Sec-Fetch-Site": "same-site"}, 403),
                                ({"Origin": "http://evil.example"}, 403), ({"Origin": "http://localhost:8790"}, 403),
                                ({"Origin": "null"}, 403), ({"Origin": "http://[::1"}, 403),    # reader 3: was 500
                                ({"Sec-Fetch-Site": "same-origin"}, 200), ({"Sec-Fetch-Site": "none"}, 200),
                                ({"Sec-Fetch-Site": "same-origin", "Origin": own}, 200), ({}, 200)):
            for method in ("GET", "HEAD"):
                r = await self.client.request(method, "/api/state", headers=headers)
                self.assertEqual(r.status, status, (method, headers))
        r = await self.client.get("/api/me", headers={"Sec-Fetch-Site": "cross-site"})
        self.assertEqual((r.status, (await r.json())["error"]),
                         (403, "the XIAOLAB DAQ interface answers its own page only"))
        r = await self.client.get("/", headers={"Sec-Fetch-Site": "cross-site"})     # the page itself: not refused
        self.assertEqual(r.status, 200)


class ExportTimeLimitTests(WebTestCase):
    async def test_d14_export_time_limit(self):
        """D14: a text export kept the one export slot as long as its download moved at all (EXPORT_STALL_S ends only
        one that stops), so that a slow reader could keep it for hours. An export now ends after EXPORT_MAX_S in
        all, with the line "# the export ended here: ...", and the next one can start."""
        await self.login("view1")
        dat = os.path.join(self.root, "data", "run00093.dat")
        write_dat(dat, [(10010, 1000 + 100_000 * k, 0) for k in range(6)])
        q = {"path": dat, "first": "0", "count": "6", "window": "200"}
        info = await (await self.client.get("/api/files/events_text", params={**q, "check": "1"})).json()
        self.assertGreater(info["events"], 1)
        full = await (await self.client.get("/api/files/events_text", params=q)).text()
        self.assertEqual(full.count("Event number:"), info["events"])
        self.assertNotIn("the export ended here", full)
        with mock.patch.object(server, "EXPORT_MAX_S", 0):         # the limit passed after the first part
            r = await self.client.get("/api/files/events_text", params=q)
            self.assertEqual(r.status, 200)
            text = await r.text()
        self.assertTrue(text.startswith("# XIAOLAB DAQ"), text[:80])
        self.assertEqual(text.count("Event number:"), 0)
        self.assertTrue(text.endswith("\n# the export ended here: it took longer than 0 min, the time limit of one "
                                      "export (ask for fewer events at a time)\n"), text[-200:])
        self.assertFalse(self.client.app["export_lock"].locked())
        r = await self.client.get("/api/files/events_text", params=q)                  # the slot is free again
        self.assertEqual(r.status, 200)
        self.assertEqual(await r.text(), full)


class ViewerLimitTests(WebTestCase):
    """D8: the heavy requests of the file and live views ran in the pool of asyncio.to_thread, as many at once as were
    sent, with the run's own work, which could wait behind them; and open live connections had no limit."""

    async def test_d8_viewer_threads(self):
        """The viewers' heavy work runs in their own threads, VIEWER_THREADS at once; the others wait their turn, and
        the pool of asyncio.to_thread (the run's work) stays free meanwhile. The pool ends with the server."""
        await self.login("view1")
        dat = os.path.join(self.root, "data", "run00094.dat")
        write_dat(dat, [(10010 + c, 5000, 0) for c in range(8)])
        real, inside, go = self.station.files.info, [], threading.Event()

        def info(*args):
            inside.append(threading.current_thread().name)
            go.wait(20)
            return real(*args)
        with mock.patch.object(self.station.files, "info", info):
            asks = [asyncio.ensure_future(self.client.get("/api/files/info", params={"path": dat})) for _ in range(6)]
            try:
                async def busy():
                    return len(inside) >= server.VIEWER_THREADS
                await self.wait(busy, 10, "the viewers' threads at work")
                await asyncio.sleep(0.3)
                self.assertEqual(len(inside), server.VIEWER_THREADS)            # the others wait for a thread
                self.assertEqual(await asyncio.wait_for(asyncio.to_thread(lambda: "free"), 5), "free")
            finally:
                go.set()
            answers = await asyncio.gather(*asks)
        self.assertEqual([a.status for a in answers], [200] * 6)
        self.assertEqual((await answers[0].json())["waveforms"], 8)
        self.assertEqual(len(inside), 6)
        self.assertTrue(all(name.startswith("viewer") for name in inside), inside)
        pools = [self.client.app["viewer_pool"], self.client.app["live_pool"]]
        await self.client.close()                                               # the server stops
        for pool in pools:                                                      # its pools are shut down
            with self.assertRaises(RuntimeError):
                pool.submit(print)

    async def test_d8_3_live_views_answered_while_file_views_hang(self):
        """D8-3: the live views shared the file views' threads; a big .dat file takes 15 s and more to open the first
        time and all requests of a file wait for it, so that two people on the Tools page could stop the Combined,
        average and full live plots for everybody. The live views (/api/live/) now have LIVE_THREADS of their own."""
        dat = os.path.join(self.root, "data", "run00095.dat")
        write_dat(dat, [(10010 + c, 5000, 0) for c in range(8)])
        real_info, real_live = self.station.files.info, self.station.runs.live_combined
        hung, live, go = [], [], threading.Event()

        def info(*args):
            hung.append(threading.current_thread().name)
            go.wait(20)
            return real_info(*args)

        def live_combined(*args):
            live.append(threading.current_thread().name)
            return real_live(*args)
        with mock.patch.object(self.station.files, "info", info), \
                mock.patch.object(self.station.runs, "live_combined", live_combined):
            asks = [asyncio.ensure_future(self.client.get("/api/files/info", params={"path": dat}))
                    for _ in range(server.VIEWER_THREADS + 1)]
            try:
                async def all_taken():
                    return len(hung) >= server.VIEWER_THREADS
                await self.wait(all_taken, 10, "the file views' threads all at work")
                r = await asyncio.wait_for(self.client.get("/api/live/combined", params={"traces": "1:0,2:1"}), 10)
                self.assertEqual(r.status, 200, await r.text())
                self.assertEqual(len(hung), server.VIEWER_THREADS)             # the file views still hang
            finally:
                go.set()
            self.assertEqual([a.status for a in await asyncio.gather(*asks)], [200] * (server.VIEWER_THREADS + 1))
        self.assertEqual(len(live), 1)
        self.assertTrue(live[0].startswith("live"), live)
        self.assertTrue(all(name.startswith("viewer") for name in hung), hung)

    async def browser(self, name=None):
        """Another browser on this server, signed in as name (None: a guest)."""
        client = TestClient(self.client.server)
        self.addAsyncCleanup(client.close)
        if name:
            await self.login(name, client=client)
        return client

    async def connected(self, client):
        ws = await client.ws_connect("/api/events")
        self.assertEqual((await ws.receive_json())["type"], "hello")
        return ws

    async def refused(self, client, reason, kind, most):
        """The live connection of client is refused (429) with the reason, also as a plain request, and /api/me says
        why (live_refused, for the page: D8-1)."""
        with self.assertRaises(aiohttp.WSServerHandshakeError) as caught:
            await client.ws_connect("/api/events")
        self.assertEqual(caught.exception.status, 429)
        r = await client.get("/api/events")
        self.assertEqual(r.status, 429)
        self.assertIn(reason, (await r.json())["error"])
        self.assertEqual((await (await client.get("/api/me")).json())["live_refused"], {"kind": kind, "most": most})

    async def test_d8_live_connection_cap(self):
        """At most LIVE_PER_NAME pages of a signed-in viewer's name, LIVE_PER_GUESTS of the guests of one address (all
        guests come through the ssh tunnel), and LIVE_MAX of these in all: more are refused (429) with the reason;
        a closed page frees its place."""
        self.station.accounts.add("view2", PASSWORD, "viewer")
        await self.login("view1")
        guest, view2 = await self.browser(), await self.browser("view2")
        with mock.patch.object(server, "LIVE_MAX", 4), mock.patch.object(server, "LIVE_PER_NAME", 2), \
                mock.patch.object(server, "LIVE_PER_GUESTS", 2):
            mine = [await self.connected(self.client) for _ in range(2)]
            await self.refused(self.client, "this name has 2 pages open", "name", 2)
            guests = [await self.connected(guest) for _ in range(2)]
            await self.refused(guest, "guests have 2 pages open", "guests", 2)
            await self.refused(view2, "4 pages are open on this server", "all", 4)
            await mine[0].close()

            async def freed():
                return sum(self.client.app["live"].values()) == 3
            await self.wait(freed, 10, "the place of a closed page")
            self.assertIsNone((await (await view2.get("/api/me")).json())["live_refused"])
            await self.connected(view2)
        self.assertEqual(len(self.station.clients), 4)
        self.assertFalse(any(w.closed for w in mine[1:] + guests))

    async def test_d8_1_operators_always_get_in(self):
        """D8-1: a refused page showed nothing (the page starts at the first message of its live connection), so that
        an operator could not stop a run from a new page. Operators and admins are now never refused, and not
        counted: here the guests' pages fill LIVE_MAX. D8-2: guests have 16 pages of one address, not 8."""
        oper, admin, viewer = await self.browser("oper1"), await self.browser("admin1"), await self.browser("view1")
        with mock.patch.object(server, "LIVE_MAX", 16):
            guests = [await self.connected(self.client) for _ in range(16)]
            await self.refused(self.client, "guests have 16 pages open", "guests", 16)
            await self.refused(viewer, "16 pages are open on this server", "all", 16)
            for client in (oper, admin):
                self.assertIsNone((await (await client.get("/api/me")).json())["live_refused"])
                for _ in range(2):
                    await self.connected(client)
            self.assertEqual(sum(self.client.app["live"].values()), 16)          # theirs are not counted
        self.assertEqual(len(self.station.clients), 20)
        self.assertFalse(any(w.closed for w in guests))


class RefusedPageTests(PageScriptCase):
    def test_d8_1_page_says_why(self):
        """D8-1: a page whose live connection was refused (too many pages open) stayed at its start picture for ever,
        with no word. It now asks /api/me, which says why (live_refused), shows that in the start picture (with Sign in
        for a guest) and once as a toast, in English or Chinese, goes on trying, and starts when it gets in."""
        with open(STATIC / "i18n" / "zh.json", encoding="utf-8") as f:
            zh = json.load(f)
        text = ("This page cannot connect: guests already have {n} pages open, the most allowed. Close one of them or "
                "sign in, and this page connects by itself.")
        for lang in ("en", "zh"):
            with self.subTest(lang):
                out = self.run_page("""
                    import { ME, STATE, done, fastTimers, reply, seen, send, sleep, sockets } from "./browser.js";
                    if (LANG === "zh") localStorage.setItem("xiaolab.lang", "zh");
                    fastTimers(20);                                     // the waits between tries, shortened
                    let why = { kind: "guests", most: 16 };
                    globalThis.answer = (url) => url.startsWith("/static/i18n/zh.json") ? reply(200, ZH)
                      : url.startsWith("/api/me") ? reply(200, { ...ME, live_refused: why }) : reply(404, { error: "not here" });
                    await import("./js/app.js");
                    async function nth(n) {
                      for (let i = 0; i < 300 && sockets.length < n; i++) await sleep(10);
                      return sockets[n - 1];
                    }
                    (await nth(1)).onclose();               // refused: the browser says only that it closed
                    const second = await nth(2);
                    const main = document.getElementById("main");
                    const shown = main.textContent;
                    second.onclose();                       // refused again: the same reason, no second toast
                    const third = await nth(3);
                    why = null;
                    third.readyState = 1;
                    send(third, { type: "hello", me: ME, state: STATE });
                    await sleep(100);
                    done({ shown, toasts: seen.toasts, made: seen.made, after: main.textContent, errors: seen.errors });
                """.replace("LANG", json.dumps(lang)).replace("ZH", json.dumps(zh, ensure_ascii=False)), PAGE_STUBS)
                want = (zh[text] if lang == "zh" else text).replace("{n}", "16")
                self.assertIn(want, out["shown"])
                self.assertIn(zh["Sign in"] if lang == "zh" else "Sign in", out["shown"])
                self.assertEqual(out["toasts"], [want])
                self.assertEqual((out["made"], out["errors"]), (["run"], []))       # started when it got in
                self.assertNotIn(want, out["after"])


class PasswordTimeOutTests(PageScriptCase):
    def test_n1_sign_in_waits_longer_than_the_server(self):
        """n1: the sign-in and the password change gave up after TIME_OUT_MS (30 s), and the server answers a wrong
        password when the next try is allowed, up to LOGIN_WAIT_MAX_S (30 s) later: from the 7th wrong password in a
        row the page said "the server did not answer in time" instead of "wrong password". These two now wait 40 s."""
        out = self.run_page("""
            import { done, reply } from "./browser.js";
            const waits = [], real = globalThis.setTimeout;
            globalThis.setTimeout = (fn, ms, ...args) => { waits.push(ms); return real(fn, ms, ...args); };
            globalThis.answer = () => reply(401, { error: "wrong user name or password" });
            const { get, post } = await import("./js/api.js");
            for (const ask of [() => post("/api/login", {}), () => post("/api/password", {}), () => get("/api/state")]) {
              try { await ask(); } catch (err) { /* refused: only its time limit counts here */ }
            }
            done({ waits });
        """)
        self.assertEqual(out["waits"], [40000, 40000, 30000])
        self.assertGreater(out["waits"][0] / 1000, server.LOGIN_WAIT_MAX_S + 5)     # the server's longest wait, and more
