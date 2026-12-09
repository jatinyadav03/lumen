from fastapi import APIRouter, HTTPException, Response
from psycopg.errors import UniqueViolation
from pydantic import BaseModel, Field

from ..auth import UserDep, clear_session, hash_password, set_session, verify_password
from ..deps import CtxDep

router = APIRouter(prefix="/api/auth", tags=["auth"])


class Credentials(BaseModel):
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", max_length=254)
    password: str = Field(min_length=8, max_length=128)


class Registration(Credentials):
    name: str = Field(min_length=1, max_length=80)


def _public(user: dict) -> dict:
    return {"id": str(user["id"]), "name": user["name"], "email": user["email"]}


@router.post("/register", status_code=201)
async def register(body: Registration, response: Response, ctx: CtxDep) -> dict:
    email = body.email.lower()
    try:
        async with ctx.pool.connection() as conn:
            cur = await conn.execute(
                "INSERT INTO users (email, name, password_hash) VALUES (%s, %s, %s) RETURNING id, name, email",
                (email, body.name.strip(), hash_password(body.password)),
            )
            user = await cur.fetchone()
    except UniqueViolation as err:
        raise HTTPException(409, "An account with that email already exists") from err
    assert user is not None
    set_session(response, ctx.settings, user)
    return {"user": _public(user)}


@router.post("/login")
async def login(body: Credentials, response: Response, ctx: CtxDep) -> dict:
    async with ctx.pool.connection() as conn:
        cur = await conn.execute(
            "SELECT id, name, email, password_hash FROM users WHERE lower(email) = %s", (body.email.lower(),)
        )
        user = await cur.fetchone()
    if not verify_password(body.password, user["password_hash"] if user else None) or user is None:
        raise HTTPException(401, "Incorrect email or password")
    set_session(response, ctx.settings, user)
    return {"user": _public(user)}


@router.post("/logout", status_code=204)
async def logout(response: Response) -> None:
    clear_session(response)


@router.get("/me")
async def me(user: UserDep) -> dict:
    return {"user": {"id": str(user.id), "name": user.name, "email": user.email}}
