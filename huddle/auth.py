"""Passwords (scrypt) and the session secret."""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
import threading
import time

from . import db

# Checked against when the username doesn't exist, so a failed login takes the
# same time either way and doesn't reveal which usernames are taken.
_DUMMY_HASH = None


def hash_password(pw: str) -> str:
    salt = os.urandom(16)
    h = hashlib.scrypt(pw.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
    return "scrypt$" + base64.b64encode(salt).decode() + "$" + base64.b64encode(h).decode()


def check_password(pw: str, stored: str | None) -> bool:
    global _DUMMY_HASH
    if not stored or not stored.startswith("scrypt$"):
        if _DUMMY_HASH is None:
            _DUMMY_HASH = hash_password(secrets.token_hex(16))
        check_password(pw, _DUMMY_HASH)
        return False
    _, salt, h = stored.split("$")
    got = hashlib.scrypt(pw.encode(), salt=base64.b64decode(salt), n=2 ** 14, r=8, p=1, dklen=32)
    return hmac.compare_digest(got, base64.b64decode(h))


def secret_key() -> str:
    env = os.environ.get("SECRET_KEY")
    if env:
        return env
    path = db.DATA_DIR / "secret.key"
    if path.exists():
        return path.read_text().strip()
    db.DATA_DIR.mkdir(parents=True, exist_ok=True)
    key = secrets.token_urlsafe(48)
    path.write_text(key)
    os.chmod(path, 0o600)
    return key


# ---------------------------------------------------------------- login throttle
# Slows down password guessing: after MAX_FAILS failed logins for one username,
# or from one address, further attempts are refused until the window passes.
MAX_FAILS = 10
WINDOW = 15 * 60
_fails: dict[str, list[float]] = {}
_fails_lock = threading.Lock()


def _recent(key: str, now: float) -> list[float]:
    hits = [t for t in _fails.get(key, []) if now - t < WINDOW]
    if hits:
        _fails[key] = hits
    else:
        _fails.pop(key, None)
    return hits


def login_blocked(username: str, ip: str) -> bool:
    now = time.monotonic()
    with _fails_lock:
        return any(len(_recent(k, now)) >= MAX_FAILS for k in ("u:" + username.lower(), "ip:" + ip))


def record_failure(username: str, ip: str) -> None:
    now = time.monotonic()
    with _fails_lock:
        if len(_fails) > 10000:  # don't let junk usernames grow memory forever
            for k in list(_fails):
                _recent(k, now)
        for k in ("u:" + username.lower(), "ip:" + ip):
            _fails.setdefault(k, []).append(now)


def clear_failures(username: str) -> None:
    with _fails_lock:
        _fails.pop("u:" + username.lower(), None)


def safe_next(url: str) -> str:
    """Only allow redirects to a path on this site (not //host or /\\host)."""
    if url.startswith("/") and not url.startswith("//") and "\\" not in url:
        return url
    return "/"
