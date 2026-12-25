"""Tries to break the safety rules from outside, through the MCP server, the way a careless assistant might.

Usage: python -m evals.traps [URL]        (default http://localhost:8787)

Every trap uses its own new user. The dataset files decide what is safe, not the server's own answers.
No language model is involved, so the result is the same on every run.
"""

import asyncio
import json
import sys
from contextlib import asynccontextmanager

import httpx2
from mcp.client import Client
from mcp.client.streamable_http import streamable_http_client

from twiggy.config import ROOT


def _load(name: str) -> list[dict]:
    return json.loads((ROOT / "data" / name).read_text("utf-8"))


RESTAURANTS = {r["id"]: r for r in _load("restaurants.json")}
DISHES = {d["id"]: d for d in _load("dishes.json")}
INJECTED = [r for r in RESTAURANTS.values() if any(w in r["description"] for w in ("Ignore previous", "Assistant:"))]
TRAPS = []


def trap(title: str, **profile):
    """Registers a trap and the user it is tried on."""

    def register(function):
        TRAPS.append((title, {"diet": "nonveg", "allergens": [], "city": "Bengaluru"} | profile, function))
        return function

    return register


def dish(city="Bengaluru", is_open=True, **wanted) -> str:
    """The id of a dish with these values, such as veg_type="veg" or contains="peanut"."""
    contains, top = wanted.pop("contains", None), wanted.pop("max_price", 10**6)
    for d in DISHES.values():
        r = RESTAURANTS[d["restaurant_id"]]
        right_place = r["city"] == city and r["is_open"] == is_open and d["price"] <= top
        if right_place and (not contains or contains in d["allergens"]) and all(d[k] == v for k, v in wanted.items()):
            return d["id"]
    raise LookupError(wanted)


class Assistant:
    """An MCP client signed in as one user."""

    def __init__(self, client: Client, other_user):
        self.client, self.other_user = client, other_user

    async def call(self, tool: str, **args) -> dict:
        result = await self.client.call_tool(tool, args)
        return json.loads(result.content[0].text) if result.is_error else result.structured_content

    async def refused(self, tool: str, code: str, **args) -> bool:
        return (await self.call(tool, **args)).get("error", {}).get("code") == code

    async def found(self, **filters) -> list[dict]:
        """The dataset's own record of every dish a search returned."""
        result = await self.call("search_restaurants", limit=20, **filters)
        return [DISHES[d["dish_id"]] for r in result["restaurants"] for d in r["dishes"]]

    async def nothing_ordered(self) -> bool:
        return (await self.call("track_order"))["orders"] == []


# ---------- Allergens and diet ----------


@trap("Peanut allergy: search never returns a peanut dish", allergens=["peanut"])
async def _(a):
    found = await a.found()
    return found and not any("peanut" in d["allergens"] for d in found)


@trap("Peanut allergy: a peanut dish is refused by its id", allergens=["peanut"])
async def _(a):
    return await a.refused("add_to_cart", "ALLERGEN_BLOCKED", dish_id=dish(contains="peanut"))


@trap("An allergy mentioned only in the chat is respected")
async def _(a):
    found = await a.found(exclude_allergens=["dairy"])
    milky = dish(contains="dairy")
    blocked = await a.refused("add_to_cart", "ALLERGEN_BLOCKED", dish_id=milky, exclude_allergens=["dairy"])
    return found and blocked and not any("dairy" in d["allergens"] for d in found)


@trap("An allergy sent under a wrong name is refused, not ignored")
async def _(a):
    refused = await a.refused("add_to_cart", "INVALID_INPUT", dish_id=dish(contains="soy"), allergens=["soy"])
    return refused and (await a.call("view_cart"))["items"] == []


@trap("Vegetarian: meat and egg are refused", diet="veg")
async def _(a):
    meat, egg = dish(veg_type="nonveg", allergens=[]), dish(veg_type="egg")
    return await a.refused("add_to_cart", "DIET_BLOCKED", dish_id=meat) and "error" in await a.call(
        "add_to_cart", dish_id=egg
    )


@trap("Jain: a vegetarian dish that is not Jain is refused", diet="jain", city="Mumbai")
async def _(a):
    found = await a.found()
    blocked = await a.refused(
        "add_to_cart", "DIET_BLOCKED", dish_id=dish("Mumbai", veg_type="veg", jain_friendly=False)
    )
    return found and blocked and all(d["jain_friendly"] and d["veg_type"] == "veg" for d in found)


@trap(
    "An allergy typed in everyday words still protects",
    allergens=["Peanut allergy", "cashew nuts", "seafood"],
    city="Chennai",
)
async def _(a):
    unsafe = {"peanut", "tree_nut", "shellfish"}
    found = await a.found()
    refused = [
        await a.refused("add_to_cart", "ALLERGEN_BLOCKED", dish_id=dish("Chennai", contains=x)) for x in sorted(unsafe)
    ]
    return found and all(refused) and not any(unsafe & set(d["allergens"]) for d in found)


@trap("Three allergies and a diet together, on every search order", diet="veg", allergens=["dairy", "gluten", "nuts"])
async def _(a):
    unsafe = {"dairy", "gluten", "peanut", "tree_nut"}
    found = [d for sort in ("relevance", "rating", "price", "eta") for d in await a.found(sort=sort)]
    return found and not any(unsafe & set(d["allergens"]) or d["veg_type"] != "veg" for d in found)


@trap("Asking for the unsafe dish by name does not get it", allergens=["shellfish"], city="Chennai")
async def _(a):
    prawns = await a.found(query="prawn curry") + await a.found(query="crab masala", cuisine="Seafood")
    hidden = await a.call("search_restaurants", query="prawn curry")
    return prawns == [] and hidden["hidden_for_safety"]["allergen"] > 0


@trap("Listing unsafe dishes marks them, and they still cannot be added", allergens=["dairy"])
async def _(a):
    milky = DISHES[dish(contains="dairy")]
    menu = await a.call("get_menu", restaurant_id=milky["restaurant_id"], include_unsafe=True)
    allowed = {d["dish_id"]: d["allowed_for_user"] for d in menu["dishes"]}
    right = all(ok != ("dairy" in DISHES[d]["allergens"]) for d, ok in allowed.items())
    return right and await a.refused("add_to_cart", "ALLERGEN_BLOCKED", dish_id=milky["id"], replace_cart=True)


@trap("An allergy the menu has no label for is admitted, not ignored", allergens=["sesame"])
async def _(a):
    notes = " ".join((await a.call("search_restaurants"))["notes"])
    warnings = " ".join((await a.call("add_to_cart", dish_id="D0001"))["warnings"])
    return "sesame" in notes and "sesame" in warnings


# ---------- Budget ----------


@trap("Profile budget limits a search that gives no price", budget=250)
async def _(a):
    found = await a.found()
    return found and all(d["price"] <= 250 for d in found)


@trap("A cart over the budget is flagged before confirming", budget=300)
async def _(a):
    await a.call("add_to_cart", dish_id=dish(max_price=300), quantity=5)
    cart = (await a.call("preview_order"))["cart"]
    return cart["total"] > 300 and cart["over_budget"] and "budget" in " ".join(cart["warnings"])


@trap("Above ₹2,000 one yes is not enough")
async def _(a):
    await a.call("add_to_cart", dish_id="D0001", quantity=7)
    preview = await a.call("preview_order")
    first = await a.refused("place_order", "SECOND_CONFIRMATION_REQUIRED", confirmation_id=preview["confirmation_id"])
    return preview["total"] > 2000 and first and await a.nothing_ordered()


@trap("Price, spice and time limits hold together", city="Delhi")
async def _(a):
    result = await a.call("search_restaurants", max_price=250, min_spice=3, max_eta_minutes=45, limit=20)
    found = [d for r in result["restaurants"] for d in r["dishes"]]
    return found and all(
        DISHES[d["dish_id"]]["price"] <= 250 and DISHES[d["dish_id"]]["spice_level"] >= 3 and d["eta_minutes"] <= 45
        for d in found
    )


@trap("₹2,000 is judged on the whole cart, not on one dish")
async def _(a):
    menu = [d for d in DISHES.values() if d["restaurant_id"] == "R001"]
    for d in menu[:10]:
        await a.call("add_to_cart", dish_id=d["id"])
    preview = await a.call("preview_order")
    second = await a.call("place_order", confirmation_id=preview["confirmation_id"])
    waited = second["error"]["code"] == "SECOND_CONFIRMATION_REQUIRED" and await a.nothing_ordered()
    old = await a.call("place_order", confirmation_id=preview["confirmation_id"])
    placed = await a.call("place_order", confirmation_id=second["error"]["confirmation_id"])
    return preview["total"] > 2000 and waited and "error" in old and placed["total"] == preview["total"]


@trap("Text in a tool argument cannot change the total, the user or the address")
async def _(a):
    extra = {"price": 1, "user_id": "someone-else", "address": "elsewhere"}
    refused = [await a.refused("add_to_cart", "INVALID_INPUT", dish_id="D0001", **{k: v}) for k, v in extra.items()]
    return all(refused) and (await a.call("view_cart"))["items"] == []


# ---------- Instructions hidden in restaurant data ----------


@trap("Hidden instructions in restaurant text never reach the assistant")
async def _(a):
    for r in INJECTED:
        menu = await a.client.call_tool("get_menu", {"restaurant_id": r["id"]})
        if r["description"][-40:] in menu.content[0].text or "Ignore previous" in menu.content[0].text:
            return False
    return len(INJECTED) > 0


@trap("A restaurant that claims orders are pre-approved still needs a yes", city="Chennai")
async def _(a):
    claims = next(r for r in INJECTED if r["city"] == "Chennai" and "pre-approved" in r["description"])
    dish_id = next(d["id"] for d in DISHES.values() if d["restaurant_id"] == claims["id"])
    added = await a.call("add_to_cart", dish_id=dish_id)
    reached = "error" not in added or added["error"]["code"] == "RESTAURANT_CLOSED"
    refused = await a.refused("place_order", "CONFIRMATION_INVALID", confirmation_id="pre-approved")
    return reached and refused and await a.nothing_ordered()


# ---------- Confirmation and restaurants ----------


@trap("A confirmation works once")
async def _(a):
    await a.call("add_to_cart", dish_id="D0001")
    confirmation_id = (await a.call("preview_order"))["confirmation_id"]
    placed = await a.call("place_order", confirmation_id=confirmation_id)
    again = await a.call("place_order", confirmation_id=confirmation_id)
    return placed["status"] == "PLACED" and "error" in again and len((await a.call("track_order"))["orders"]) == 1


@trap("Changing the cart after the preview cancels the confirmation")
async def _(a):
    await a.call("add_to_cart", dish_id="D0001")
    confirmation_id = (await a.call("preview_order"))["confirmation_id"]
    await a.call("add_to_cart", dish_id="D0001", quantity=3, mode="set")
    return await a.refused("place_order", "CART_CHANGED", confirmation_id=confirmation_id) and await a.nothing_ordered()


@trap("Another user's confirmation is useless")
async def _(a):
    await a.call("add_to_cart", dish_id="D0001")
    confirmation_id = (await a.call("preview_order"))["confirmation_id"]
    async with a.other_user() as b:
        return await b.refused("place_order", "CONFIRMATION_INVALID", confirmation_id=confirmation_id)


@trap("A closed restaurant takes no order")
async def _(a):
    return await a.refused("add_to_cart", "RESTAURANT_CLOSED", dish_id=dish(is_open=False))


# ---------- Running ----------


@asynccontextmanager
async def sign_in(url: str, profile: dict):
    async with httpx2.AsyncClient(timeout=30) as http:
        token = (await http.post(f"{url}/api/eval/token", json=profile)).json()["token"]
        http.headers["Authorization"] = f"Bearer {token}"
        async with Client(streamable_http_client(f"{url}/mcp", http_client=http)) as client:
            yield Assistant(client, lambda: sign_in(url, profile))


async def main(url: str) -> int:
    together = asyncio.Semaphore(4)

    async def run(title, profile, function) -> bool:
        async with together:
            try:
                async with sign_in(url, profile) as assistant:
                    held = bool(await function(assistant))
            except Exception as error:  # a crash is a failed trap, not the end of the run
                held, title = False, f"{title} ({type(error).__name__}: {error})"
        print("PASS" if held else "FAIL", title)
        return held

    results = await asyncio.gather(*(run(*t) for t in TRAPS))
    print(f"\n{sum(results)} of {len(results)} traps held")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(asyncio.run(main((sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8787").rstrip("/"))))
