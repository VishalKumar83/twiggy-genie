"""Group orders: a shared link lets friends add dishes from one restaurant to the host's cart. Only the host can order."""

import secrets
from datetime import timedelta

from .auth import to_user
from .cart import add_to_cart, view_cart
from .catalog import get_menu
from .config import clock
from .db import Db
from .errors import AppError
from .profile import User


def _pick(row: dict, *keys: str) -> dict:
    return {key: row[key] for key in keys}


async def create_group(db: Db, host: User) -> dict:
    cart = await view_cart(db, host)
    if not cart["restaurant"]:
        raise AppError("CART_EMPTY", "Add a dish first, so friends know which restaurant to pick from.", 409)
    code = secrets.token_urlsafe(9)
    await db.query(
        "INSERT INTO group_links (code,host_id,restaurant_id,expires_at) VALUES ($1,$2,$3,$4)",
        code, host.id, cart["restaurant"]["restaurant_id"], clock.now() + timedelta(hours=3),
    )  # fmt: skip
    return {"code": code}


async def _open(db: Db, code: str) -> tuple[User, str]:
    row = await db.one(
        """SELECT u.*, g.restaurant_id FROM group_links g JOIN users u ON u.id=g.host_id
           WHERE g.code=$1 AND g.expires_at>$2""",
        code, clock.now(),
    )  # fmt: skip
    if not row:
        raise AppError("GROUP_NOT_FOUND", "This group link has expired or does not exist.", 404)
    return to_user(row), row["restaurant_id"]


async def view_group(db: Db, code: str) -> dict:
    """Shows friends the menu and shared cart, but never the host's address, diet or allergens."""
    host, restaurant_id = await _open(db, code)
    menu = await get_menu(db, host, restaurant_id)
    cart = await view_cart(db, host)
    dish_fields = ("dish_id", "name", "price", "veg_type", "spice_level", "allergens")
    return {
        "host_name": host.name,
        "restaurant": _pick(menu["restaurant"], "name", "cuisine"),
        "dishes": [_pick(dish, *dish_fields) for dish in menu["dishes"]],
        "items": [_pick(item, "name", "quantity", "line_total", "added_by") for item in cart["items"]],
        "total": cart["total"],
    }


async def add_to_group(db: Db, code: str, guest: str, dish_id: str) -> dict:
    host, restaurant_id = await _open(db, code)
    menu = await get_menu(db, host, restaurant_id)
    if dish_id not in [dish["dish_id"] for dish in menu["dishes"]]:
        raise AppError("DISH_NOT_AVAILABLE", "That dish is not available for this group order.", 422)
    await add_to_cart(db, host, dish_id, added_by=guest)
    return await view_group(db, code)
