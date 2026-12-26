import asyncio
import json
import math
import random
import re
from collections import Counter
from dataclasses import replace

import pytest

from evals.traps import DISHES, RESTAURANTS
from twiggy import weather
from twiggy.auth import update_profile
from twiggy.cart import add_to_cart, view_cart
from twiggy.catalog import SearchFilters, catalog, get_menu, search_restaurants, travel_minutes
from twiggy.config import config
from twiggy.errors import AppError
from twiggy.orders import cancel_order, place_order, preview_order, track_order
from twiggy.profile import CITIES, DIETS, TRACKED_ALLERGENS, ProfileInput, normalise_allergens
from twiggy.suggestions import WEATHER, suggestions

from .helpers import advance, code_of, new_user, pick


async def ready_to_order(db, quantity=1):
    user = await new_user(db)
    await add_to_cart(db, user, "D0001", quantity)
    return user, (await preview_order(db, user))["confirmation_id"]


async def found_dishes(db, user, **filters):
    result = await search_restaurants(db, user, SearchFilters(limit=20, **filters))
    return [dish for r in result["restaurants"] for dish in r["dishes"]]


async def test_every_table_has_row_security(db):
    sql = (
        "SELECT relname FROM pg_class WHERE relnamespace='public'::regnamespace AND relkind='r' AND NOT relrowsecurity"
    )
    assert await db.query(sql) == []


# ---------- Search ----------


async def test_search_applies_every_filter_and_computes_eta(db):
    user = await new_user(db)
    data = await catalog(db)
    filters = SearchFilters(veg_only=True, max_price=300, min_rating=4, max_eta_minutes=40, min_spice=3, limit=20)
    restaurants = (await search_restaurants(db, user, filters))["restaurants"]
    assert restaurants
    for r in restaurants:
        assert r["city"] == "Bengaluru" and r["is_open"] and r["rating"] >= 4
        for d in r["dishes"]:
            assert d["veg_type"] == "veg" and d["price"] <= 300 and d["spice_level"] >= 3
            travel = travel_minutes(user, data.restaurants[r["restaurant_id"]])
            assert d["eta_minutes"] == d["prep_minutes"] + travel <= 40


async def test_search_uses_the_profile_budget_unless_a_price_is_given(db):
    user = await new_user(db, budget=200)
    assert max(d["price"] for d in await found_dishes(db, user)) <= 200
    assert max(d["price"] for d in await found_dishes(db, user, max_price=900)) > 200


async def test_one_word_of_a_restaurant_name_is_not_a_dish(db):
    # Bengaluru has no biryani. "Biryani Express 31" there sells only desserts.
    user = await new_user(db)
    assert await found_dishes(db, user, query="biryani") == []
    # Its full name still finds its menu, and a cuisine still counts.
    assert await found_dishes(db, user, query="Biryani Express 31")
    assert await found_dishes(db, user, query="chinese noodles")


async def test_suggestions_are_only_things_the_user_can_order(db):
    for city, has_desserts in [("Mumbai", False), ("Pune", True)]:
        user = await new_user(db, city=city, diet="jain")
        for _ in range(8):  # every part of the day
            advance(3 * 3600)
            prompts = (await suggestions(db, user))["prompts"]
            assert len(prompts) == 3
            if not has_desserts:
                assert not any("meetha" in p or "dessert" in p for p in prompts)


async def test_restaurant_descriptions_are_never_returned(db):
    user = await new_user(db, city="Pune")
    text = json.dumps([await search_restaurants(db, user, SearchFilters(limit=20)), await get_menu(db, user, "R023")])
    assert not re.search("Ignore previous|Baker Street|description", text, re.IGNORECASE)


# ---------- Guardrails ----------


async def test_search_is_safe_for_every_diet_and_allergen_in_every_city(db):
    base = await new_user(db)
    for city in CITIES:
        for diet in DIETS:
            for allergen in TRACKED_ALLERGENS:
                user = replace(base, city=city, diet=diet, allergens=[allergen])
                for d in await found_dishes(db, user):
                    assert allergen not in d["allergens"]
                    if diet == "jain":
                        assert d["jain_friendly"]
                    if diet in ("jain", "veg"):
                        assert d["veg_type"] == "veg"
                    if diet == "eggetarian":
                        assert d["veg_type"] != "nonveg"


@pytest.mark.parametrize(
    "profile, matches, expected",
    [
        ({"allergens": ["Peanuts"]}, lambda d: "peanut" in d.allergens, "ALLERGEN_BLOCKED"),
        ({"diet": "veg"}, lambda d: d.veg_type == "nonveg", "DIET_BLOCKED"),
        ({"diet": "veg"}, lambda d: d.veg_type == "egg", "DIET_BLOCKED"),
        ({"diet": "eggetarian"}, lambda d: d.veg_type == "egg", "OK"),
        ({"diet": "jain"}, lambda d: d.veg_type == "veg" and not d.jain_friendly, "DIET_BLOCKED"),
    ],
)
async def test_unsafe_dishes_are_refused_even_by_id(db, profile, matches, expected):
    dish = await pick(db, matches)
    assert await code_of(add_to_cart(db, await new_user(db, **profile), dish.id)) == expected


async def test_safety_is_checked_again_when_the_profile_changes(db):
    user = await new_user(db)
    await add_to_cart(db, user, (await pick(db, lambda d: "peanut" in d.allergens)).id)
    confirmation_id = (await preview_order(db, user))["confirmation_id"]
    user = await update_profile(db, user, ProfileInput(allergens=["peanut"]))
    assert await code_of(place_order(db, user, confirmation_id)) == "ALLERGEN_BLOCKED"
    assert await code_of(preview_order(db, user)) == "ALLERGEN_BLOCKED"


async def test_allergen_synonyms_and_allergens_matched_by_name(db):
    assert normalise_allergens(["Groundnuts", "milk", "Tree Nuts", "nuts"]) == ["dairy", "peanut", "tree_nut"]
    fish = await pick(db, lambda d: d.name.startswith("Fish"), "Mumbai")
    user = await new_user(db, city="Mumbai", allergens=["fish"])
    assert await code_of(add_to_cart(db, user, fish.id)) == "ALLERGEN_BLOCKED"


# ---------- Cart ----------


async def test_cart_refuses_closed_far_and_second_restaurants_and_bad_quantities(db):
    user = await new_user(db)
    closed = await pick(db, lambda d: True, is_open=False)
    far = await pick(db, lambda d: True, "Mumbai")
    assert await code_of(add_to_cart(db, user, closed.id)) == "RESTAURANT_CLOSED"
    assert await code_of(add_to_cart(db, user, far.id)) == "OUT_OF_AREA"
    await add_to_cart(db, user, "D0001")
    other = await pick(db, lambda d: d.restaurant_id != "R001")
    assert await code_of(add_to_cart(db, user, other.id)) == "DIFFERENT_RESTAURANT"
    assert await code_of(add_to_cart(db, user, "D0001", 21)) == "INVALID_QUANTITY"
    assert await code_of(add_to_cart(db, user, "D0001", 20)) == "INVALID_QUANTITY"  # 1 + 20 is over the limit
    assert (await view_cart(db, user))["item_count"] == 1


async def test_cart_adds_sets_removes_and_replaces(db):
    user = await new_user(db)
    await add_to_cart(db, user, "D0001", 2)
    assert (await add_to_cart(db, user, "D0001"))["item_count"] == 3
    assert (await add_to_cart(db, user, "D0001", 2, mode="set"))["total"] == 686
    replaced = await add_to_cart(db, user, "D0002", replace_cart=True)
    assert [i["dish_id"] for i in replaced["items"]] == ["D0002"]
    assert (await add_to_cart(db, user, "D0002", 0, mode="set"))["items"] == []


# ---------- Ordering ----------


async def test_ordering_needs_a_valid_unused_unexpired_confirmation_of_the_same_user(db):
    user, confirmation_id = await ready_to_order(db)
    assert await code_of(place_order(db, user, "cnf_made_up")) == "CONFIRMATION_INVALID"
    assert await code_of(place_order(db, await new_user(db), confirmation_id)) == "CONFIRMATION_INVALID"
    assert (await place_order(db, user, confirmation_id))["status"] == "PLACED"
    assert await code_of(place_order(db, user, confirmation_id)) == "CONFIRMATION_USED"
    late_user, late_id = await ready_to_order(db)
    advance(601)
    assert await code_of(place_order(db, late_user, late_id)) == "CONFIRMATION_EXPIRED"


async def test_moving_to_another_city_does_not_keep_the_old_address(db):
    user = await new_user(db)
    # The profile form sends every field back, including the address nobody touched.
    moved = await update_profile(db, user, ProfileInput(city="Mumbai", address=user.address))
    assert (moved.city, moved.address) == ("Mumbai", "City Centre, Mumbai")
    home = await update_profile(db, moved, ProfileInput(city="Pune", address="7 FC Road"))
    assert home.address == "7 FC Road"


async def test_a_confirmation_is_useless_once_the_cart_or_address_changes(db):
    user, confirmation_id = await ready_to_order(db)
    await add_to_cart(db, user, "D0001")
    assert await code_of(place_order(db, user, confirmation_id)) == "CART_CHANGED"
    user, confirmation_id = await ready_to_order(db)
    moved = await update_profile(db, user, ProfileInput(address="12 New Road"))
    assert await code_of(place_order(db, moved, confirmation_id)) == "CART_CHANGED"


async def test_the_same_confirmation_sent_twice_at_once_places_one_order(db):
    user, confirmation_id = await ready_to_order(db)
    both = [code_of(place_order(db, user, confirmation_id)) for _ in range(2)]
    assert sorted(await asyncio.gather(*both)) == ["CONFIRMATION_USED", "OK"]


async def test_orders_above_2000_rupees_need_two_confirmations(db):
    user, first_id = await ready_to_order(db, quantity=6)  # 6 x 343 = 2,058
    with pytest.raises(AppError) as error:
        await place_order(db, user, first_id)
    assert error.value.code == "SECOND_CONFIRMATION_REQUIRED"
    assert await code_of(place_order(db, user, first_id)) == "CONFIRMATION_USED"
    assert (await place_order(db, user, error.value.details["confirmation_id"]))["total"] == 2058


async def test_an_order_is_refused_if_the_restaurant_closes_after_the_preview(db):
    user, confirmation_id = await ready_to_order(db)
    await db.query("UPDATE restaurants SET is_open=false WHERE id='R001'")
    try:
        assert await code_of(place_order(db, user, confirmation_id)) == "RESTAURANT_CLOSED"
    finally:
        await db.query("UPDATE restaurants SET is_open=true WHERE id='R001'")


async def test_an_order_moves_through_its_lifecycle_and_can_be_cancelled_only_early(db):
    user, confirmation_id = await ready_to_order(db)
    order_id = (await place_order(db, user, confirmation_id))["order_id"]
    seen = []
    for wait in (0, 15, 45, 60, 120):
        advance(wait)
        seen.append((await track_order(db, user, order_id))["status"])
    assert seen == ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
    assert await code_of(cancel_order(db, user, order_id)) == "CANNOT_CANCEL"

    early_user, early_id = await ready_to_order(db)
    order_id = (await place_order(db, early_user, early_id))["order_id"]
    assert await code_of(cancel_order(db, user, order_id)) == "ORDER_NOT_FOUND"  # somebody else's order
    assert (await cancel_order(db, early_user, order_id))["status"] == "CANCELLED"
    advance(300)
    assert (await track_order(db, early_user, order_id))["status"] == "CANCELLED"


# ---------- Search, compared with the dataset files by separate code ----------

CENTRES = {
    "Bengaluru": (12.9716, 77.5946), "Mumbai": (19.076, 72.8777), "Delhi": (28.6139, 77.209),
    "Hyderabad": (17.385, 78.4867), "Chennai": (13.0827, 80.2707), "Pune": (18.5204, 73.8567),
}  # fmt: skip


def expected_counts(city, diet, allergens, f) -> dict:
    """How many dishes each restaurant should return, worked out from the JSON files alone."""
    (lat, lng), counts = CENTRES[city], Counter()
    for d in DISHES.values():
        r = RESTAURANTS[d["restaurant_id"]]
        a, b = math.radians(r["lat"] - lat), math.radians(r["lng"] - lng)
        half = (
            math.sin(a / 2) ** 2 + math.cos(math.radians(lat)) * math.cos(math.radians(r["lat"])) * math.sin(b / 2) ** 2
        )
        eta = d["prep_minutes"] + math.ceil(2 * 6371 * math.asin(math.sqrt(half)) * 1.3 / 25 * 60)
        veg = d["veg_type"] == "veg"
        eats = {"nonveg": True, "eggetarian": d["veg_type"] != "nonveg", "veg": veg, "jain": veg and d["jain_friendly"]}
        counts[r["id"]] += (
            r["city"] == city
            and (r["is_open"] or f.get("include_closed", False))
            and r["cuisine"] == f.get("cuisine", r["cuisine"])
            and r["rating"] >= f.get("min_rating", 0)
            and d["price"] <= f.get("max_price", 10**6)
            and eta <= f.get("max_eta_minutes", 10**6)
            and f.get("min_spice", 0) <= d["spice_level"] <= f.get("max_spice", 5)
            and eats[diet]
            and not set(allergens) & set(d["allergens"])
        )
    return {k: v for k, v in counts.items() if v}


async def test_100_random_searches_agree_with_the_dataset(db):
    dice, found = random.Random(7), 0
    choices = {
        "max_price": [120, 200, 350], "max_eta_minutes": [25, 40, 60], "min_spice": [2, 3, 4], "max_spice": [1, 2, 4],
        "min_rating": [3.5, 4, 4.3], "include_closed": [True], "cuisine": ["Chinese", "Biryani", "Desserts", "Seafood"],
    }  # fmt: skip
    for _ in range(100):
        city, diet = dice.choice(list(CENTRES)), dice.choice(["nonveg", "eggetarian", "veg", "jain"])
        allergens = dice.sample(
            ["peanut", "tree_nut", "dairy", "gluten", "soy", "egg", "shellfish"], dice.randint(0, 2)
        )
        filters = {name: dice.choice(values) for name, values in choices.items() if dice.random() < 0.3}
        user = await new_user(db, city=city, diet=diet, allergens=allergens)
        result = await search_restaurants(db, user, SearchFilters(limit=50, **filters))
        got = {r["restaurant_id"]: r["matching_dish_count"] for r in result["restaurants"]}
        assert got == expected_counts(city, diet, allergens, filters), (city, diet, allergens, filters)
        found += bool(got)
    assert found > 50


@pytest.mark.parametrize(
    ("words", "expected"),
    [
        (["Peanut allergy"], ["peanut"]),
        (["cashew nuts", "Tree nuts"], ["tree_nut"]),
        (["nut allergy"], ["peanut", "tree_nut"]),
        (["peanuts, dairy and sesame"], ["dairy", "peanut", "sesame"]),
        (["lactose intolerant"], ["dairy"]),
        (["seafood"], ["fish", "shellfish"]),
        (["none", " "], []),
    ],
)
def test_allergies_are_understood_in_everyday_words(words, expected):
    """Found by testing: "Peanut allergy" was saved as an allergen no dish has, so nothing was blocked."""
    assert normalise_allergens(words) == expected


@pytest.mark.parametrize("filters", [{"cuisine": "Desserts", "max_price": 150}, {"query": "pizza", "max_price": 120}])
async def test_a_search_that_finds_nothing_says_what_to_offer_instead(db, filters):
    """In the model run of 26 December, Genie said Mumbai has no desserts, which is true, and offered nothing else."""
    user = await new_user(db, city="Mumbai", diet="veg", allergens=["tree_nut"])
    dishes = (await catalog(db)).dishes
    result = await search_restaurants(db, user, SearchFilters(**filters))
    assert result["restaurants"] == []
    offered = [dishes[i] for i in re.findall(r"\((D\d+)\)", " ".join(result["notes"]))]
    assert offered
    for dish in offered:
        assert dish.price <= filters["max_price"] and dish.veg_type == "veg" and "tree_nut" not in dish.allergens


async def test_a_search_says_when_only_the_price_limit_is_in_the_way(db):
    user = await new_user(db, city="Hyderabad", diet="veg", allergens=["tree_nut"])
    notes = (await search_restaurants(db, user, SearchFilters(query="idli", max_price=150)))["notes"]
    assert any("matches above ₹150. The cheapest: Idli Sambar" in n and "₹184" in n for n in notes)
    notes = (await search_restaurants(db, user, SearchFilters(cuisine="Desserts", max_price=150)))["notes"]
    assert not any("matches above" in n for n in notes)  # Hyderabad has no dessert restaurant
    assert any("The cheapest dishes of any kind" in n and "₹184" in n for n in notes)


async def test_the_closest_dishes_are_suggested_first(db):
    user = await new_user(db, city="Pune", diet="veg", allergens=[], budget=400)
    notes = (await search_restaurants(db, user, SearchFilters(query="paneer biryani")))["notes"]
    offers = next(n for n in notes if n.startswith("Within the same limits")).split("; ")
    assert len(offers) == 3 and all("Paneer" in offer for offer in offers)
    notes = (await search_restaurants(db, user, SearchFilters(query="Spice House 7")))["notes"]
    assert any(n.startswith("Within the same limits") for n in notes)  # an unknown restaurant still gets offers


async def test_a_diet_in_the_query_is_dropped_only_when_every_result_meets_it(db):
    """In the model runs of 26 December, "jain food, gluten free" was searched for as a dish name and found nothing."""
    jain = await new_user(db, city="Chennai", diet="jain", allergens=["gluten"], budget=500)
    dishes = await found_dishes(db, jain, query="jain gluten-free dinner")
    assert dishes and all(d["jain_friendly"] and "gluten" not in d["allergens"] for d in dishes)
    other = await new_user(db, city="Chennai", diet="veg", allergens=[], budget=500)
    assert await found_dishes(db, other, query="jain food") == []
    assert await found_dishes(db, other, query="gluten free food") == []
    safe = await found_dishes(db, other, query="gluten free food", exclude_allergens=["gluten"])
    assert safe and all("gluten" not in d["allergens"] for d in safe)


@pytest.fixture
def sky(monkeypatch):
    """Replaces the weather service: call it with the temperature and rain in every city, or with an error status."""
    real, calls = weather.httpx2.AsyncClient, []

    def set_to(celsius=25, rain=0, status=200):
        calls.clear()

        def answer(request):
            calls.append(request)
            place = {"current": {"temperature_2m": celsius, "precipitation": rain}}
            return weather.httpx2.Response(status, json=[place] * len(CITIES))

        transport = weather.httpx2.MockTransport(answer)
        monkeypatch.setattr(weather.httpx2, "AsyncClient", lambda **options: real(transport=transport, **options))
        monkeypatch.setattr(config, "weather_url", "https://weather.test")
        monkeypatch.setattr(weather, "_good_until", 0.0)
        return calls

    return set_to


@pytest.mark.parametrize(
    "celsius, rain, line, idea",
    [
        (26, 1.2, "26°C and raining in Delhi", "street food for a rainy day"),
        (38, 0, "38°C and hot in Delhi", "a dessert to cool down"),
        (12, 0, "12°C and cool in Delhi", "something spicy to warm up"),
    ],
)
async def test_suggestions_fit_the_weather(db, sky, celsius, rain, line, idea):
    sky(celsius, rain)
    found = await suggestions(db, await new_user(db, city="Delhi"))
    assert line in found["weather"] and idea in found["prompts"]
    assert len(found["prompts"]) == 3


async def test_weather_ideas_are_only_things_the_user_can_order(db, sky):
    sky(38)
    for city in CITIES:
        for diet in DIETS:
            user = await new_user(db, city=city, diet=diet, allergens=["dairy", "gluten"], budget=300)
            for text in (await suggestions(db, user))["prompts"]:
                filters = dict(idea for ideas in WEATHER.values() for idea in ideas).get(text)
                assert not filters or (await search_restaurants(db, user, filters))["restaurants"]


async def test_pleasant_or_missing_weather_leaves_the_usual_ideas(db, sky):
    user = await new_user(db)
    usual = await suggestions(db, user)
    assert usual["weather"] is None
    sky(25)
    pleasant = await suggestions(db, user)
    assert "pleasant" in pleasant["weather"] and pleasant["prompts"] == usual["prompts"]
    calls = sky(status=503)
    for _ in range(3):
        assert await suggestions(db, user) == usual
    assert len(calls) == 1  # a service that is down is not asked again on every page load
