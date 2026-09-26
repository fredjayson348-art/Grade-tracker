"""Authentication, CSRF and abuse protection helpers.

Deliberately small and dependency-free: the app ships as a single Flask
process, so the pieces here are the ones that genuinely need to exist rather
than a full auth framework.
"""

from __future__ import annotations

import hmac
import secrets
import time
from collections import defaultdict, deque
from functools import wraps
from typing import Any, Callable

from flask import abort, jsonify, request, session
from werkzeug.security import check_password_hash, generate_password_hash

#: Cost factor for password hashing. Werkzeug's default (scrypt) is used.
HASH_METHOD = "scrypt"

CSRF_HEADER = "X-CSRF-Token"
CSRF_FIELD = "csrf_token"
SESSION_KEY = "csrf_token"

#: Failed-login budget per (ip, username) pair.
LOGIN_ATTEMPT_LIMIT = 8
LOGIN_ATTEMPT_WINDOW = 300.0

_attempts: dict[str, deque[float]] = defaultdict(deque)


# --------------------------------------------------------------------------- #
# Passwords
# --------------------------------------------------------------------------- #


def hash_password(password: str) -> str:
    return generate_password_hash(password, method=HASH_METHOD)


def verify_password(stored_hash: str, password: str) -> bool:
    try:
        return check_password_hash(stored_hash, password)
    except (ValueError, TypeError):
        return False


def validate_password(password: str) -> str | None:
    """Return an error message for a weak password, or ``None`` when fine."""
    if len(password) < 8:
        return "Password must be at least 8 characters."
    if len(password) > 256:
        return "Password must be 256 characters or fewer."
    if password.strip() == "":
        return "Password cannot be only whitespace."
    if password.casefold() in {"password", "12345678", "qwertyui", "letmein1"}:
        return "That password is too common -- pick something less predictable."
    return None


def validate_username(username: str) -> str | None:
    """Return an error message for an unacceptable username, or ``None``."""
    cleaned = (username or "").strip()
    if not cleaned:
        return "Username is required."
    if not 3 <= len(cleaned) <= 32:
        return "Username must be between 3 and 32 characters."
    if not all(char.isalnum() or char in "._-" for char in cleaned):
        return "Use letters, numbers, dots, dashes and underscores only."
    return None


# --------------------------------------------------------------------------- #
# CSRF
# --------------------------------------------------------------------------- #


def csrf_token() -> str:
    """Return (creating if needed) the session's CSRF token."""
    token = session.get(SESSION_KEY)
    if not token:
        token = secrets.token_urlsafe(32)
        session[SESSION_KEY] = token
    return token


def verify_csrf() -> None:
    """Abort with 400 unless the request carries the session's CSRF token."""
    expected = session.get(SESSION_KEY)
    if not expected:
        return  # nothing to protect: the session predates the token
    sent = request.headers.get(CSRF_HEADER) or ""
    if not sent and request.is_json:
        body = request.get_json(silent=True) or {}
        sent = str(body.get(CSRF_FIELD, ""))
    if not sent or not hmac.compare_digest(str(sent), str(expected)):
        abort(400, description="Invalid or missing CSRF token. Reload the page and retry.")


# --------------------------------------------------------------------------- #
# Rate limiting
# --------------------------------------------------------------------------- #


def _bucket(key: str) -> deque[float]:
    now = time.monotonic()
    bucket = _attempts[key]
    while bucket and now - bucket[0] > LOGIN_ATTEMPT_WINDOW:
        bucket.popleft()
    return bucket


def client_fingerprint() -> str:
    return (request.headers.get("X-Forwarded-For", "").split(",")[0] or request.remote_addr or "?").strip()


def login_locked_out(username: str) -> bool:
    """True when this (ip, username) pair has exhausted its attempt budget."""
    return len(_bucket(f"{client_fingerprint()}::{username}".casefold())) >= LOGIN_ATTEMPT_LIMIT


def record_login_failure(username: str) -> None:
    _bucket(f"{client_fingerprint()}::{username}".casefold()).append(time.monotonic())


def clear_login_failures(username: str) -> None:
    _attempts.pop(f"{client_fingerprint()}::{username}".casefold(), None)


# --------------------------------------------------------------------------- #
# Decorators
# --------------------------------------------------------------------------- #


def wants_json() -> bool:
    return request.path.startswith("/api/") or request.accept_mimetypes.best == "application/json"


def login_required(view: Callable[..., Any]) -> Callable[..., Any]:
    """Redirect browsers to the login page; answer API clients with 401 JSON."""

    @wraps(view)
    def wrapped(*args: Any, **kwargs: Any):
        if session.get("user_id"):
            return view(*args, **kwargs)
        if wants_json():
            return jsonify({"error": "Login required."}), 401
        return _redirect_to_login()

    return wrapped


def _redirect_to_login():
    from flask import redirect, url_for

    return redirect(url_for("login_page", next=request.full_path if request.query_string else request.path))


def csrf_protect(view: Callable[..., Any]) -> Callable[..., Any]:
    @wraps(view)
    def wrapped(*args: Any, **kwargs: Any):
        verify_csrf()
        return view(*args, **kwargs)

    return wrapped
