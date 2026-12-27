from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from pathlib import Path
from typing import Any

from .settings import DATA_DIR

AUTH_PATH = DATA_DIR / "auth.json"
SECRET_PATH = DATA_DIR / "auth_secret.key"
COOKIE_NAME = "sqx_session"
SESSION_TTL = 30 * 24 * 3600  # 30 days
_ITERATIONS = 240_000


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else None
    except Exception:  # noqa: BLE001
        pass
    return None


def load_auth() -> dict[str, Any] | None:
    data = _read_json(AUTH_PATH)
    if not data or not data.get("username") or not data.get("hash") or not data.get("salt"):
        return None
    return data


def is_enabled() -> bool:
    return load_auth() is not None


def _hash_password(password: str, salt: bytes) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, _ITERATIONS).hex()


def set_credentials(username: str, password: str) -> str:
    username = username.strip()
    if not username:
        raise ValueError("Username cannot be empty.")
    if len(password) < 4:
        raise ValueError("Password must be at least 4 characters.")
    salt = secrets.token_bytes(16)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    AUTH_PATH.write_text(json.dumps({
        "username": username,
        "salt": salt.hex(),
        "hash": _hash_password(password, salt),
    }, indent=2), encoding="utf-8")
    return username


def clear_credentials() -> None:
    try:
        AUTH_PATH.unlink()
    except FileNotFoundError:
        pass


def verify(username: str, password: str) -> bool:
    data = load_auth()
    if not data:
        return False
    actual = _hash_password(password, bytes.fromhex(data["salt"]))
    ok_user = hmac.compare_digest(username.strip(), data["username"])
    ok_pass = hmac.compare_digest(data["hash"], actual)
    return ok_user and ok_pass


def _secret() -> bytes:
    try:
        if SECRET_PATH.exists():
            raw = SECRET_PATH.read_text(encoding="utf-8").strip()
            if raw:
                return bytes.fromhex(raw)
    except Exception:  # noqa: BLE001
        pass
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    key = secrets.token_bytes(32)
    SECRET_PATH.write_text(key.hex(), encoding="utf-8")
    return key


def _fingerprint(data: dict[str, Any]) -> str:
    # The token carries the current username and password hash fingerprint, so
    # changing the password signs every existing session out.
    raw = f"{data['username']}:{data['hash']}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


def _sign(payload: str) -> str:
    return hmac.new(_secret(), payload.encode("utf-8"), hashlib.sha256).hexdigest()


def make_token(username: str) -> str:
    data = load_auth()
    if not data:
        return ""
    body = {
        "u": username,
        "e": int(time.time()) + SESSION_TTL,
        "f": _fingerprint(data),
    }
    payload = base64.urlsafe_b64encode(json.dumps(body).encode("utf-8")).decode("ascii")
    return f"{payload}.{_sign(payload)}"


def check_token(token: str | None) -> str | None:
    """Return the signed-in username for a valid, current session token."""
    if not token or "." not in token:
        return None
    data = load_auth()
    if not data:
        return None
    payload, sig = token.rsplit(".", 1)
    if not hmac.compare_digest(sig, _sign(payload)):
        return None
    try:
        body = json.loads(base64.urlsafe_b64decode(payload.encode("ascii")).decode("utf-8"))
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(body, dict):
        return None
    try:
        exp = int(body.get("e") or 0)
    except (TypeError, ValueError):
        return None
    if exp < time.time():
        return None
    if body.get("f") != _fingerprint(data) or body.get("u") != data["username"]:
        return None
    return str(body["u"])
