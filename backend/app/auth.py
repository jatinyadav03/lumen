import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated

import bcrypt
import jwt
from fastapi import Depends, HTTPException, Request, Response

from .config import Settings

COOKIE = "lumen_session"
TTL = timedelta(days=7)
# Compared against when an email isn't registered, so login time doesn't reveal which
# emails have accounts.
_DUMMY_HASH = bcrypt.hashpw(b"timing-equaliser", bcrypt.gensalt(rounds=12))


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt(rounds=12)).decode()


def verify_password(password: str, hashed: str | None) -> bool:
    if hashed is None:
        bcrypt.checkpw(password.encode(), _DUMMY_HASH)  # same cost as a real check
        return False
    return bcrypt.checkpw(password.encode(), hashed.encode())


def set_session(response: Response, settings: Settings, user: dict) -> None:
    token = jwt.encode(
        {
            "sub": str(user["id"]),
            "name": user["name"],
            "email": user["email"],
            "exp": datetime.now(UTC) + TTL,
        },
        settings.jwt_secret,
        algorithm="HS256",
    )
    response.set_cookie(
        COOKIE,
        token,
        max_age=int(TTL.total_seconds()),
        httponly=True,  # JavaScript can't read it, so XSS can't steal it
        samesite="lax",  # not sent on cross-site POSTs (CSRF)
        secure=settings.is_production,
        path="/",
    )


def clear_session(response: Response) -> None:
    response.delete_cookie(COOKIE, path="/")


class CurrentUser:
    def __init__(self, id: uuid.UUID, name: str, email: str) -> None:
        self.id = id
        self.name = name
        self.email = email


def current_user(request: Request) -> CurrentUser:
    # The app's own settings (not a global), so tests and multiple apps can't disagree.
    settings: Settings = request.app.state.ctx.settings
    token = request.cookies.get(COOKIE)
    if not token:
        raise HTTPException(401, "Not signed in")
    try:
        claims = jwt.decode(token, settings.jwt_secret, algorithms=["HS256"])
        return CurrentUser(uuid.UUID(claims["sub"]), claims["name"], claims["email"])
    except (jwt.PyJWTError, KeyError, ValueError) as err:
        raise HTTPException(401, "Session expired, please sign in again") from err


UserDep = Annotated[CurrentUser, Depends(current_user)]
