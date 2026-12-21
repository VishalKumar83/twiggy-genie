from datetime import timedelta

from twiggy.auth import create_eval_user
from twiggy.catalog import catalog
from twiggy.config import clock
from twiggy.errors import AppError
from twiggy.profile import ProfileInput


async def new_user(db, **profile):
    user, _ = await create_eval_user(
        db, ProfileInput(**{"diet": "nonveg", "allergens": [], "city": "Bengaluru"} | profile)
    )
    return user


async def code_of(work) -> str:
    """The error code, or "OK" if nothing was raised."""
    try:
        await work
        return "OK"
    except AppError as error:
        return error.code


def advance(seconds: float) -> None:
    clock.offset += timedelta(seconds=seconds)


async def pick(db, matches, city="Bengaluru", is_open=True):
    """The first dish in the city that matches."""
    data = await catalog(db)
    for dish in data.dishes.values():
        r = data.restaurants[dish.restaurant_id]
        if matches(dish) and r.city == city and r.is_open == is_open:
            return dish
    raise LookupError("no such dish")
