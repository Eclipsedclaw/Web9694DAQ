"""Accounts of the web page and sign-ins.

Roles, each with the rights of the ones before it:
    viewer    watch everything, open data files, convert to ROOT, run the analysis scripts, check the card links
    operator  and control the DAQ: start and stop runs, edit and save the configuration, change server settings
    admin     and manage the accounts and whether guests may look in
People who are not signed in are guests: viewers, unless the admins turned guests off.

Passwords are kept only as scrypt hashes (hashlib, salted). users.json and sessions.json are readable by
the service account alone. The command line (python -m xiaolab_daq_gui.web user ...) changes the same file
while the server runs; the server reads it again when it changes.
"""

from __future__ import annotations

import base64
import fcntl
import hashlib
import hmac
import json
import os
import re
import secrets
import time
from contextlib import contextmanager
from pathlib import Path

from xiaolab_daq_gui.web.settings import write_atomic

ROLES = ("viewer", "operator", "admin")
NAME = re.compile(r"^[a-z][a-z0-9_.-]{1,31}$")
MIN_PASSWORD = 8
RESERVED = {"guest", "server"}     # names the page uses for people not signed in and itself
SCRYPT = (2 ** 14, 8, 1)            # n, r, p: about 16 MB and 50 ms per check
SESSION_IDLE_S = 7 * 24 * 3600      # a sign-in ends after a week without use
SESSION_MAX_S = 30 * 24 * 3600      # and after 30 days in any case


class AccountError(ValueError):
    """A request about an account that cannot be done (the message says why)."""


def rank(role: str | None) -> int:
    """0 for no access; 1 viewer, 2 operator, 3 admin."""
    return ROLES.index(role) + 1 if role in ROLES else 0


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    n, r, p = SCRYPT
    digest = hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, dklen=32)
    return f"scrypt${n}${r}${p}${_b64(salt)}${_b64(digest)}"


def check_password(password: str, stored: str) -> bool:
    try:
        kind, n, r, p, salt, digest = stored.split("$")
        if kind != "scrypt":
            return False
        got = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p),
                             dklen=len(base64.b64decode(digest)))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(got, base64.b64decode(digest))


_DUMMY_HASH = hash_password(secrets.token_hex(8))      # checked for unknown names, so they take as long


def check_name(name: str) -> str:
    name = (name or "").strip().lower()
    if not NAME.match(name):
        raise AccountError("a user name has 2 to 32 characters: a letter first, then letters, digits, . _ or -")
    if name in RESERVED:
        raise AccountError(f"{name} is kept for people who are not signed in")
    return name


def check_new_password(password: str) -> None:
    if len(password or "") < MIN_PASSWORD:
        raise AccountError(f"a password needs at least {MIN_PASSWORD} characters")


class Accounts:
    """users.json: {name: {role, hash, created, changed, last_login}}."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._users: dict[str, dict] = {}
        self._mtime = None
        self._reload()

    # ---- the file ----
    @contextmanager
    def _locked(self):
        """One writer at a time (the server and the command line), and on the newest contents."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path.parent / (self.path.name + ".lock"), "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self._reload(force=True)
            yield
            write_atomic(self.path, json.dumps({"version": 1, "users": self._users}, indent=2) + "\n")
            self._mtime = self._stamp_of_file()

    def _stamp_of_file(self):
        """What tells a changed users.json: its inode too (every write makes a new file), not only its time, which
        two writes within one tick of the file system share (A11: changes of the command line were missed)."""
        st = self.path.stat()
        return (st.st_ino, st.st_mtime_ns, st.st_size)

    def _reload(self, force: bool = False) -> None:
        try:
            mtime = self._stamp_of_file()
        except OSError:
            self._users, self._mtime = {}, None
            return
        if force or mtime != self._mtime:
            try:
                with open(self.path, encoding="utf-8") as f:
                    data = json.load(f)
                self._users = {k: v for k, v in data.get("users", {}).items() if isinstance(v, dict)}
            except (OSError, ValueError):
                self._users = {}
            self._mtime = mtime

    # ---- reading ----
    def role(self, name: str | None) -> str | None:
        if not name:
            return None
        self._reload()
        user = self._users.get(name)
        return user.get("role") if user and user.get("role") in ROLES else None

    def names(self) -> list[str]:
        self._reload()
        return sorted(self._users)

    def listing(self) -> list[dict]:
        self._reload()
        return [{"name": n, "role": u.get("role"), "created": u.get("created"), "changed": u.get("changed"),
                 "last_login": u.get("last_login")} for n, u in sorted(self._users.items())]

    def stamp(self, name: str | None) -> str | None:
        """A short digest of the account (its creation time and password hash): it changes with a new password and
        when the account is removed and made again, which ends the sign-ins made before (A11)."""
        if not name:
            return None
        self._reload()
        user = self._users.get(name)
        if not user:
            return None
        return hashlib.sha256(f"{user.get('created')}|{user.get('hash')}".encode()).hexdigest()[:16]

    def admins(self) -> list[str]:
        self._reload()
        return [n for n, u in self._users.items() if u.get("role") == "admin"]

    def verify(self, name: str, password: str) -> bool:
        """True if name has this password. Unknown names take as long, so a guess learns nothing."""
        self._reload()
        user = self._users.get((name or "").strip().lower())
        ok = check_password(password or "", user["hash"] if user else _DUMMY_HASH)
        return bool(user) and ok

    # ---- changing ----
    def add(self, name: str, password: str, role: str = "viewer") -> str:
        name = check_name(name)
        check_new_password(password)
        if role not in ROLES:
            raise AccountError(f"the role is one of {', '.join(ROLES)}")
        with self._locked():
            if name in self._users:
                raise AccountError(f"{name} exists already")
            now = time.strftime("%Y-%m-%d %H:%M:%S")
            self._users[name] = {"role": role, "hash": hash_password(password), "created": now, "changed": now}
        return name

    def set_password(self, name: str, password: str) -> None:
        check_new_password(password)
        with self._locked():
            self._get(name)["hash"] = hash_password(password)
            self._users[name]["changed"] = time.strftime("%Y-%m-%d %H:%M:%S")

    def set_role(self, name: str, role: str) -> None:
        if role not in ROLES:
            raise AccountError(f"the role is one of {', '.join(ROLES)}")
        with self._locked():
            user = self._get(name)
            if user.get("role") == "admin" and role != "admin" and len(self.admins()) <= 1:
                raise AccountError("this is the last admin: make another account admin first")
            user["role"] = role
            user["changed"] = time.strftime("%Y-%m-%d %H:%M:%S")

    def remove(self, name: str) -> None:
        with self._locked():
            user = self._get(name)
            if user.get("role") == "admin" and len(self.admins()) <= 1:
                raise AccountError("this is the last admin: make another account admin first")
            del self._users[name]

    def touch_login(self, name: str) -> None:
        with self._locked():
            if name in self._users:
                self._users[name]["last_login"] = time.strftime("%Y-%m-%d %H:%M:%S")

    def _get(self, name: str) -> dict:
        if name not in self._users:
            raise AccountError(f"there is no account {name}")
        return self._users[name]


class Sessions:
    """Sign-ins: a random token per browser (in a cookie). Only a hash of each token is kept, in
    sessions.json, so that a server restart signs nobody out."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._by_hash: dict[str, dict] = {}
        self._dirty_at = 0.0
        try:
            with open(self.path, encoding="utf-8") as f:
                self._by_hash = json.load(f).get("sessions", {})
        # AttributeError: a top level that is no object, e.g. a list (n2: it stopped the server at start)
        except (OSError, ValueError, AttributeError):
            self._by_hash = {}
        if not isinstance(self._by_hash, dict):
            self._by_hash = {}
        self._drop_expired()

    @staticmethod
    def _key(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    @staticmethod
    def _expired(s: dict, now: float) -> bool:
        return now - s["seen"] > SESSION_IDLE_S or now - s["created"] > SESSION_MAX_S

    def _drop_expired(self) -> None:
        """Forget the sign-ins that have expired (D13: they were kept until their token came again, so that
        sessions.json only grew); also entries that are not sign-ins of this server."""
        now = time.time()

        def live(s) -> bool:        # also a text "name" (reader 3, finding 4: an entry without one was kept, and its
            try:                    # token, or another account's password change, then gave a 500)
                return isinstance(s["name"], str) and not self._expired(s, now)
            except (KeyError, TypeError):
                return False
        self._by_hash = {k: s for k, s in self._by_hash.items() if live(s)}

    def create(self, name: str, stamp: str | None = None) -> str:
        token = secrets.token_urlsafe(32)
        now = time.time()
        self._by_hash[self._key(token)] = {"name": name, "created": now, "seen": now, "stamp": stamp}
        self.save()
        return token

    def user(self, token: str | None, stamp=None) -> str | None:
        """The account signed in with this token, or None (also once it has expired, or when stamp(name), the
        account's stamp now, is not the one of the sign-in: a new password or the account made again, A11)."""
        if not token:
            return None
        key, now = self._key(token), time.time()
        s = self._by_hash.get(key)
        if s is None:
            return None
        if self._expired(s, now) or (stamp is not None and s.get("stamp") != stamp(s["name"])):
            del self._by_hash[key]
            self.save()
            return None
        if now - s["seen"] > 60:        # a "last seen" a minute old is good enough; saved now and then
            s["seen"] = now
            if now - self._dirty_at > 600:
                self.save()
        return s["name"]

    def end(self, token: str | None) -> None:
        if token and self._by_hash.pop(self._key(token), None) is not None:
            self.save()

    def end_user(self, name: str, keep: str | None = None, stamp: str | None = None) -> None:
        """Sign this account out everywhere (but in the browser with token keep, which takes the account's new
        stamp, so that it stays signed in after its own new password)."""
        keep_key = self._key(keep) if keep else None
        self._by_hash = {k: s for k, s in self._by_hash.items() if s["name"] != name or k == keep_key}
        if keep_key in self._by_hash and stamp is not None:
            self._by_hash[keep_key]["stamp"] = stamp
        self.save()

    def save(self) -> None:
        self._drop_expired()            # (D13)
        self._dirty_at = time.time()
        write_atomic(self.path, json.dumps({"sessions": self._by_hash}) + "\n")
