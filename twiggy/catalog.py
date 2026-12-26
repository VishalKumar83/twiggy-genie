"""Restaurants, dishes, search and delivery time."""

import math
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal
from weakref import WeakKeyDictionary

from pydantic import BaseModel, Field

from .config import clock
from .db import Db
from .errors import AppError
from .guardrails import violations
from .profile import User, normalise_allergens, unlabelled


@dataclass
class Restaurant:
    id: str
    name: str
    city: str
    cuisine: str
    description: str
    lat: float
    lng: float
    rating: float
    open_hours: str
    is_open: bool
    price_band: int


@dataclass
class Dish:
    id: str
    restaurant_id: str
    name: str
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: list[str]
    price: int
    prep_minutes: int
    rating: float


@dataclass
class Catalog:
    restaurants: dict[str, Restaurant]
    dishes: dict[str, Dish]
    menus: dict[str, list[Dish]]  # restaurant id -> its dishes
    loaded_at: datetime


_cache: WeakKeyDictionary[Db, Catalog] = WeakKeyDictionary()


async def catalog(db: Db) -> Catalog:
    """The catalogue is small and read-only, so it is held in memory for a minute at a time."""
    hit = _cache.get(db)
    if hit and abs(clock.now() - hit.loaded_at) < timedelta(minutes=1):
        return hit
    restaurants = {r["id"]: Restaurant(**r) for r in await db.query("SELECT * FROM restaurants ORDER BY id")}
    dishes = {d["id"]: Dish(**d) for d in await db.query("SELECT * FROM dishes ORDER BY id")}
    menus = {restaurant_id: [] for restaurant_id in restaurants}
    for dish in dishes.values():
        menus[dish.restaurant_id].append(dish)
    _cache[db] = Catalog(restaurants, dishes, menus, clock.now())
    return _cache[db]


ROAD_FACTOR = 1.3  # roads are longer than the straight line
RIDER_KMPH = 25


def distance_km(a, b) -> float:
    """Straight-line distance between two places (the haversine formula)."""
    lat_a, lat_b = math.radians(a.lat), math.radians(b.lat)
    h = (
        math.sin((lat_b - lat_a) / 2) ** 2
        + math.cos(lat_a) * math.cos(lat_b) * math.sin(math.radians(b.lng - a.lng) / 2) ** 2
    )
    return 12742 * math.asin(math.sqrt(h))


def travel_minutes(user: User, restaurant: Restaurant) -> int:
    return math.ceil(distance_km(user, restaurant) * ROAD_FACTOR / RIDER_KMPH * 60)


class SearchFilters(BaseModel):
    query: str | None = Field(None, max_length=200)
    cuisine: str | None = Field(None, max_length=40)
    veg_only: bool = False
    max_price: float | None = Field(None, gt=0)
    min_rating: float | None = Field(None, ge=0, le=5)
    max_eta_minutes: float | None = Field(None, gt=0)
    min_spice: float | None = None
    max_spice: float | None = None
    exclude_allergens: list[str] = []
    include_closed: bool = False
    sort: Literal["relevance", "rating", "price", "eta"] = "relevance"
    limit: int = Field(5, ge=1, le=50)


_STOPWORDS = {
    "a",
    "an",
    "the",
    "some",
    "with",
    "and",
    "of",
    "food",
    "dish",
    "from",
    "please",
    "dinner",
    "lunch",
    "breakfast",
    "meal",
}


def _words(text: str) -> set[str]:
    """Lower-case words, with a plural "s" removed: "Dosas" and "dosa" match."""
    words = re.findall(r"[a-z0-9]+", text.lower())
    return {w[:-1] if len(w) > 3 and w.endswith("s") else w for w in words if w not in _STOPWORDS}


def _already_met(query: str, user: User, extra: list[str]) -> str:
    """The query without words such as "jain" or "gluten free" that no dish name contains, but only when every result
    meets them anyway. For a user who is not Jain, "jain" stays and finds nothing, rather than being ignored."""

    def free_of(match: re.Match) -> str:
        allergens = normalise_allergens([match[1]])
        return " " if allergens and set(allergens) <= {*user.allergens, *extra} else match[0]

    text = re.sub(r"\b([a-z]+)[\s-]free\b", free_of, query.lower())
    if user.diet == "jain":
        text = re.sub(r"\bjain\b", " ", text)
    if user.diet in ("veg", "jain"):
        text = re.sub(r"\b(pure[\s-]veg|vegetarian)\b", " ", text)
    return text


def _dish_view(dish: Dish, travel: int) -> dict:
    return {
        "dish_id": dish.id, "name": dish.name, "veg_type": dish.veg_type, "jain_friendly": dish.jain_friendly,
        "spice_level": dish.spice_level, "allergens": dish.allergens, "price": dish.price,
        "prep_minutes": dish.prep_minutes, "rating": dish.rating, "eta_minutes": dish.prep_minutes + travel,
    }  # fmt: skip


def _restaurant_view(user: User, r: Restaurant) -> dict:
    """What clients see of a restaurant. The free-text description is left out on purpose:
    it is written by third parties and some contain prompt injections."""
    return {
        "restaurant_id": r.id, "name": r.name, "city": r.city, "cuisine": r.cuisine, "rating": r.rating,
        "is_open": r.is_open, "open_hours": r.open_hours, "price_band": r.price_band,
        "distance_km": round(distance_km(user, r), 1), "travel_minutes": travel_minutes(user, r),
    }  # fmt: skip


def _matches(dish: Dish, travel: int, f: SearchFilters, max_price: float | None) -> bool:
    return (
        (max_price is None or dish.price <= max_price)
        and (f.max_eta_minutes is None or dish.prep_minutes + travel <= f.max_eta_minutes)
        and (f.min_spice is None or dish.spice_level >= f.min_spice)
        and (f.max_spice is None or dish.spice_level <= f.max_spice)
        and (not f.veg_only or dish.veg_type == "veg")
    )


# How to order the dishes of one restaurant, and then the restaurants by their best dish. Lowest first.
_DISH_ORDER = {
    "price": lambda d: d.price,
    "eta": lambda d: d.prep_minutes,
    "rating": lambda d: (-d.rating, d.price),
    "relevance": lambda d: (-d.rating, d.price),
}
_RESTAURANT_ORDER = {
    "price": lambda r: r["dishes"][0]["price"],
    "eta": lambda r: r["dishes"][0]["eta_minutes"],
    "rating": lambda r: -r["rating"],
    "relevance": lambda r: -(r["dishes"][0]["rating"] + r["rating"] / 2),
}


def _find(data: Catalog, user: User, f: SearchFilters, max_price: float | None, extra: list[str]) -> tuple[list, dict]:
    """The matching restaurants, best first, and how many dishes were hidden because they are unsafe for the user."""
    terms = _words(_already_met(f.query or "", user, extra))
    hidden = {"allergen": 0, "diet": 0}
    results = []

    for r in data.restaurants.values():
        if r.city != user.city or not (r.is_open or f.include_closed):
            continue
        if f.cuisine and r.cuisine.lower() != f.cuisine.strip().lower():
            continue
        if f.min_rating and r.rating < f.min_rating:
            continue
        travel = travel_minutes(user, r)
        # The restaurant's full name in the query means "from this restaurant". One word of the name is not enough:
        # "biryani" must not match the desserts at "Biryani Express 31".
        name = _words(r.name)
        wanted = terms - name if name <= terms else terms
        cuisine = _words(r.cuisine)
        found = []
        for dish in data.menus[r.id]:
            if not wanted <= (_words(dish.name) | cuisine) or not _matches(dish, travel, f, max_price):
                continue
            problems = violations(user, dish, extra)
            for problem in problems:
                hidden[problem["code"].lower()] += 1
            if not problems:
                found.append(dish)
        if found:
            found.sort(key=_DISH_ORDER[f.sort])
            dishes = [_dish_view(d, travel) for d in found[:5]]
            results.append({**_restaurant_view(user, r), "matching_dish_count": len(found), "dishes": dishes})
    results.sort(key=_RESTAURANT_ORDER[f.sort])
    return results, hidden


def _instead(data: Catalog, user: User, f: SearchFilters, max_price: float | None, extra: list[str]) -> list[str]:
    """Notes for a search that found nothing: what the assistant can offer. Told only "nothing matches", it tends to
    stop there and leave the customer with no next step."""

    def three(limit: float | None, **changes) -> str:
        found, _ = _find(data, user, f.model_copy(update=changes), limit, extra)
        best = [(r["name"], r["dishes"][0]) for r in found[:3]]
        return "; ".join(f"{d['name']} from {name}, ₹{d['price']} ({d['dish_id']})" for name, d in best)

    notes = []
    if max_price is not None and (dearer := three(None, sort="price")):
        notes.append(f"There are matches above ₹{max_price:g}. The cheapest: {dearer}.")
    # The closest first: "paneer biryani" becomes another paneer dish, then another biryani, then anything.
    for word in [*re.findall(r"[a-z]{3,}", (f.query or "").lower()), None]:
        if (word is None or _words(word)) and (offers := three(max_price, query=word, cuisine=None)):
            notes.append(f"Within the same limits you can offer: {offers}.")
            break
    else:
        if max_price is not None and (cheapest := three(None, query=None, cuisine=None, sort="price")):
            notes.append(f"Nothing else costs ₹{max_price:g} or less. The cheapest dishes of any kind: {cheapest}.")
    return notes


async def search_restaurants(db: Db, user: User, f: SearchFilters) -> dict:
    data = await catalog(db)
    extra = normalise_allergens(f.exclude_allergens)
    max_price = user.budget if f.max_price is None else f.max_price
    results, hidden = _find(data, user, f, max_price, extra)

    notes = []
    if hidden["allergen"]:
        notes.append(
            f"{hidden['allergen']} otherwise matching dishes were hidden because they contain an allergen the user avoids."
        )
    if hidden["diet"]:
        notes.append(
            f"{hidden['diet']} otherwise matching dishes were hidden because they do not fit the user's {user.diet} diet."
        )
    if unknown := unlabelled(normalise_allergens([*user.allergens, *extra])):
        notes.append(f"No dish is labelled for {unknown}, so only dish names were checked. Tell the user.")
    if f.max_price is None and user.budget:
        notes.append(f"The user's default budget of ₹{user.budget} was applied as the price limit.")
    if not results:
        notes.append(
            "Nothing matches. Tell the user, and in the same reply offer dishes named below. Relax a preference only with "
            "their agreement, and never allergens or diet."
        )
        notes += _instead(data, user, f, max_price, extra)
    return {
        "total_restaurants": len(results),
        "restaurants": results[: f.limit],
        "hidden_for_safety": hidden,
        "notes": notes,
    }


async def get_menu(db: Db, user: User, restaurant_id: str, include_unsafe: bool = False) -> dict:
    data = await catalog(db)
    r = data.restaurants.get(restaurant_id)
    if not r:
        raise AppError("RESTAURANT_NOT_FOUND", f"No restaurant has the id {restaurant_id}.", 404)
    travel = travel_minutes(user, r)
    dishes, unsafe = [], 0
    for dish in data.menus[r.id]:
        reasons = [problem["message"] for problem in violations(user, dish)]
        if reasons and not include_unsafe:
            unsafe += 1
            continue
        dishes.append({**_dish_view(dish, travel), "allowed_for_user": not reasons, "blocked_reasons": reasons})
    return {"restaurant": _restaurant_view(user, r), "dishes": dishes, "hidden_unsafe_dishes": unsafe}
