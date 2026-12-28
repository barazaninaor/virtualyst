"""Login, in the same way as in Nalpha."""
from __future__ import annotations

import time
from collections import defaultdict, deque
from datetime import UTC, datetime, timedelta
from hashlib import sha256

import bcrypt
import jwt
from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select

from virtualyst.config import secret_key
from virtualyst.db import database, users

ALGORITHM = "HS256"
LIFETIME = timedelta(days=30)  # longer than in Nalpha: the money is virtual and no broker is connected
MAX_FAILURES, WINDOW_SECONDS = 5, 900
MAX_FAILURES_ANY_ADDRESS = 50  # the client address can be forged, so the username has its own limit
_DUMMY_HASH = bcrypt.hashpw(b"unused", bcrypt.gensalt()).decode()
_failures: dict[str, deque[float]] = defaultdict(deque)
_bearer = HTTPBearer(auto_error=False)


def hash_password(password: str) -> str:
    if not 9 <= len(password.encode()) <= 72:
        raise ValueError("The password must be 9 to 72 bytes long")
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def _print(password_hash: str) -> str:
    """Goes into the token, so a new password ends every session."""
    return sha256(password_hash.encode()).hexdigest()[:16]


def login(request: Request, username: str, password: str) -> str:
    name, client, now = username.strip().lower(), request.client.host if request.client else "unknown", time.monotonic()
    recent, everywhere = _failures[f"{client}|{name}"], _failures[name]
    for failures in (recent, everywhere):
        while failures and now - failures[0] > WINDOW_SECONDS:
            failures.popleft()
    if len(recent) >= MAX_FAILURES or len(everywhere) >= MAX_FAILURES_ANY_ADDRESS:
        raise HTTPException(429, "Too many attempts. Try again in 15 minutes.")
    with database().connect() as db:
        user = db.execute(select(users).where(users.c.username == name)).mappings().first()
    # Always check a hash, so that timing does not reveal which usernames exist.
    valid = bcrypt.checkpw(password.encode()[:72], (user["password_hash"] if user else _DUMMY_HASH).encode())
    if not user or not valid:
        recent.append(now)
        everywhere.append(now)
        raise HTTPException(401, "Wrong username or password")
    recent.clear()
    everywhere.clear()
    return jwt.encode({"sub": str(user["id"]), "pw": _print(user["password_hash"]), "exp": datetime.now(UTC) + LIFETIME},
                      secret_key(), ALGORITHM)


def current_user(credentials: HTTPAuthorizationCredentials | None = Depends(_bearer)) -> str:
    denied = HTTPException(401, "Please log in")
    if credentials is None:
        raise denied
    try:
        claims = jwt.decode(credentials.credentials, secret_key(), [ALGORITHM])
        number = int(claims["sub"])
    except (jwt.InvalidTokenError, KeyError, ValueError):
        raise denied from None
    with database().connect() as db:
        user = db.execute(select(users).where(users.c.id == number)).mappings().first()
    if user is None or claims.get("pw") != _print(user["password_hash"]):
        raise denied
    return user["username"]
