"""Public test logins, listed in the README. They hold no real data."""

from asyncpg import UniqueViolationError

from .auth import sign_up
from .db import Db
from .errors import AppError
from .profile import ProfileInput

DEMO_PASSWORD = "twiggy-demo-2026"
DEMO_USERS = {
    "veg@demo.twiggy.test": ProfileInput(
        name="Asha", diet="veg", allergens=["peanut"], city="Bengaluru", budget=500, address="14 Demo Street, Bengaluru"
    ),
    "jain@demo.twiggy.test": ProfileInput(
        name="Jinesh", diet="jain", allergens=[], city="Mumbai", budget=600, address="22 Demo Street, Mumbai"
    ),
    "nonveg@demo.twiggy.test": ProfileInput(
        name="Rahul", diet="nonveg", allergens=["shellfish"], city="Chennai", address="8 Demo Street, Chennai"
    ),
}


async def ensure_demo_users(db: Db) -> None:
    rows = await db.query("SELECT email FROM users WHERE email = ANY($1)", list(DEMO_USERS))
    for email in DEMO_USERS.keys() - {row["email"] for row in rows}:
        try:
            await sign_up(db, email, DEMO_PASSWORD, DEMO_USERS[email])
        except (AppError, UniqueViolationError):
            pass  # another server created the same account at the same moment
