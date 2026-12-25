"""Accounts, passwords and tokens."""

import asyncio
import hashlib
import hmac
import secrets
from dataclasses import fields
from datetime import timedelta
from uuid import uuid4

import asyncpg

from .config import clock
from .db import Db, Queries
from .errors import AppError
from .profile import CITIES, ProfileInput, User


def _scrypt(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=16384, r=8, p=1, dklen=64)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return f"{salt.hex()}:{_scrypt(password, salt).hex()}"


def _password_matches(password: str, stored: str) -> bool:
    salt, expected = stored.split(":")
    return hmac.compare_digest(_scrypt(password, bytes.fromhex(salt)), bytes.fromhex(expected))


# Compared against when an email is unknown, so both cases take the same time.
_DECOY = hash_password(secrets.token_hex(8))


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def to_user(row: dict) -> User:
    """Keeps only the profile columns, so a password hash can never leak through a User."""
    return User(**{f.name: row[f.name] for f in fields(User)})


async def _insert_user(q: Queries, profile: ProfileInput, email: str | None, password_hash: str | None) -> User:
    city = profile.city or "Bengaluru"
    lat, lng = CITIES[city]
    row = await q.one(
        """INSERT INTO users (id,email,password_hash,name,city,address,lat,lng,diet,allergens,budget,is_eval,created_at)
           VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13) RETURNING *""",
        str(uuid4()),
        email,
        password_hash,
        profile.name or "Guest",
        city,
        profile.address or f"City Centre, {city}",
        lat if profile.lat is None else profile.lat,
        lng if profile.lng is None else profile.lng,
        profile.diet or "veg",
        profile.allergens or [],
        profile.budget,
        email is None,
        clock.now(),
    )
    return to_user(row)


async def _issue_token(q: Queries, user_id: str, kind: str, days: int) -> str:
    """Tokens are random and only their hash is stored, so a leaked database does not leak access."""
    token = f"twg_{kind}_{secrets.token_urlsafe(32)}"
    now = clock.now()
    await q.query(
        "INSERT INTO tokens (token_hash,user_id,kind,expires_at,created_at) VALUES ($1,$2,$3,$4,$5)",
        _token_hash(token), user_id, kind, now + timedelta(days=days), now,
    )  # fmt: skip
    return token


async def sign_up(db: Db, email: str, password: str, profile: ProfileInput) -> tuple[User, str]:
    # Hashing is slow on purpose, so it runs in a thread to keep other requests moving.
    password_hash = await asyncio.to_thread(hash_password, password)
    try:
        async with db.transaction() as q:
            user = await _insert_user(q, profile, email, password_hash)
            return user, await _issue_token(q, user.id, "session", days=7)
    except asyncpg.UniqueViolationError:  # the database decides, so two sign-ups at the same moment are safe
        raise AppError("EMAIL_TAKEN", "An account with this email already exists.", 409) from None


async def log_in(db: Db, email: str, password: str) -> tuple[User, str]:
    row = await db.one("SELECT * FROM users WHERE email=$1", email)
    correct = await asyncio.to_thread(_password_matches, password, row["password_hash"] if row else _DECOY)
    if not row or not correct:
        raise AppError("BAD_CREDENTIALS", "Email or password is incorrect.", 401)
    return to_user(row), await _issue_token(db, row["id"], "session", days=7)


async def create_eval_user(db: Db, profile: ProfileInput) -> tuple[User, str]:
    """A throwaway user for automated tests. It has no email or password, so it cannot log in."""
    async with db.transaction() as q:
        user = await _insert_user(q, profile, None, None)
        return user, await _issue_token(q, user.id, "mcp", days=1)


async def rotate_mcp_token(db: Db, user: User) -> str:
    """Issuing a new MCP token revokes the previous one."""
    async with db.transaction() as q:
        await q.query("DELETE FROM tokens WHERE user_id=$1 AND kind='mcp'", user.id)
        return await _issue_token(q, user.id, "mcp", days=30)


async def user_from_token(db: Db, token: str | None) -> User:
    row = token and await db.one(
        "SELECT u.* FROM tokens t JOIN users u ON u.id=t.user_id WHERE t.token_hash=$1 AND t.expires_at>$2",
        _token_hash(token), clock.now(),
    )  # fmt: skip
    if not row:
        raise AppError("UNAUTHENTICATED", "A valid bearer token is required.", 401)
    return to_user(row)


async def revoke_token(db: Db, token: str) -> None:
    await db.query("DELETE FROM tokens WHERE token_hash=$1", _token_hash(token))


async def update_profile(db: Db, user: User, changes: ProfileInput) -> User:
    new = changes.model_dump(exclude_none=True)
    if "budget" in changes.model_fields_set:
        new["budget"] = changes.budget  # an explicit null removes the budget
    if new.get("city", user.city) != user.city:
        lat, lng = CITIES[new["city"]]
        if new.get("address") == user.address:
            del new["address"]  # a form that sends every field back: the old city's address is no use in the new city
        new = {"address": f"City Centre, {new['city']}", "lat": lat, "lng": lng} | new
    u = User(**(vars(user) | new))
    row = await db.one(
        """UPDATE users SET name=$2,city=$3,address=$4,lat=$5,lng=$6,diet=$7,allergens=$8,budget=$9
           WHERE id=$1 RETURNING *""",
        user.id, u.name, u.city, u.address, u.lat, u.lng, u.diet, u.allergens, u.budget,
    )  # fmt: skip
    return to_user(row)
