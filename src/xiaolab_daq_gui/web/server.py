"""The web layer: the page, the JSON interface, the live events, and who may do what.

The server listens on its computer's localhost only; users reach it through ssh -L port forwarding (or VS Code's).
Every request passes guard(): the address must be a local name (no DNS rebinding), the user is found from
the sign-in cookie (HttpOnly, SameSite=Strict), and a change must come from the page itself (a custom
header, and no foreign Origin). Each action then needs its role: see accounts.py.
"""

from __future__ import annotations

import asyncio
import contextvars
import functools
import json
import math
import mimetypes
import os
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit

from aiohttp import WSCloseCode, WSMsgType, web

from xiaolab_daq_gui import __version__
from xiaolab_daq_gui.core.daqconfig import CHANNELS, ConfigError
from xiaolab_daq_gui.core.rawstream import StreamError
from xiaolab_daq_gui.core.rootfile import RootFormatError
from xiaolab_daq_gui.web.accounts import NAME, SESSION_MAX_S, AccountError, rank
from xiaolab_daq_gui.web.converter import ConvertError
from xiaolab_daq_gui.web.files import EXPORT_MAX_EVENTS, FileAccessError, browse
from xiaolab_daq_gui.web.runs import NoteChanged, NotConfirmed, RunError
from xiaolab_daq_gui.web.station import Station
from xiaolab_daq_gui.web.tools import ToolError, user_folder

STATIC = Path(__file__).parent / "static"
COOKIE = "xiaolab_session"
LOCAL_NAMES = {"localhost", "127.0.0.1", "::1"}
OPEN_PATHS = {"/api/me", "/api/login"}          # reachable when guests are off and nobody is signed in
EXPORT_STALL_S = 30             # a text export whose download does not move this long is ended
EXPORT_MAX_S = 3600             # and one that takes longer than this in all, so that a slow reader does not keep the one
                                # export slot for hours (D14); the largest export (EXPORT_MAX_SAMPLES, at most 6 bytes
                                # each: 120 MB) reaches it only below 33 kB/s, far slower than an ssh tunnel carries
LOGIN_WAIT_MAX_S = 30           # a wrong password: the next try of that name waits 0.5 s, 1 s, 2 s, ... up to this
LOGIN_CHECKS = 2                # password checks at once (scrypt: 16 MB and 50 ms each)
LOGIN_NAMES_KEPT = 5000         # names with failed tries remembered at most
VIEWER_THREADS = 4              # threads for the heavy requests of the file views, apart (D8) ...
LIVE_THREADS = 2                # ... and of the live views, apart from those too (D8-3)
LIVE_MAX = 32                   # open pages (live connections) of viewers and guests at most (D8) ...
LIVE_PER_NAME = 8               # ... of one signed-in viewer's name
LIVE_PER_GUESTS = 16            # ... of the guests of one address (through ssh -L all come from one, D8-2)
LIVE_REFUSED = {"name": "this name has {most} pages open (live connections), the most allowed: close one first",
                "guests": "guests have {most} pages open (live connections), the most allowed: close one first",
                "all": "{most} pages are open on this server (live connections), the most allowed: close one first"}
SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
                               "script-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'",
    "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-cache"}

# errors of the station and what the page gets for them
ERRORS = [(PermissionError, 403), (FileNotFoundError, 404), (RunError, 409), (ConvertError, 409),
          (ConfigError, 400), (AccountError, 400), (ToolError, 400), (StreamError, 400), (RootFormatError, 400),
          (ValueError, 400), (OSError, 500)]


class ExportTooLong(Exception):
    """A text export that took longer than EXPORT_MAX_S (D14)."""


def fail(status: int, message: str) -> web.Response:
    return web.json_response({"error": message}, status=status)


def host_name(host: str) -> str:
    if host.startswith("["):
        return host[1:].split("]", 1)[0]
    return host.rsplit(":", 1)[0] if host.count(":") == 1 else host


def foreign(request: web.Request) -> bool:
    """Whether the browser says this request comes from another site or page (D17: reads, GET and HEAD, had no
    such check; changes have their own below): Sec-Fetch-Site cross-site, or same-site (another program on this
    computer, on another port, is the same site), or an Origin of another host. Requests without these headers
    (scripts, curl) and the page's own (same-origin, or none: an address typed or a bookmark) pass."""
    if request.headers.get("Sec-Fetch-Site", "").lower() in ("cross-site", "same-site"):
        return True
    return other_origin(request)


def other_origin(request: web.Request) -> bool:
    """Whether the request has an Origin of another host. One that cannot be read counts as another (reader 3,
    finding 5: urlsplit's ValueError, e.g. for "http://[::1", gave a bare 500 instead of 403)."""
    origin = request.headers.get("Origin")
    if not origin:
        return False
    try:
        return urlsplit(origin).netloc != request.host
    except ValueError:
        return True


@web.middleware
async def guard(request: web.Request, handler):
    if host_name(request.host or "") not in LOCAL_NAMES:
        return fail(403, "open the page as http://localhost:PORT (through ssh -L)")
    if request.path.startswith("/api/") and foreign(request):
        return fail(403, "the XIAOLAB DAQ interface answers its own page only")
    st: Station = request.app["station"]
    token = request.cookies.get(COOKIE)
    name = st.sessions.user(token, st.accounts.stamp)
    role = st.accounts.role(name)
    if role is None:
        name = None
    request["user"], request["token"] = name, token if name else None
    request["role"] = role or ("viewer" if st.settings.guests else None)
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        if request.headers.get("X-XIAOLAB") != "1" or other_origin(request):
            return fail(403, "changes are accepted from the XIAOLAB DAQ page only")
    if request["role"] is None and request.path.startswith("/api/") and request.path not in OPEN_PATHS:
        return fail(401, "sign in first: this server lets no guests in")
    return await handler(request)


async def security_headers(request, response) -> None:
    for key, value in SECURITY_HEADERS.items():
        response.headers.setdefault(key, value)


def api(level: str = "viewer"):
    """A JSON handler that needs a role (viewer, operator or admin); station errors become JSON errors."""
    def wrap(handler):
        @functools.wraps(handler)
        async def run(request: web.Request):
            if rank(request["role"]) < rank(level):
                if request["user"] is None:
                    return fail(401, f"sign in as {'an' if level[0] in 'aeio' else 'a'} {level} to do this")
                return fail(403, f"this needs the role {level}; you are {request['role']}")
            try:
                result = await handler(request)
            except web.HTTPException:
                raise
            except tuple(e for e, _ in ERRORS) as err:
                status = next(code for e, code in ERRORS if isinstance(err, e))
                return fail(status, str(err) or type(err).__name__)
            return result if isinstance(result, web.StreamResponse) else web.json_response(result)
        return run
    return wrap


async def body(request: web.Request) -> dict:
    try:
        data = await request.json()
    except (ValueError, RecursionError, LookupError):   # RecursionError: nested too deeply (S1); LookupError: a
                                                        # charset Python does not know (D11), was a bare 500
        raise ValueError("the request is not JSON")
    if not isinstance(data, dict):
        raise ValueError("the request is not a JSON object")
    return data


def me(request: web.Request) -> dict:
    st: Station = request.app["station"]
    r = rank(request["role"])
    return {"user": request["user"], "role": request["role"], "guests": st.settings.guests, "version": __version__,
            "can": {"view": r >= 1, "control": r >= 2, "admin": r >= 3},
            "no_accounts": not st.accounts.names()}


def whole(data: dict, key: str, default=None, lo=None, hi=None) -> int:
    """data[key] as a whole number from a JSON body (absent: default); anything else is a 400 (S6)."""
    value = data.get(key, default)
    # Infinity (JSON allows it): int() raised OverflowError, a bare 500 (D10); isfinite only for a float: an int of
    # 309 to 4300 digits overflowed in it, a bare 500 too (S3)
    if isinstance(value, bool) or not isinstance(value, (int, float)) \
            or isinstance(value, float) and (not math.isfinite(value) or value != int(value)):
        raise ValueError(f"{key} must be a whole number")
    value = int(value)
    if lo is not None and value < lo or hi is not None and value > hi:
        raise ValueError(f"{key} must be from {lo} to {hi}")
    return value


def text(data: dict, key: str, default: str = "") -> str:
    """data[key] as text from a JSON body (absent: default); anything else is a 400 (S2)."""
    value = data.get(key, default)
    if value is None:
        return default
    if not isinstance(value, str):
        raise ValueError(f"{key} must be text")
    return value


def int_query(request: web.Request, key: str, default=None, lo=None, hi=None):
    raw = request.query.get(key)
    if raw in (None, ""):
        return default
    value = int(raw)
    if lo is not None and value < lo or hi is not None and value > hi:
        raise ValueError(f"{key} must be from {lo} to {hi}")
    return value


def channels_query(request: web.Request) -> list[int] | None:
    """The channels a plot asks for ("0,2,5"; "" for none), in order and once each; None (all) when not given."""
    raw = request.query.get("channels")
    if raw is None:
        return None
    out = []
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        c = int(part)
        if not 0 <= c < CHANNELS:
            raise ValueError(f"channels must be from 0 to {CHANNELS - 1}")
        if c not in out:
            out.append(c)
    return out


MAX_TRACES = 16


def traces_query(request: web.Request) -> list[tuple[int, int]]:
    """The channels of the combined plot: "brdID:channel" pairs ("1:0,2:3"), each once, at most 16."""
    out = []
    for part in (request.query.get("traces") or "").split(","):
        part = part.strip()
        if not part:
            continue
        b, sep, c = part.partition(":")
        if not sep:
            raise ValueError("traces are brdID:channel pairs, e.g. 1:0,2:3")
        b, c = int(b), int(c)
        if not 0 <= b <= 999 or not 0 <= c < CHANNELS:
            raise ValueError(f"traces: brdID 0 to 999 and channel 0 to {CHANNELS - 1}")
        if (b, c) not in out:
            out.append((b, c))
    if len(out) > MAX_TRACES:
        raise ValueError(f"at most {MAX_TRACES} traces")
    return out


def float_query(request: web.Request, key: str, default=None):
    raw = request.query.get(key)
    if raw in (None, ""):
        return default
    value = float(raw)
    if not math.isfinite(value):
        raise ValueError(f"{key} must be a finite number")
    return value


def combined_query(request: web.Request) -> dict:
    """The rest of a combined plot request: the time window (ns), points, y unit, time 0 and the matching window."""
    yunit = request.query.get("y", "mv")
    align = request.query.get("align", "trigger")
    if yunit not in ("mv", "adc", "raw") or align not in ("trigger", "timestamp"):
        raise ValueError("y is mv, adc or raw; align is trigger or timestamp")
    window_ns = int_query(request, "window", 1000, 4, 10 ** 9)
    return {"t_lo": float_query(request, "t0"), "t_hi": float_query(request, "t1"),
            "bins": int_query(request, "bins", 800, 16, 4000), "yunit": yunit, "align": align,
            "window": max(1, window_ns // 2)}


def span_query(request: web.Request) -> tuple[int, int] | None:
    """The range to measure, m0 <= sample < m1, if the page asks for one."""
    m0, m1 = int_query(request, "m0", None, 0), int_query(request, "m1", None, 0)
    if m0 is None or m1 is None:
        return None
    if m1 <= m0:
        raise ValueError("m1 must be larger than m0")
    return m0, m1


# ---- the page ----
async def page(request: web.Request) -> web.Response:
    html = request.app["index"]
    return web.Response(text=html, content_type="text/html")


# ---- accounts ----
async def get_me(request):
    """Who the page belongs to: also for nobody signed in on a server without guests (the sign-in form); and why a
    live connection of it would be refused now (live_refused: the page asks after one failed, D8-1)."""
    return web.json_response({**me(request), "live_refused": live_refusal(request)})


async def password_try(request: web.Request, name: str, password: str, change: bool = False):
    """Check the password of a name under its limit: True or False, or the 429 answer when a try of this name is not
    allowed yet. Sign-ins and the present password of a password change (change=True; D7: it had no limit, and each
    check takes 16 MB, as many at once as were sent) count together, as tries of the name."""
    # One password check of a name at a time, and after a wrong password the next try of that name is allowed only
    # after a wait that grows (0.5 s, 1 s, 2 s, ... 30 s): guesses, parallel ones too, cannot pass that limit (A4).
    # A try before then is refused at once, never held: held tries let anyone on the computer keep a name locked
    # out, the right password too (2.3, D6); now the right password signs in at the first try after the wait.
    app, st = request.app, request.app["station"]
    fails, next_try, checking = app["login_fails"], app["login_next"], app["login_checking"]
    wait = next_try.get(name, 0.0) - time.monotonic()
    if name in checking or wait > 0:
        return fail(429, f"too many tries of this name: try again in {max(1, math.ceil(wait))} s")
    count = fails.get(name, 0) + 1                  # wrong passwords in a row, if this one is wrong too
    delay = min(LOGIN_WAIT_MAX_S, 0.5 * 2 ** min(count - 1, 8))
    checking.add(name)
    try:
        async with app["login_checks"]:
            ok = await asyncio.to_thread(st.accounts.verify, name, password)
    finally:
        checking.discard(name)
    if not ok:
        if len(fails) > LOGIN_NAMES_KEPT:
            fails.clear()
        if len(next_try) > LOGIN_NAMES_KEPT:        # the names whose wait is over
            now = time.monotonic()
            for k in [k for k, t in next_try.items() if t <= now]:
                del next_try[k]
        fails[name] = count
        next_try[name] = time.monotonic() + delay
        if change:
            st.activity(name, "failed own password change", "the present password was not right")
        else:
            st.activity(None, "failed sign-in", name)
        await asyncio.sleep(delay)                  # the answer comes when the next try is allowed
        return False
    fails.pop(name, None)
    next_try.pop(name, None)
    return True


async def login(request: web.Request) -> web.Response:
    st: Station = request.app["station"]
    try:
        data = await body(request)
    except ValueError as err:
        return fail(400, str(err))
    name, password = data.get("name", ""), data.get("password", "")
    if not isinstance(name, str) or not isinstance(password, str) or len(password) > 1024:
        return fail(400, "name and password are text")
    name = name.strip().lower()
    if not NAME.match(name):            # not a name an account can have: not remembered, not logged (A3: every
        await asyncio.sleep(0.5)        # name, up to 4 MB, was kept in memory and in the activity log)
        return fail(401, "wrong user name or password")
    ok = await password_try(request, name, password)
    if isinstance(ok, web.Response):
        return ok
    if not ok:
        return fail(401, "wrong user name or password")
    token = st.sessions.create(name, st.accounts.stamp(name))
    st.accounts.touch_login(name)
    st.activity(name, "signed in")
    response = web.json_response({"user": name, "role": st.accounts.role(name)})
    response.set_cookie(COOKIE, token, httponly=True, samesite="Strict", path="/", max_age=SESSION_MAX_S)
    return response


async def logout(request: web.Request) -> web.Response:
    st: Station = request.app["station"]
    if request["user"]:
        st.activity(request["user"], "signed out")
    token = request.cookies.get(COOKIE)
    st.sessions.end(token)
    if token:           # its live connections too: they went on getting everything after the sign-out (D15)
        st.drop_clients(lambda c: c.token == token)
    response = web.json_response({"ok": True})
    response.del_cookie(COOKIE, path="/")
    return response


@api("viewer")
async def change_password(request):
    st: Station = request.app["station"]
    if not request["user"]:
        return fail(401, "sign in first")                   # not signed in: 401, as everywhere (S7)
    data = await body(request)
    ok = await password_try(request, request["user"], str(data.get("old", "")), change=True)   # the limit of sign-ins (D7)
    if isinstance(ok, web.Response):
        return ok
    if not ok:
        raise PermissionError("the present password is not right")
    await asyncio.to_thread(st.accounts.set_password, request["user"], str(data.get("new", "")))
    st.sessions.end_user(request["user"], keep=request["token"], stamp=st.accounts.stamp(request["user"]))
    # and the live connections of the sign-ins it ended, not of this one (D15)
    st.drop_clients(lambda c: c.user == request["user"] and c.token != request["token"])
    st.activity(request["user"], "changed own password")
    return {"ok": True}


@api("admin")
async def list_users(request):
    return {"users": request.app["station"].accounts.listing()}


@api("admin")
async def add_user(request):
    st: Station = request.app["station"]
    data = await body(request)
    name = await asyncio.to_thread(st.accounts.add, str(data.get("name", "")), str(data.get("password", "")),
                                   str(data.get("role", "viewer")))
    st.activity(request["user"], "added an account", f"{name} ({data.get('role', 'viewer')})")
    return {"users": st.accounts.listing()}


@api("admin")
async def change_user(request):
    st: Station = request.app["station"]
    name, data = request.match_info["name"], await body(request)
    if st.accounts.role(name) is None:
        raise FileNotFoundError(f"there is no account {name}")
    if "role" in data:
        st.accounts.set_role(name, str(data["role"]))
        st.activity(request["user"], "changed a role", f"{name}: {data['role']}")
        st.drop_clients(lambda c: c.user == name)
    if data.get("password"):
        await asyncio.to_thread(st.accounts.set_password, name, str(data["password"]))
        st.sessions.end_user(name, keep=request["token"] if name == request["user"] else None,
                             stamp=st.accounts.stamp(name))
        # an admin's own new password: the other sign-ins' live connections too, not this one's (D15)
        st.drop_clients(lambda c: c.user == name and (name != request["user"] or c.token != request["token"]))
        st.activity(request["user"], "set a new password", name)
    return {"users": st.accounts.listing()}


@api("admin")
async def remove_user(request):
    st: Station = request.app["station"]
    name = request.match_info["name"]
    st.accounts.remove(name)
    st.sessions.end_user(name)
    st.drop_clients(lambda c: c.user == name)
    st.activity(request["user"], "removed an account", name)
    return {"users": st.accounts.listing()}


@api("admin")
async def activity(request):
    st: Station = request.app["station"]
    limit = int_query(request, "limit", 200, 1, 500)
    return {"activity": list(st.activity_log)[-limit:][::-1]}


# ---- state and live events ----
@api("viewer")
async def state(request):
    return {"me": me(request), **request.app["station"].state()}


def live_key(request: web.Request) -> tuple:
    return ("name", request["user"]) if request["user"] else ("guest", request.remote)


def live_refusal(request: web.Request) -> dict | None:
    """Why a new live connection (a page) of this request would be refused now, or None (D8): at most LIVE_PER_NAME
    pages of a signed-in viewer's name, LIVE_PER_GUESTS of the guests of one address, and LIVE_MAX of these in all.
    Operators and admins are never refused, and not counted, so that one can always open a page with Stop (D8-1)."""
    if request["role"] is None or rank(request["role"]) >= rank("operator"):
        return None
    live, most = request.app["live"], LIVE_PER_NAME if request["user"] else LIVE_PER_GUESTS
    if live[live_key(request)] >= most:
        return {"kind": "name" if request["user"] else "guests", "most": most}
    if sum(live.values()) >= LIVE_MAX:
        return {"kind": "all", "most": LIVE_MAX}
    return None


@api("viewer")
async def events(request: web.Request):
    st: Station = request.app["station"]
    if other_origin(request):
        raise PermissionError("the live events are for the XIAOLAB DAQ page only")
    # the pages of viewers and guests have limits (D8: none), counted from here, so that connections still being made
    # count too; operators' and admins' pages are not counted (D8-1)
    refused = live_refusal(request)
    if refused:
        return fail(429, LIVE_REFUSED[refused["kind"]].format(**refused))
    live, who, counted = request.app["live"], live_key(request), rank(request["role"]) < rank("operator")
    if counted:
        live[who] += 1
    ws = web.WebSocketResponse(heartbeat=25, max_msg_size=1 << 16)
    client = sender = None

    async def pump():
        await ws.send_json({"type": "hello", "me": me(request), "state": st.state()})
        while True:
            message = await client.queue.get()
            if client.closing:                  # its rights changed: it connects again, and is checked again
                await ws.close(code=WSCloseCode.POLICY_VIOLATION, message=b"sign in again")
                return
            if client.overflow:                 # it fell behind: the whole state again
                client.overflow = False
                while not client.queue.empty():
                    client.queue.get_nowait()
                await ws.send_json({"type": "hello", "me": me(request), "state": st.state()})
                continue
            await ws.send_json(message)

    try:
        await ws.prepare(request)
        request.app["sockets"].add(ws)          # closed when the server stops (I2)
        client = st.add_client(request["user"], request["role"], request["token"])
        sender = asyncio.create_task(pump())
        async for msg in ws:
            if msg.type == WSMsgType.ERROR:
                break
    finally:
        if sender is not None:
            sender.cancel()
        if client is not None:
            st.remove_client(client)
        request.app["sockets"].discard(ws)
        if counted:
            live[who] -= 1
            if live[who] <= 0:
                del live[who]
    return ws


# ---- the run ----
@api("operator")
async def run_preview(request):
    """The Start question; config_version: the version of the configuration it shows, sent back with Start (1.15)."""
    st: Station = request.app["station"]
    return {**st.runs.preview(), "config_version": st.cfg_version}


def no_data_ok(data: dict) -> bool:
    """Whether the page asked if a start that keeps no data ("Write the .dat file" off) is meant (K1)."""
    ok = data.get("display_only_ok", False)
    if not isinstance(ok, bool):
        raise ValueError("display_only_ok is true or false")
    return ok


def ask_no_data(err: NotConfirmed) -> web.Response:
    """409 that tells the page to ask about a start that keeps no data, then to send it again (K1)."""
    return web.json_response({"error": str(err), "ask": "display_only"}, status=409)


@api("operator")
async def run_start(request):
    st: Station = request.app["station"]
    data = await body(request) if request.can_read_body else {}
    refused = conflict(st, data)        # the settings changed since the Start question showed them (1.15, C4)
    if refused is not None:
        return refused
    note = data.get("note")
    try:
        return {"run_dir": st.runs.start(request["user"], note if isinstance(note, str) else None,
                                         display_only_ok=no_data_ok(data))}
    except NotConfirmed as err:
        return ask_no_data(err)


@api("operator")
async def run_note_edit(request):
    """The note of the run going, edited on the Run page (D1Q11); the next runs' note stays as it is. run_dir and base:
    the run the edit is for and the note it started from (the page sends both, 1.10); a run or a note that changed
    meanwhile is a 409 saying which ("changed": "run" or "note"), and nothing is saved."""
    data = await body(request)
    if not isinstance(data.get("note"), str):
        raise ValueError("note must be text")
    run_dir, base = data.get("run_dir"), data.get("base")
    if not (run_dir is None or isinstance(run_dir, str)) or not (base is None or isinstance(base, str)):
        raise ValueError("run_dir and base must be text")
    try:
        return {"note": request.app["station"].runs.edit_note(request["user"], data["note"], run_dir, base)}
    except NoteChanged as err:
        return web.json_response({"error": str(err), "changed": err.what}, status=409)


@api("operator")
async def run_stop(request):
    """Stop: the run going, and a run sequence too (else it would start its next run)."""
    st: Station = request.app["station"]
    if st.sequence.running():
        st.sequence.stop(request["user"], now=True)
    else:
        st.runs.stop(request["user"])
    return {"ok": True}


@api("operator")
async def run_kill(request):
    request.app["station"].runs.kill(request["user"])
    return {"ok": True}


# ---- run sequences ----
@api("operator")
async def sequence_plan(request):
    """The runs a sequence would take (Show the runs), with the time they take and the disk space."""
    st: Station = request.app["station"]
    spec = st.sequence.clean(await body(request))
    labels, cfgs, parts = st.sequence.plan(spec)
    p = st.runs.preview(cfgs[0])
    need = sum(cfg.bytes_per_trigger() * 1.3 * cfg.global_config.daqruntime for cfg in cfgs) \
        if cfgs[0].global_config.trigmode == 3 else None
    return {"runs": labels, "steps": parts, "count": len(labels), "total_s": len(labels) * spec["duration_s"],
            "warnings": p["warnings"], "others": p["others"], "busy": p["busy"], "simulator": p["simulator"],
            "free_bytes": p["free_bytes"], "need_bytes": need, "raw_folder": p["raw_folder"]}


@api("operator")
async def sequence_start(request):
    st: Station = request.app["station"]
    data = await body(request)
    refused = conflict(st, data)        # the settings changed since the window of the sequence opened (1.15, C4)
    if refused is not None:
        return refused
    try:
        return {"sequence": st.sequence.start(request["user"], data, display_only_ok=no_data_ok(data))}
    except NotConfirmed as err:
        return ask_no_data(err)


@api("operator")
async def sequence_stop(request):
    """Stop after this run (now: true stops the run going too)."""
    st: Station = request.app["station"]
    data = await body(request) if request.can_read_body else {}
    now = data.get("now", False)
    if not isinstance(now, bool):
        raise ValueError("now is true or false")
    st.sequence.stop(request["user"], now=now)
    return {"sequence": st.sequence.view()}


@api("viewer")
async def links_check(request):
    st: Station = request.app["station"]
    if not st.links.running:
        task = asyncio.create_task(st.links.check(request["user"]))
        request.app["background"].add(task)
        task.add_done_callback(request.app["background"].discard)     # (L24: they were kept for ever)
    return {"ok": True}


# ---- configuration and settings ----
@api("viewer")
async def get_config(request):
    return request.app["station"].config_payload()


def conflict(st: Station, data: dict) -> web.Response | None:
    """An edit that started from an older version of the configuration than the server's now (someone else changed
    it meanwhile): 409 with the configuration as it is now, so that the page can put its own changes onto it.
    Without "base" an edit is taken as it comes (scripts)."""
    base = data.get("base")
    if base is None:
        return None
    if isinstance(base, bool) or not isinstance(base, int):
        raise ValueError("base is the version number of the configuration the edit started from")
    if base != st.cfg_version:
        return web.json_response({"error": "the configuration was changed by someone else meanwhile", "conflict": True,
                                  "current": st.config_payload()}, status=409)
    return None


@api("operator")
async def put_note(request):
    st: Station = request.app["station"]
    data = await body(request)
    if not isinstance(data.get("note"), str):
        raise ValueError("note must be text")
    refused = conflict(st, data)
    if refused is not None:
        return refused
    st.set_note(data["note"], request["user"])
    return st.config_payload()


@api("operator")
async def put_config(request):
    st: Station = request.app["station"]
    data = await body(request)
    if st.runs.active is not None and data.get("strict_idle"):
        raise RunError("a run is going")
    if not isinstance(data.get("config"), dict):
        raise ValueError("config must be a configuration (a JSON object)")
    refused = conflict(st, data)
    if refused is not None:
        return refused
    st.set_config(data["config"], request["user"])
    return st.config_payload()


@api("operator")
async def config_save(request):
    st: Station = request.app["station"]
    data = await body(request)
    return {"path": st.save_config(text(data, "path").strip() or None, request["user"]), **st.config_payload()}


@api("operator")
async def config_target(request):
    """Whether Save may write the configuration into ?path= (the file loaded by default): {ok, why} (v1.0.38)."""
    st: Station = request.app["station"]
    return await asyncio.to_thread(st.save_check, request.query.get("path", "").strip() or None)


@api("operator")
async def config_open(request):
    st: Station = request.app["station"]
    data = await body(request)
    path = text(data, "path").strip()
    if not path:
        raise ValueError("give the configuration file to open")
    st.open_config(path, request["user"])
    return st.config_payload()


@api("operator")
async def config_reload(request):
    st: Station = request.app["station"]
    if not st.cfg_path:
        raise ConfigError("the configuration was not read from a file")
    st.open_config(st.cfg_path, request["user"])
    return st.config_payload()


@api("viewer")
async def get_settings(request):
    return request.app["station"].settings_payload()


@api("operator")
async def put_settings(request):
    st: Station = request.app["station"]
    data = await body(request)
    changes = data.get("changes") or {}
    if not isinstance(changes, dict):
        raise ValueError("changes must be an object of settings and their values")     # (S4)
    st.update_settings(changes, request["user"], rank(request["role"]) >= 3)
    return st.settings_payload()


# ---- the operators' chooser: configuration files, programs, folders anywhere the service can read ----
@api("operator")
async def browse_folder(request):
    st: Station = request.app["station"]
    places = st.browse_places()
    start = request.query.get("dir") or (os.path.dirname(os.path.abspath(st.cfg_path)) if st.cfg_path else "~")
    listing = await asyncio.to_thread(browse, start, request.query.get("hidden") == "1")
    return {"places": [{"label": a, "path": b} for a, b in places], **listing}


# ---- data files ----
async def viewer_work(request: web.Request, fn, *args):
    """fn(*args) in the viewers' own threads (D8): the heavy requests of the file and live views ran in the pool of
    asyncio.to_thread, as many at once as were sent, with the run's own work (the data files it follows, its
    records), which could then wait behind them. The live views (/api/live/) have LIVE_THREADS of their own, the file
    views VIEWER_THREADS: a big .dat file takes 15 s and more to open the first time and all requests of a file wait
    for it, so that file views could take every thread and stop the live plots for everybody (D8-3)."""
    pool = request.app["live_pool" if request.path.startswith("/api/live/") else "viewer_pool"]
    return await asyncio.get_running_loop().run_in_executor(
        pool, functools.partial(contextvars.copy_context().run, fn, *args))


@api("viewer")
async def files_list(request):
    st: Station = request.app["station"]
    folder = request.query.get("dir") or (st.data_roots()[0][1] if st.data_roots() else "")
    return {"roots": [{"label": a, "path": b} for a, b in st.data_roots()],
            **await asyncio.to_thread(st.files.listing, folder)}


@api("viewer")
async def files_info(request):
    st: Station = request.app["station"]
    return await viewer_work(request, st.files.info, request.query.get("path", ""), st.cfg)


@api("viewer")
async def files_waveforms(request):
    st: Station = request.app["station"]
    q = request.query
    args = (q.get("path", ""), st.cfg, int_query(request, "board", 1, 0, 999), int_query(request, "trigger", 0, 0),
            int_query(request, "x0", 0, 0), int_query(request, "x1", None, 0), int_query(request, "bins", 800, 16, 4000),
            span_query(request), channels_query(request), int_query(request, "full", 0, 0, 1) == 1)
    if not args[-1]:
        return await viewer_work(request, st.files.waveforms, *args)
    # every sample: its JSON is made in the same thread, not in the server's event loop (D9, like L20 for live)
    text = await viewer_work(request, lambda: json.dumps(st.files.waveforms(*args)))
    return web.Response(text=text, content_type="application/json")


@api("viewer")
async def files_overview(request):
    st: Station = request.app["station"]
    return await viewer_work(request, st.files.overview, request.query.get("path", ""), st.cfg)


@api("viewer")
async def files_timestamps(request):
    """The Timestamps tool: one page of a file's waveforms in time order."""
    st: Station = request.app["station"]
    at = request.query.get("at")
    if at not in (None, ""):
        at = float(at)
        if not math.isfinite(at) or at < 0:
            raise ValueError("at must be a time in seconds, 0 or more")
    else:
        at = None
    return await viewer_work(request, st.files.timestamps, request.query.get("path", ""), st.cfg,
                             int_query(request, "board", None, 0, 999), int_query(request, "channel", None, 0, 7),
                             int_query(request, "page", 0, 0), int_query(request, "size", 100, 10, 1000), at)


@api("viewer")
async def live_waveforms(request):
    st: Station = request.app["station"]
    args = (int_query(request, "board", 1, 0, 999), int_query(request, "x0", 0, 0), int_query(request, "x1", None, 0),
            int_query(request, "bins", 800, 16, 4000), int_query(request, "since", None), span_query(request),
            channels_query(request), int_query(request, "full", 0, 0, 1) == 1)
    agg = request.query.get("agg", "")
    if agg:                         # the newest second: means, FFT, histograms of its records (v1.0.39)
        if agg not in ("mean", "fft", "hist"):
            raise ValueError("agg must be mean, fft or hist")
        n = int_query(request, "n", 1, 1, 64)
        if args[4] is not None and args[4] == st.runs.live_seq:
            return {"same": True, "seq": st.runs.live_seq}
        snap = st.runs.live_snapshot(args[0], args[6])
        # their samples are read from the data files and worked out in a thread, not in the event loop
        text = await viewer_work(request, lambda: json.dumps(st.runs.live_aggregate(
            snap, args[0], args[6], agg, n, args[1], args[2], args[3], args[5], args[7])))
        return web.Response(text=text, content_type="application/json")
    await st.runs.refresh_tail()    # the newest records, from the end of the data file (v1.0.42)
    if not args[-1]:
        return st.runs.live_waveforms(*args)
    # every sample of 8 channels: 1.5 MB of JSON, made in a thread, not in the server's event loop (L20)
    text = await viewer_work(request, lambda: json.dumps(st.runs.live_waveforms(*args)))
    return web.Response(text=text, content_type="application/json")


@api("viewer")
async def files_combined(request):
    """The combined plot of a file: channels of several boards, waveform k of the first and the nearest of the others."""
    st: Station = request.app["station"]
    traces, q = traces_query(request), combined_query(request)
    return await viewer_work(request, st.files.combined, request.query.get("path", ""), st.cfg,
                             int_query(request, "event", 0, 0), traces, q["t_lo"], q["t_hi"], q["bins"], q["yunit"],
                             q["align"], q["window"])


@api("viewer")
async def live_combined(request):
    """The combined plot of the run going (else the last run), from one moment. full=1 (the page's Pause, E2): the
    event with every sample, the one whose reference record has the time tag ref (none: the newest), as the other
    full=1 answers to every viewer (guests too); at most MAX_TRACES traces of MAX_FULL samples (1 048 576 whole
    numbers, under 7.5 MB of JSON)."""
    st: Station = request.app["station"]
    full = int_query(request, "full", 0, 0, 1) == 1
    since = int_query(request, "since", None)
    if not full and since is not None and since == st.runs.live_seq:
        return {"same": True, "seq": st.runs.live_seq}
    traces, q = traces_query(request), combined_query(request)
    want = int_query(request, "ref", None, 0, (1 << 64) - 1) if full else None
    t_lo, t_hi = (None, None) if full else (q["t_lo"], q["t_hi"])             # full: the whole records
    snap = st.runs.combined_snapshot(traces)

    def work():
        # full: every sample; its JSON is made here too, in the viewers' threads, not in the server's event loop (as
        # the files' full=1, D9)
        out = st.runs.live_combined(snap, traces, t_lo, t_hi, q["bins"], q["yunit"], q["align"], q["window"], full, want)
        return json.dumps(out) if full else out
    out = await viewer_work(request, work)
    return web.Response(text=out, content_type="application/json") if full else out


@api("viewer")
async def files_close(request):
    """Close file of the Run page: the files it opened leave the server's cache (at most 64 a request)."""
    st: Station = request.app["station"]
    data = await body(request)
    paths = data.get("paths")
    if not isinstance(paths, list) or len(paths) > 64 or not all(isinstance(p, str) for p in paths):
        raise ValueError("paths must be a list of at most 64 file paths")
    return {"closed": st.files.close_paths(paths)}


# ---- ROOT and tools ----
@api("viewer")
async def root_convert(request):
    st: Station = request.app["station"]
    data = await body(request)
    dat = st.files.check(str(data.get("path", "")))
    workdir = os.path.join(user_folder(st.settings.runs_folder(), request["user"]), "convert")
    st.converter.request(dat, workdir, st.settings.raw2root, request["user"] or "guest")
    st.activity(request["user"], "asked for a ROOT conversion", dat)
    return st.converter.status()


@api("viewer")
async def root_build(request):
    """Every card per trigger: NAME_events.root of a .dat file (core/eventbuild.py), in the converter's queue."""
    st: Station = request.app["station"]
    data = await body(request)
    dat = st.files.check(str(data.get("path", "")))
    window = data.get("window_ns", st.settings.event_window_ns)
    if isinstance(window, bool) or not isinstance(window, (int, float)) or not 2 <= window <= 1_000_000:
        raise ValueError("window_ns must be a number from 2 to 1000000")

    # the configuration the file was taken with: its start mode decides whether the cards' time tags compare
    config = await asyncio.to_thread(st.files.config_file_of, dat) if dat.lower().endswith(".dat") else None
    workdir = os.path.join(user_folder(st.settings.runs_folder(), request["user"]), "convert")
    out = st.converter.request_build(dat, workdir, float(window), config, request["user"] or "guest")
    st.activity(request["user"], "asked for the events of a file", out)
    return {**st.converter.status(), "out": out}


@api("viewer")
async def files_events_text(request):
    """Events of a data file as a text file (every card per trigger), sent while it is made, one export at a time."""
    st: Station = request.app["station"]
    path = request.query.get("path", "")
    first, count = int_query(request, "first", 0, 0), int_query(request, "count", 10, 1, EXPORT_MAX_EVENTS)
    window = float_query(request, "window", float(st.settings.event_window_ns))
    if not 2 <= window <= 1_000_000:
        raise ValueError("window must be from 2 to 1000000 ns")
    board = int_query(request, "board", None, 0, 999)
    lock: asyncio.Lock = request.app["export_lock"]
    if lock.locked():
        return fail(409, "another text export is being made: try again when it is done")
    # in the viewers' own threads (reader 3, finding 2): in asyncio.to_thread's pool, which also follows the run, about
    # 28 checks at once of a big file still being opened (no export lock for them) made the run's work wait 3.9 s
    if request.query.get("check") == "1":       # the page asks first: what it would get, or why not
        export = await viewer_work(request, st.files.events_text, path, st.cfg, first, count, window, board)
        export.close()
        return {"name": export.name, "events": len(export.events), "total": export.total, "per_card": export.per_card}
    async with lock:
        export = await viewer_work(request, st.files.events_text, path, st.cfg, first, count, window, board)
        try:
            response = web.StreamResponse(headers={"Content-Type": "text/plain; charset=utf-8",
                                                   "Content-Disposition": f'attachment; filename="{export.name}"'})
            await response.prepare(request)
            chunks = export.chunks()
            deadline, sent = time.monotonic() + EXPORT_MAX_S, False
            try:
                while True:
                    text = await asyncio.to_thread(next, chunks, None)
                    if text is None:
                        break
                    if sent and time.monotonic() > deadline:      # a slow reader: the slot is free again (D14)
                        raise ExportTooLong(f"it took longer than {EXPORT_MAX_S / 60:g} min, the time limit of one "
                                            "export (ask for fewer events at a time)")
                    # a download that does not move for EXPORT_STALL_S (a paused browser, a stalled tunnel) is ended,
                    # so that it does not keep the export for itself (A8: every other export got 409 meanwhile)
                    await asyncio.wait_for(response.write(text.encode("utf-8")), EXPORT_STALL_S)
                    sent = True
                await response.write_eof()
            except asyncio.TimeoutError:            # the client stopped reading: the connection is ended
                if request.transport is not None:
                    request.transport.close()
            except (ConnectionResetError, StreamError, RootFormatError, OSError, ExportTooLong) as err:
                try:                                # sent in part: end it there (in EXPORT_STALL_S at most, D14)
                    await asyncio.wait_for(response.write(f"\n# the export ended here: {err}\n".encode("utf-8")),
                                           EXPORT_STALL_S)
                except asyncio.TimeoutError:
                    if request.transport is not None:
                        request.transport.close()
                except (ConnectionResetError, RuntimeError, OSError):
                    pass
            return response
        finally:
            export.close()


@api("operator")
async def root_cancel(request):
    st: Station = request.app["station"]
    st.converter.cancel()
    st.activity(request["user"], "stopped the ROOT conversion")
    return st.converter.status()


@api("viewer")
async def tools_run(request):
    st: Station = request.app["station"]
    data = await body(request)
    root = st.files.check(text(data, "path"))
    return st.tools.submit(text(data, "kind"), root, request["user"], whole(data, "board", 1, 0, 999),
                           whole(data, "channel", 0, 0, 7), text(data, "triggers", "short"))


@api("viewer")
async def tools_cancel(request):
    st: Station = request.app["station"]
    data = await body(request)
    st.tools.cancel(whole(data, "id", 0, 0), request["user"], rank(request["role"]) >= 2)
    return {"jobs": st.tools.listing()}


@api("viewer")
async def tools_jobs(request):
    return {"jobs": request.app["station"].tools.listing()}


@api("viewer")
async def tools_job(request):
    st: Station = request.app["station"]
    job = st.tools.jobs.get(int_query(request, "id", 0))
    if job is None:
        raise FileNotFoundError("no such job")
    return st.tools.view(job, with_output=True)


@api("viewer")
async def tools_outputs(request):
    st: Station = request.app["station"]
    return await asyncio.to_thread(st.tools.outputs, request["user"])        # walks a folder: not in the loop (A24)


@api("viewer")
async def tools_output(request):
    st: Station = request.app["station"]
    path = st.tools.output_path(request["user"], request.query.get("path", ""))
    kind = mimetypes.guess_type(path)[0] or "application/octet-stream"
    if kind == "text/html":
        kind = "text/plain"
    disposition = "attachment" if request.query.get("download") else "inline"
    return web.FileResponse(path, headers={"Content-Type": kind,
                                           "Content-Disposition": f'{disposition}; filename="{os.path.basename(path)}"'})


# ---- the application ----
def create_app(station: Station | None = None) -> web.Application:
    app = web.Application(middlewares=[guard], client_max_size=4 << 20)
    app["station"] = station or Station()
    app["login_fails"] = {}                     # name -> wrong passwords in a row
    app["login_next"] = {}                      # name -> when its next try is allowed (time.monotonic())
    app["login_checking"] = set()               # names whose password is being checked
    app["login_checks"] = asyncio.Semaphore(LOGIN_CHECKS)
    app["background"] = set()
    app["export_lock"] = asyncio.Lock()         # one text export at a time
    app["sockets"] = set()                      # the pages' live connections
    app["live"] = Counter()                     # live_key() -> its counted live connections (D8)
    app["viewer_pool"] = ThreadPoolExecutor(VIEWER_THREADS, thread_name_prefix="viewer")   # viewer_work() (D8)
    app["live_pool"] = ThreadPoolExecutor(LIVE_THREADS, thread_name_prefix="live")         # its live views (D8-3)
    app["index"] = (STATIC / "index.html").read_text(encoding="utf-8").replace("{{version}}", __version__)
    app.on_response_prepare.append(security_headers)
    r = app.router
    r.add_get("/", page)
    r.add_static("/static/", STATIC, append_version=False)
    r.add_get("/api/me", get_me)
    r.add_post("/api/login", login)
    r.add_post("/api/logout", logout)
    r.add_post("/api/password", change_password)
    r.add_get("/api/users", list_users)
    r.add_post("/api/users", add_user)
    r.add_put("/api/users/{name}", change_user)
    r.add_delete("/api/users/{name}", remove_user)
    r.add_get("/api/activity", activity)
    r.add_get("/api/state", state)
    r.add_get("/api/events", events)
    r.add_get("/api/run/preview", run_preview)
    r.add_post("/api/run/start", run_start)
    r.add_post("/api/run/stop", run_stop)
    r.add_post("/api/run/kill", run_kill)
    r.add_put("/api/run/note", run_note_edit)
    r.add_post("/api/sequence/plan", sequence_plan)
    r.add_post("/api/sequence/start", sequence_start)
    r.add_post("/api/sequence/stop", sequence_stop)
    r.add_post("/api/links/check", links_check)
    r.add_get("/api/config", get_config)
    r.add_put("/api/config", put_config)
    r.add_put("/api/note", put_note)
    r.add_post("/api/config/save", config_save)
    r.add_post("/api/config/open", config_open)
    r.add_post("/api/config/reload", config_reload)
    r.add_get("/api/config/target", config_target)
    r.add_get("/api/settings", get_settings)
    r.add_put("/api/settings", put_settings)
    r.add_get("/api/browse", browse_folder)
    r.add_get("/api/files/list", files_list)
    r.add_get("/api/files/info", files_info)
    r.add_get("/api/files/waveforms", files_waveforms)
    r.add_get("/api/files/overview", files_overview)
    r.add_get("/api/files/timestamps", files_timestamps)
    r.add_post("/api/files/close", files_close)
    r.add_get("/api/files/combined", files_combined)
    r.add_get("/api/live/combined", live_combined)
    r.add_get("/api/live/waveforms", live_waveforms)
    r.add_post("/api/root/convert", root_convert)
    r.add_post("/api/root/cancel", root_cancel)
    r.add_post("/api/root/build", root_build)
    r.add_get("/api/files/events_text", files_events_text)
    r.add_post("/api/tools/run", tools_run)
    r.add_post("/api/tools/cancel", tools_cancel)
    r.add_get("/api/tools/jobs", tools_jobs)
    r.add_get("/api/tools/job", tools_job)
    r.add_get("/api/tools/outputs", tools_outputs)
    r.add_get("/api/tools/output", tools_output)

    async def startup(app):
        await app["station"].start()

    async def cleanup(app):
        for task in app["background"]:
            task.cancel()
        for pool in (app["viewer_pool"], app["live_pool"]):              # the work still waiting is dropped (D8)
            pool.shutdown(wait=False, cancel_futures=True)
        await app["station"].stop()

    async def shutdown(app):
        """The server stops: the pages' live connections are closed now, so that they show the connection lost
        and connect again (they used to stay open for the shutdown time, I2)."""
        for ws in list(app["sockets"]):
            await ws.close(code=WSCloseCode.GOING_AWAY, message=b"the server stops")

    app.on_startup.append(startup)
    app.on_shutdown.append(shutdown)
    app.on_cleanup.append(cleanup)
    return app
