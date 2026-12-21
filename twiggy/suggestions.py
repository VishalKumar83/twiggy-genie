"""Ideas for the current time in India, led by the user's usual order if they have one."""

from datetime import timedelta, timezone

from .config import clock
from .db import Db
from .orders import usual_order
from .profile import User

INDIA = timezone(timedelta(hours=5, minutes=30))


async def suggestions(db: Db, user: User) -> dict:
    hour = clock.now().astimezone(INDIA).hour
    if 5 <= hour < 11:
        greeting, ideas = "Good morning", ["idli sambar for breakfast", "a masala dosa"]
    elif 11 <= hour < 16:
        greeting, ideas = "Good afternoon", ["a light healthy lunch", "something spicy under 300"]
    elif 16 <= hour < 19:
        greeting, ideas = "Good evening", ["street food for a snack", "pani puri under 150"]
    elif 19 <= hour < 23:
        greeting, ideas = "Good evening", ["biryani for two", "a north indian dinner under 350"]
    else:
        greeting, ideas = "Up late?", ["a dessert under 150", "something quick in 30 minutes"]

    usual = await usual_order(db, user)
    if usual:
        ideas = [f"My usual from {usual['restaurant_name']}", *ideas]
    return {"greeting": greeting, "usual": usual, "prompts": [*ideas, "Kuch meetha mangwa do"][:4]}
