"""Ideas for the current time in India, led by the user's usual order if they have one."""

from datetime import timedelta, timezone

from .catalog import SearchFilters, search_restaurants
from .config import clock
from .db import Db
from .orders import usual_order
from .profile import User

INDIA = timezone(timedelta(hours=5, minutes=30))


MORNING = [
    ("idli sambar for breakfast", SearchFilters(query="idli")),
    ("a masala dosa", SearchFilters(query="masala dosa")),
]
AFTERNOON = [
    ("a light healthy lunch", SearchFilters(cuisine="Healthy")),
    ("something spicy under 300", SearchFilters(min_spice=3, max_price=300)),
]
SNACK_TIME = [
    ("street food for a snack", SearchFilters(cuisine="Street Food")),
    ("pani puri under 150", SearchFilters(query="pani puri", max_price=150)),
]
DINNER = [
    ("biryani for two", SearchFilters(query="biryani")),
    ("a north indian dinner under 350", SearchFilters(cuisine="North Indian", max_price=350)),
]
LATE = [
    ("a dessert under 200", SearchFilters(cuisine="Desserts", max_price=200)),
    ("something quick in 30 minutes", SearchFilters(max_eta_minutes=30)),
]
ANY_TIME = [
    ("Kuch meetha mangwa do", SearchFilters(cuisine="Desserts")),
    ("Kuch teekha 300 se kam", SearchFilters(min_spice=3, max_price=300)),
    ("something mild", SearchFilters(max_spice=1)),
]


def _for_hour(hour: int) -> tuple[str, list]:
    if 5 <= hour < 11:
        return "Good morning", MORNING
    if 11 <= hour < 16:
        return "Good afternoon", AFTERNOON
    if 16 <= hour < 19:
        return "Good evening", SNACK_TIME
    if 19 <= hour < 23:
        return "Good evening", DINNER
    return "Up late?", LATE


async def suggestions(db: Db, user: User) -> dict:
    greeting, ideas = _for_hour(clock.now().astimezone(INDIA).hour)
    prompts = []
    for text, filters in [*ideas, *ANY_TIME]:
        # Only suggest what this user can really order in their city, with their diet, allergies and budget.
        if len(prompts) < 3 and (await search_restaurants(db, user, filters))["restaurants"]:
            prompts.append(text)

    usual = await usual_order(db, user)
    if usual:
        prompts.insert(0, f"My usual from {usual['restaurant_name']}")
    return {"greeting": greeting, "usual": usual, "prompts": prompts}
