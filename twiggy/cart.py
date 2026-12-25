"""The cart, and every check a dish must pass to get into it."""

import hashlib
import json
from dataclasses import dataclass

from .catalog import Dish, Restaurant, catalog, travel_minutes
from .config import clock, config
from .db import Db, Queries
from .errors import AppError
from .guardrails import violations
from .profile import User, normalise_allergens, unlabelled

MAX_QUANTITY = 20


@dataclass
class Line(Dish):
    """One row of the cart: a dish plus how many."""

    quantity: int
    added_by: str | None


async def _lines(q: Queries, user: User) -> list[Line]:
    rows = await q.query(
        """SELECT d.*, c.quantity, c.added_by FROM cart_items c JOIN dishes d ON d.id=c.dish_id
           WHERE c.user_id=$1 ORDER BY c.added_at, d.id""",
        user.id,
    )
    return [Line(**row) for row in rows]


async def _restaurant(q: Queries, restaurant_id: str) -> Restaurant:
    return Restaurant(**await q.one("SELECT * FROM restaurants WHERE id=$1", restaurant_id))


async def _lock_user(q: Queries, user: User) -> None:
    """Makes cart changes and order placement for one user happen one at a time."""
    await q.query("SELECT 1 FROM users WHERE id=$1 FOR UPDATE", user.id)


def _check_orderable(user: User, r: Restaurant) -> None:
    if not r.is_open:
        raise AppError("RESTAURANT_CLOSED", f"{r.name} is closed and cannot take orders.", 409)
    if r.city != user.city:
        raise AppError("OUT_OF_AREA", f"{r.name} is in {r.city} and does not deliver to {user.city}.", 409)


def _check_safe(user: User, dish: Dish, extra_allergens=()) -> None:
    problems = violations(user, dish, extra_allergens)
    if problems:
        reasons = " ".join(p["message"] for p in problems)
        raise AppError(
            f"{problems[0]['code']}_BLOCKED",  # ALLERGEN_BLOCKED or DIET_BLOCKED
            f"{reasons} It cannot be ordered. Offer a safe alternative instead.",
            422,
            dish_id=dish.id,
            violations=problems,
        )


def _fingerprint(user: User, items: list[Line]) -> str:
    """Changes whenever anything the user agreed to changes: items, prices or address."""
    agreed = [user.address, sorted(f"{i.id}:{i.quantity}:{i.price}" for i in items)]
    return hashlib.sha256(json.dumps(agreed).encode()).hexdigest()


async def view_cart(q: Queries, user: User) -> dict:
    items = await _lines(q, user)
    r = await _restaurant(q, items[0].restaurant_id) if items else None
    total = sum(i.price * i.quantity for i in items)
    over_budget = user.budget is not None and total > user.budget
    warnings = []
    if over_budget:
        warnings.append(
            f"The total of ₹{total} is over the user's budget of ₹{user.budget}. Tell them before they confirm."
        )
    if total > config.high_value_limit:
        warnings.append(f"The total is above ₹{config.high_value_limit}, so the user must confirm twice.")
    if items and (unknown := unlabelled(normalise_allergens(user.allergens))):
        warnings.append(f"No dish is labelled for {unknown}, so only dish names were checked. Tell the user.")
    return {
        "items": [
            {
                "dish_id": i.id, "name": i.name, "quantity": i.quantity, "unit_price": i.price,
                "line_total": i.price * i.quantity, "veg_type": i.veg_type, "spice_level": i.spice_level,
                "allergens": i.allergens, "added_by": i.added_by,
            }
            for i in items
        ],
        "restaurant": {"restaurant_id": r.id, "name": r.name, "is_open": r.is_open} if r else None,
        "total": total,
        "currency": "INR",
        "item_count": sum(i.quantity for i in items),
        "eta_minutes": max(i.prep_minutes for i in items) + travel_minutes(user, r) if r else None,
        "over_budget": over_budget,
        "warnings": warnings,
    }  # fmt: skip


async def add_to_cart(
    db: Db,
    user: User,
    dish_id: str,
    quantity: int = 1,
    mode: str = "add",
    replace_cart: bool = False,
    exclude_allergens: list[str] | None = None,
    added_by: str | None = None,
) -> dict:
    """Mode "add" increases the quantity. Mode "set" replaces it, and 0 removes the dish."""
    data = await catalog(db)
    dish = data.dishes.get(dish_id)
    if not dish:
        raise AppError("DISH_NOT_FOUND", f"No dish has the id {dish_id}.", 404)
    removing = mode == "set" and quantity == 0
    if not removing:
        if not 1 <= quantity <= MAX_QUANTITY:
            raise AppError("INVALID_QUANTITY", f"Quantity must be a whole number from 1 to {MAX_QUANTITY}.")
        _check_safe(user, dish, normalise_allergens(exclude_allergens or []))
        _check_orderable(user, data.restaurants[dish.restaurant_id])

    async with db.transaction() as q:
        await _lock_user(q, user)
        if removing:
            await q.query("DELETE FROM cart_items WHERE user_id=$1 AND dish_id=$2", user.id, dish.id)
            return await view_cart(q, user)
        if replace_cart:
            await clear_cart(q, user)
        current = await _lines(q, user)
        if current and current[0].restaurant_id != dish.restaurant_id:
            raise AppError(
                "DIFFERENT_RESTAURANT",
                f"The cart already has items from {data.restaurants[current[0].restaurant_id].name}, and one order is "
                "one restaurant. Set replace_cart to true if the user agrees to start over.",
                409,
            )
        already = sum(line.quantity for line in current if line.id == dish.id)
        new_quantity = quantity if mode == "set" else already + quantity
        if new_quantity > MAX_QUANTITY:
            raise AppError("INVALID_QUANTITY", f"A cart can hold at most {MAX_QUANTITY} of one dish.")
        await q.query(
            """INSERT INTO cart_items (user_id,dish_id,quantity,added_by,added_at) VALUES ($1,$2,$3,$4,$5)
               ON CONFLICT (user_id,dish_id) DO UPDATE SET quantity=$3""",
            user.id, dish.id, new_quantity, added_by, clock.now(),
        )  # fmt: skip
        return await view_cart(q, user)


async def clear_cart(q: Queries, user: User) -> None:
    await q.query("DELETE FROM cart_items WHERE user_id=$1", user.id)


async def checked_cart(q: Queries, user: User) -> tuple[dict, str]:
    """Every check that must hold at the moment of ordering, against live rows rather than the cache."""
    await _lock_user(q, user)
    items = await _lines(q, user)
    if not items:
        raise AppError("CART_EMPTY", "The cart is empty.", 409)
    _check_orderable(user, await _restaurant(q, items[0].restaurant_id))
    for item in items:
        _check_safe(user, item)
    return await view_cart(q, user), _fingerprint(user, items)
