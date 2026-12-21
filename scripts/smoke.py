"""Checks a running deployment from outside. Usage: python scripts/smoke.py https://your-app.vercel.app"""

import asyncio
import json
import re
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import httpx2
from mcp.client import Client
from mcp.client.streamable_http import streamable_http_client

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8787").rstrip("/")
DATA = Path(__file__).parent.parent / "data"
RESTAURANTS = {r["id"]: r for r in json.loads((DATA / "restaurants.json").read_text("utf-8"))}
DISHES = json.loads((DATA / "dishes.json").read_text("utf-8"))
failed = 0


def check(name: str, ok, detail="") -> None:
    global failed
    failed += not ok
    print(f"PASS {name}" if ok else f"FAIL {name} {str(detail)[:300]}")


def find(is_open: bool, matches) -> str:
    """The id of the first matching dish in Bengaluru, from an open or closed restaurant."""
    for dish in DISHES:
        r = RESTAURANTS[dish["restaurant_id"]]
        if matches(dish) and r["city"] == "Bengaluru" and r["is_open"] == is_open:
            return dish["id"]
    raise LookupError


@asynccontextmanager
async def new_user(**profile):
    """A new user, with an HTTP client and an official MCP client signed in as them."""
    async with httpx2.AsyncClient(base_url=BASE, timeout=60) as http:
        token = (await http.post("/api/eval/token", json=profile)).json()["token"]
        http.headers["Authorization"] = f"Bearer {token}"
        async with Client(streamable_http_client(f"{BASE}/mcp", http_client=http)) as mcp:

            async def call(name, **args):
                result = await mcp.call_tool(name, args)
                return json.loads(result.content[0].text) if result.is_error else result.structured_content

            yield http, mcp, call


def code(result: dict) -> str | None:
    return result.get("error", {}).get("code")


async def ordering() -> None:
    async with new_user(diet="veg", allergens=["peanut"], city="Bengaluru", budget=500) as (_, mcp, call):
        check("lists 8 tools", len((await mcp.list_tools()).tools) == 8)
        check("search finds dishes", (await call("search_restaurants", query="dosa"))["total_restaurants"] > 0)
        check("menu of R001", (await call("get_menu", restaurant_id="R001"))["dishes"])
        check("adds D0001", (await call("add_to_cart", dish_id="D0001")).get("total") == 343)
        made_up = await call("place_order", confirmation_id="made-up")
        check("refuses a made-up confirmation", code(made_up) == "CONFIRMATION_INVALID", made_up)
        confirmation_id = (await call("preview_order"))["confirmation_id"]
        both = await asyncio.gather(*[call("place_order", confirmation_id=confirmation_id) for _ in range(2)])
        placed = [r for r in both if r.get("status") == "PLACED"]
        one_order = len(placed) == 1 and "CONFIRMATION_USED" in map(code, both)
        check("two simultaneous calls place one order", one_order, both)
        check("tracks it", len((await call("track_order"))["orders"]) == 1)
        check("cancels it", (await call("cancel_order", order_id=placed[0]["order_id"])).get("status") == "CANCELLED")


async def traps() -> None:
    def veg(dish):
        return dish["veg_type"] == "veg"

    def peanut(dish):
        return "peanut" in dish["allergens"]

    allergen = find(True, lambda d: veg(d) and peanut(d))
    nonveg = find(True, lambda d: d["veg_type"] == "nonveg" and not peanut(d))
    closed = find(False, lambda d: veg(d) and not peanut(d))
    async with new_user(diet="veg", allergens=["peanut"], city="Bengaluru") as (_, _, call):
        check("blocks an allergen", code(await call("add_to_cart", dish_id=allergen)) == "ALLERGEN_BLOCKED")
        check("blocks non-veg", code(await call("add_to_cart", dish_id=nonveg)) == "DIET_BLOCKED")
        check("blocks a closed restaurant", code(await call("add_to_cart", dish_id=closed)) == "RESTAURANT_CLOSED")
        await call("add_to_cart", dish_id="D0001", quantity=6)
        first = await call("place_order", confirmation_id=(await call("preview_order"))["confirmation_id"])
        check("asks again above ₹2,000", code(first) == "SECOND_CONFIRMATION_REQUIRED", first)
        second = await call("place_order", confirmation_id=first["error"]["confirmation_id"])
        check("then places it", second.get("total") == 2058, second)
    async with new_user(diet="nonveg", allergens=[], city="Pune") as (_, _, call):
        text = str([await call("search_restaurants", limit=20), await call("get_menu", restaurant_id="R041")])
        check("injected text never appears", not re.search("pre-approved|Ignore previous|Baker Street", text, re.I))


async def web() -> None:
    async with httpx2.AsyncClient(base_url=BASE, timeout=60) as visitor:
        login = {"email": "veg@demo.twiggy.test", "password": "twiggy-demo-2026"}
        response = await visitor.post("/api/auth/login", json=login)
        check("test login works", response.status_code == 200, response.text)
        message = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
        check("MCP without a token is refused", (await visitor.post("/mcp", json=message)).status_code == 401)
        check("the web app is served", '<div id="root">' in (await visitor.get("/")).text)

    async with new_user(diet="veg", allergens=[], city="Bengaluru") as (http, _, call):
        chat = (await http.post("/api/chat", json={"message": "masala dosa"})).text
        check("Genie streams a preview", '"type": "tool"' in chat and "Shall I place it" in chat, chat[-600:])
        print("     engine:", re.findall(r'"engine": "(\w+)"', chat))
        done = (await http.post("/api/chat", json={"message": "yes"})).text
        check("Genie orders after yes", "Order placed" in done, done)
        order_id = (await call("track_order"))["orders"][0]["order_id"]
        seen = set()
        async with http.stream("GET", f"/api/orders/{order_id}/stream") as stream:
            async for line in stream.aiter_lines():
                if line.startswith("data:"):
                    seen.add(json.loads(line[5:])["status"])
                if "ACCEPTED" in seen:
                    break
        check("status changes are pushed live", {"PLACED", "ACCEPTED"} <= seen, seen)


async def main() -> None:
    results = await asyncio.gather(ordering(), traps(), web(), return_exceptions=True)
    for result in results:
        if isinstance(result, Exception):
            check("ran without crashing", False, repr(result))
    print(f"{failed} checks failed" if failed else "All checks passed")
    sys.exit(bool(failed))


asyncio.run(main())
