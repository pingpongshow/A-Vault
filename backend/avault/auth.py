"""Accounts, sessions and the short-lived pass for the archived-content address."""
import hashlib
import hmac
import secrets
import threading
import time

from fastapi import HTTPException, Request

from . import db

COOKIE = "avault_session"
CONTENT_COOKIE = "avault_content"
SESSION_DAYS = 30
GUEST = {"id": None, "name": "Guest", "role": "guest"}


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    key = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return f"{salt.hex()}${key.hex()}"


def check_password(password: str, stored: str) -> bool:
    salt, key = stored.split("$")
    got = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1)
    return hmac.compare_digest(got.hex(), key)


_DUMMY = hash_password("not a real password")
_fails: dict[str, list[float]] = {}
_fails_lock = threading.Lock()


def login(name: str, password: str, ip: str) -> str:
    now = time.time()
    with _fails_lock:
        recent = [t for t in _fails.get(ip, []) if now - t < 300]
        if recent:
            _fails[ip] = recent
        else:
            _fails.pop(ip, None)
        if len(recent) >= 10:
            raise HTTPException(429, "Too many failed sign-ins. Wait five minutes and try again.")
    user = db.row("SELECT * FROM users WHERE name=?", (name.strip(),))
    if not check_password(password, user["password"] if user else _DUMMY) or not user:
        with _fails_lock:
            _fails.setdefault(ip, []).append(now)
        raise HTTPException(401, "That name and password don't match.")
    return new_session(user["id"])


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def new_session(user_id: int) -> str:
    token = secrets.token_urlsafe(32)
    db.run("DELETE FROM sessions WHERE expires<?", (time.time(),))
    db.run("INSERT INTO sessions VALUES(?,?,?)", (_digest(token), user_id, time.time() + SESSION_DAYS * 86400))
    return token


def end_session(token: str) -> None:
    db.run("DELETE FROM sessions WHERE token=?", (_digest(token),))


def current(request: Request) -> dict | None:
    token = request.cookies.get(COOKIE)
    if token:
        user = db.row("SELECT u.id, u.name, u.role FROM sessions s JOIN users u ON u.id=s.user_id "
                      "WHERE s.token=? AND s.expires>?", (_digest(token), time.time()))
        if user:
            return user
    return dict(GUEST) if db.setting("guest_access") else None


def viewer(request: Request) -> dict:
    """Anyone allowed to read: signed in, or a guest when guests are on."""
    user = current(request)
    if not user:
        raise HTTPException(401, "Sign in to continue.")
    return user


def member(request: Request) -> dict:
    user = viewer(request)
    if user["role"] == "guest":
        raise HTTPException(401, "Sign in to do that.")
    return user


def admin(request: Request) -> dict:
    user = member(request)
    if user["role"] != "admin":
        raise HTTPException(403, "Only an admin can do that.")
    return user


# The content address gets its own cookie that can read archived pages and nothing else.

def sign(purpose: str, seconds: int) -> str:
    expires = str(int(time.time()) + seconds)
    mac = hmac.new(db.setting("secret").encode(), f"{purpose}.{expires}".encode(), hashlib.sha256).hexdigest()
    return f"{expires}.{mac}"


def verify(purpose: str, value: str) -> bool:
    expires, _, mac = value.partition(".")
    if not expires.isdigit() or int(expires) < time.time():
        return False
    good = hmac.new(db.setting("secret").encode(), f"{purpose}.{expires}".encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(good, mac)
