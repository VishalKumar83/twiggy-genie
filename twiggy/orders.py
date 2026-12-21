"""Preview, confirmation, placing, tracking and cancelling orders."""

import secrets
from datetime import datetime

from .cart import checked_cart, clear_cart
from .config import clock, config
from .db import Db, Queries
from .errors import AppError
from .profile import User


def _iso(moment: datetime) -> str:
    return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")


async def _issue_confirmation(q: Queries, user: User, stage: int, fingerprint: str, total: int) -> dict:
    confirmation_id = f"cnf_{secrets.token_urlsafe(12)}"
    now = clock.now()
    expires = now + config.confirmation_ttl
    await q.query(
        """INSERT INTO confirmations (id,user_id,stage,fingerprint,total,expires_at,created_at)
           VALUES ($1,$2,$3,$4,$5,$6,$7)""",
        confirmation_id, user.id, stage, fingerprint, total, expires, now,
    )  # fmt: skip
    return {"confirmation_id": confirmation_id, "expires_at": _iso(expires)}


async def preview_order(db: Db, user: User) -> dict:
    async with db.transaction() as q:
        cart, fingerprint = await checked_cart(q, user)
        return {
            **await _issue_confirmation(q, user, 1, fingerprint, cart["total"]),
            "cart": cart,
            "delivery_address": user.address,
            "total": cart["total"],
            "requires_second_confirmation": cart["total"] > config.high_value_limit,
            "next_step": "Show this preview to the user. Call place_order only after they clearly say yes.",
        }


async def place_order(db: Db, user: User, confirmation_id: str) -> dict:
    """Places the order the confirmation was issued for, once.

    Above the high-value limit the first confirmation only earns a second one,
    so a single "yes" can never spend that much.
    """
    second = None
    async with db.transaction() as q:
        c = await q.one("SELECT * FROM confirmations WHERE id=$1 AND user_id=$2 FOR UPDATE", confirmation_id, user.id)
        if not c:
            raise AppError("CONFIRMATION_INVALID", "That confirmation id is not valid. Call preview_order first.", 403)
        if c["used_at"]:
            raise AppError("CONFIRMATION_USED", "That confirmation id was already used. Call preview_order again.", 409)
        if c["expires_at"] <= clock.now():
            raise AppError("CONFIRMATION_EXPIRED", "That confirmation has expired. Call preview_order again.", 410)
        cart, fingerprint = await checked_cart(q, user)
        if fingerprint != c["fingerprint"]:
            raise AppError(
                "CART_CHANGED", "The cart or address changed after the preview. Call preview_order again.", 409
            )

        await q.query("UPDATE confirmations SET used_at=$2 WHERE id=$1", c["id"], clock.now())
        if cart["total"] > config.high_value_limit and c["stage"] == 1:
            second = await _issue_confirmation(q, user, 2, fingerprint, cart["total"])
        else:
            items = [{key: i[key] for key in ("dish_id", "name", "quantity", "unit_price")} for i in cart["items"]]
            order = await q.one(
                """INSERT INTO orders (id,user_id,restaurant_id,confirmation_id,status,total,eta_minutes,address,items,
                                       placed_at,updated_at)
                   VALUES ($1,$2,$3,$4,'PLACED',$5,$6,$7,$8,$9,$9) RETURNING *""",
                f"ord_{secrets.token_urlsafe(12)}", user.id, cart["restaurant"]["restaurant_id"], c["id"],
                cart["total"], cart["eta_minutes"], user.address, items, clock.now(),
            )  # fmt: skip
            await clear_cart(q, user)

    # Raised after the transaction is saved, so the second confirmation is kept.
    if second:
        raise AppError(
            "SECOND_CONFIRMATION_REQUIRED",
            f"₹{cart['total']} is above ₹{config.high_value_limit}. Ask the user again, then call place_order with "
            "this new confirmation_id.",
            409,
            **second,
            total=cart["total"],
        )
    return _order_view({**order, "restaurant_name": cart["restaurant"]["name"]})


# The simulator: how many seconds after placing each status starts.
LIFECYCLE = {"PLACED": 0, "ACCEPTED": 15, "PREPARING": 60, "OUT_FOR_DELIVERY": 120, "DELIVERED": 240}
FINISHED = ("DELIVERED", "CANCELLED")


def simulated_status(placed_at: datetime) -> str:
    """Works from elapsed time alone, so it survives restarts and needs no background worker."""
    elapsed = (clock.now() - placed_at).total_seconds() * config.sim_speed
    status = "PLACED"
    for name, starts_at in LIFECYCLE.items():
        if elapsed >= starts_at:
            status = name
    return status


def _can_cancel(status: str) -> bool:
    return status in ("PLACED", "ACCEPTED")


def _order_view(o: dict) -> dict:
    return {
        "order_id": o["id"], "status": o["status"], "restaurant_name": o["restaurant_name"], "items": o["items"],
        "total": o["total"], "eta_minutes": o["eta_minutes"], "delivery_address": o["address"],
        "placed_at": _iso(o["placed_at"]), "can_cancel": _can_cancel(o["status"]),
    }  # fmt: skip


SELECT_ORDER = """SELECT o.*, r.name AS restaurant_name FROM orders o
                  JOIN restaurants r ON r.id=o.restaurant_id WHERE o.user_id=$1"""


async def _sync(q: Queries, order: dict) -> dict:
    """Saves the simulator's current status, unless the order has already ended."""
    status = simulated_status(order["placed_at"])
    if order["status"] in FINISHED or status == order["status"]:
        return order
    saved = await q.one(
        "UPDATE orders SET status=$2, updated_at=$3 WHERE id=$1 AND status<>'CANCELLED' RETURNING status",
        order["id"], status, clock.now(),
    )  # fmt: skip
    return {**order, "status": saved["status"] if saved else "CANCELLED"}


async def list_orders(db: Db, user: User, limit: int = 5) -> list[dict]:
    rows = await db.query(f"{SELECT_ORDER} ORDER BY o.placed_at DESC LIMIT $2", user.id, limit)
    return [_order_view(await _sync(db, row)) for row in rows]


async def _find_order(q: Queries, user: User, order_id: str, lock: str = "") -> dict:
    order = await q.one(f"{SELECT_ORDER} AND o.id=$2 {lock}", user.id, order_id)
    if not order:
        raise AppError("ORDER_NOT_FOUND", f"You have no order {order_id}.", 404)
    return await _sync(q, order)


async def track_order(db: Db, user: User, order_id: str) -> dict:
    return _order_view(await _find_order(db, user, order_id))


async def cancel_order(db: Db, user: User, order_id: str) -> dict:
    async with db.transaction() as q:
        order = await _find_order(q, user, order_id, lock="FOR UPDATE OF o")
        if not _can_cancel(order["status"]):
            raise AppError("CANNOT_CANCEL", f"The order is {order['status']} and can no longer be cancelled.", 409)
        await q.query("UPDATE orders SET status='CANCELLED', updated_at=$2 WHERE id=$1", order["id"], clock.now())
        return _order_view({**order, "status": "CANCELLED"})


async def usual_order(db: Db, user: User) -> dict | None:
    """The set of dishes this user orders most often, for "the usual"."""
    groups: dict[tuple, list[dict]] = {}
    for order in await list_orders(db, user, 30):
        if order["status"] != "CANCELLED":
            groups.setdefault(tuple(sorted(i["dish_id"] for i in order["items"])), []).append(order)
    if not groups:
        return None
    best = max(groups.values(), key=len)
    return {"restaurant_name": best[0]["restaurant_name"], "items": best[0]["items"], "times_ordered": len(best)}
