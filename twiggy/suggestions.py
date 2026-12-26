"""Ideas for the current time in India and the weather in the user's city, led by the user's usual order if they have one."""

from datetime import timedelta, timezone

from .catalog import SearchFilters, search_restaurants
from .config import clock
from .db import Db
from .orders import usual_order
from .profile import User
from .weather import Weather, weather_in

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
    ("something with paneer", SearchFilters(query="paneer")),
    ("south indian food", SearchFilters(cuisine="South Indian")),
    ("chinese food", SearchFilters(cuisine="Chinese")),
]
# When the weather is pleasant there is nothing to add to the ideas for the time of day.
WEATHER = {
    "rain": [
        ("street food for a rainy day", SearchFilters(cuisine="Street Food")),
        ("something hot and spicy", SearchFilters(min_spice=3)),
    ],
    "hot": [
        ("something light and mild for the heat", SearchFilters(cuisine="Healthy", max_spice=1)),
        ("a dessert to cool down", SearchFilters(cuisine="Desserts")),
    ],
    "cool": [
        ("something spicy to warm up", SearchFilters(min_spice=3)),
        ("a north indian dish for a cold day", SearchFilters(cuisine="North Indian")),
    ],
}


# The bowls of the thali on the web page: key, label, what Genie is asked, and the search behind it.
BOWLS = [
    ("spicy", "Spicy", "something spicy", {"min_spice": 3}),
    ("sweet", "Sweet", "something sweet", {"cuisine": "Desserts"}),
    ("mild", "Mild", "something mild", {"max_spice": 1}),
    ("dosa", "Dosa", "a dosa", {"query": "dosa"}),
    ("biryani", "Biryani", "biryani", {"query": "biryani"}),
    ("street", "Street food", "street food", {"cuisine": "Street Food"}),
    ("paneer", "Paneer", "paneer", {"query": "paneer"}),
    ("healthy", "Healthy", "something healthy", {"cuisine": "Healthy"}),
    ("chinese", "Chinese", "chinese food", {"cuisine": "Chinese"}),
    ("south", "South Indian", "south indian food", {"cuisine": "South Indian"}),
    ("north", "North Indian", "north indian food", {"cuisine": "North Indian"}),
    ("pizza", "Pizza", "pizza", {"query": "pizza"}),
]


async def bowls(db: Db, user: User) -> list[dict]:
    """The first six kinds of food this user can order within their budget, each with its lowest price."""
    found = []
    for key, label, ask, filters in BOWLS:
        if len(found) < 6:
            cheapest = await search_restaurants(db, user, SearchFilters(**filters, sort="price", limit=1))
            if cheapest["restaurants"]:
                price = cheapest["restaurants"][0]["dishes"][0]["price"]
                found.append({"key": key, "label": label, "ask": ask, "from": price})
    return found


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


def _weather_line(weather: Weather, city: str) -> str:
    sky = {"rain": "raining", "hot": "hot", "cool": "cool", "pleasant": "pleasant"}[weather.kind]
    return f"It's {weather.celsius}°C and {sky} in {city}."


async def suggestions(db: Db, user: User) -> dict:
    greeting, ideas = _for_hour(clock.now().astimezone(INDIA).hour)
    weather = await weather_in(user.city)
    for_weather = WEATHER.get(weather.kind, []) if weather else []
    prompts = []
    # One idea for the weather, one for the time of day, then whatever is left.
    for text, filters in [*for_weather[:1], *ideas[:1], *for_weather[1:], *ideas[1:], *ANY_TIME]:
        # Only suggest what this user can really order in their city, with their diet, allergies and budget.
        if len(prompts) < 3 and (await search_restaurants(db, user, filters))["restaurants"]:
            prompts.append(text)

    usual = await usual_order(db, user)
    if usual:
        prompts.insert(0, f"My usual from {usual['restaurant_name']}")
    return {
        "greeting": greeting,
        "weather": _weather_line(weather, user.city) if weather else None,
        "usual": usual,
        "prompts": prompts,
        "bowls": await bowls(db, user),
    }
