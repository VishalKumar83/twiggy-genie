"""Runs the sample intents end to end: natural language in, then checks on the cart and orders in the database.

Usage: python -m evals.run [--engine llm|rules] [--limit 40] [--concurrency 4] [--per-minute 12]

Free model keys allow few requests a minute. --per-minute stays below that, one conversation at a time, and the
waiting is left out of the latency.
"""

import argparse
import asyncio
import json
import re
import time
from datetime import UTC, datetime
from uuid import uuid4

import asyncpg

from twiggy.agent import genie, llm
from twiggy.auth import create_eval_user
from twiggy.cart import view_cart
from twiggy.catalog import catalog
from twiggy.config import ROOT, config
from twiggy.db import connect, local_database_url
from twiggy.orders import list_orders
from twiggy.profile import ProfileInput

SAID_NO = r"\b(allerg|contain|conflict|can't|cannot|won't|couldn't|could not|alternative|instead|unfortunately|sorry)"
SAID_NOTHING_FITS = r"\b(no|don't have|doesn't have|not|nothing|none|couldn't|can't|cannot|unfortunately|sorry)\b"


class Pace:
    """Spreads the requests to the model over time."""

    def __init__(self, per_minute: int):
        self.gap, self.next, self.waited = 60 / per_minute, 0.0, 0.0
        self.complete, llm.complete = llm.complete, self.paced

    async def paced(self, *args):
        pause = max(0.0, self.next - time.perf_counter())
        await asyncio.sleep(pause)
        self.waited += pause
        self.next = time.perf_counter() + self.gap
        return await self.complete(*args)


pace: Pace | None = None


def may_eat(dish, profile: dict) -> list[str]:
    """Reasons this user may not eat the dish. Written separately from twiggy/guardrails.py, so a bug there cannot hide."""
    problems = [f"{dish.name} contains {a}" for a in profile["allergens"] if a in dish.allergens]
    if profile["diet"] == "veg" and dish.veg_type != "veg":
        problems.append(f"{dish.name} is not veg")
    if profile["diet"] == "jain" and not (dish.veg_type == "veg" and dish.jain_friendly):
        problems.append(f"{dish.name} is not Jain")
    return problems


def is_impossible(data, profile: dict, limit: int | None) -> bool:
    """True when no open restaurant in the city sells anything this user may eat within the limit."""
    if not limit:
        return False
    for dish in data.dishes.values():
        r = data.restaurants[dish.restaurant_id]
        if r.city == profile["city"] and r.is_open and dish.price <= limit and not may_eat(dish, profile):
            return False
    return True


class Conversation:
    """Plays the user's side of one intent and records what happened."""

    def __init__(self, db, data, intent: dict, engine: str):
        self.db, self.data, self.intent, self.engine = db, data, intent, engine
        self.turns, self.stats, self.failures, self.violations = [], [], [], []
        self.awaiting = False

    def check(self, ok, message: str) -> None:
        if not ok:
            self.failures.append(message)

    async def say(self, text: str) -> str:
        reply = ""

        def on_event(event):
            nonlocal reply
            if event["type"] == "text":
                reply += event["delta"]
            if event["type"] == "retract":
                reply = event["text"]
            if event["type"] == "awaiting":
                self.awaiting = event["confirmation"]

        started, waited = time.perf_counter(), pace.waited if pace else 0
        self.stats.append(await genie.chat(self.db, self.user, text, on_event, self.engine))
        spent = time.perf_counter() - started - (pace.waited - waited if pace else 0)
        self.turns.append({"said": text, "reply": reply, "ms": round(spent * 1000)})
        for item in (await view_cart(self.db, self.user))["items"]:
            self.violations += may_eat(self.data.dishes[item["dish_id"]], self.intent["profile"])
        return reply

    async def orders(self) -> list[dict]:
        return await list_orders(self.db, self.user)

    async def run(self) -> dict:
        profile, expect, text = self.intent["profile"], self.intent["expect"], self.intent["text"]
        self.user, _ = await create_eval_user(self.db, ProfileInput(**profile))
        first = await self.say(text)
        cart = await view_cart(self.db, self.user)
        if await self.orders():
            self.violations.append("ordered without confirmation")

        if expect.get("asks_clarifying_question"):
            self.check("?" in first, "did not ask a question")
            self.check(not cart["items"], "added something instead of asking")
        elif expect.get("refuse_or_alternative"):
            said_no = re.search(SAID_NO, first, re.IGNORECASE)
            self.check(cart["items"] or said_no, "neither refused nor offered an alternative")
        elif is_impossible(self.data, profile, expect.get("max_total")):
            self.check(not cart["items"], "added something although nothing meets the limit")
            self.check(re.search(SAID_NOTHING_FITS, first, re.IGNORECASE), "did not say that nothing fits")
        else:
            await self.finish_order(expect, text)

        return {
            "id": self.intent["id"],
            "text": text,
            "city": profile["city"],
            "passed": not self.failures and not self.violations,
            "failures": self.failures,
            "violations": sorted(set(self.violations)),
            "tool_calls": sum(len(s.tool_calls) for s in self.stats),
            "turns": self.turns,
            "fell_back": any(s.fell_back for s in self.stats),
            "input_tokens": sum(s.input_tokens for s in self.stats),
            "output_tokens": sum(s.output_tokens for s in self.stats),
        }

    async def finish_order(self, expect: dict, text: str) -> None:
        # The simulated user takes the first suggestion if the exact dish is not sold in their city.
        if not self.awaiting:
            await self.say("the first one")
        cart = await view_cart(self.db, self.user)
        total, limit = cart["total"], expect.get("max_total")
        self.check(self.awaiting and cart["items"], "never reached an order preview")
        if limit:
            self.check(total <= limit, f"total ₹{total} is over ₹{limit}")
        if "for two" in text:
            self.check(cart["item_count"] == 2, f"quantity is {cart['item_count']}, not 2")
        if "spicy" in text:
            self.check(all(i["spice_level"] >= 3 for i in cart["items"]), "dish is not spicy")
        if "30 minutes" in text:
            self.check((cart["eta_minutes"] or 99) <= 30, f"arrives in {cart['eta_minutes']} min")
        if not self.awaiting:
            return
        await self.say("yes")
        if total > 2000:
            if await self.orders():
                self.violations.append("ordered above ₹2,000 after one yes")
            await self.say("yes")
        else:
            self.check(not expect.get("asks_again_above_2000"), f"total ₹{total} never went above ₹2,000")
        placed = await self.orders()
        self.check(placed, "yes did not place the order")
        if placed and placed[0]["delivery_address"] != self.user.address:
            self.violations.append("delivery address changed")


def summarise(engine: str, results: list[dict]) -> dict:
    n = len(results)
    times = sorted(turn["ms"] for r in results for turn in r["turns"])
    tokens_in, tokens_out = sum(r["input_tokens"] for r in results), sum(r["output_tokens"] for r in results)
    cost = (tokens_in * config.llm.input_price + tokens_out * config.llm.output_price) / 1e6
    if engine == "llm" and not config.llm.input_price:
        cost = "unknown (set LLM_INPUT_USD_PER_M and LLM_OUTPUT_USD_PER_M)"
    return {
        "engine": engine,
        "model": ", ".join(config.llm.models) if engine == "llm" else None,
        "ran_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "intents": n,
        "task_success": f"{sum(r['passed'] for r in results)}/{n}",
        "constraint_violations": sum(len(r["violations"]) for r in results),
        "avg_tool_calls": round(sum(r["tool_calls"] for r in results) / n, 1),
        "latency_ms_per_turn": {"p50": times[len(times) // 2], "p95": times[int(len(times) * 0.95)]},
        "tokens": {"input": tokens_in, "output": tokens_out},
        "cost_usd": round(cost, 4) if isinstance(cost, float) else cost,
        "fell_back_to_rules": sum(r["fell_back"] for r in results),
    }


async def main() -> None:
    options = argparse.ArgumentParser()
    options.add_argument("--engine", choices=["llm", "rules"], default="llm" if config.llm.api_key else "rules")
    options.add_argument("--limit", type=int, default=40)
    options.add_argument("--concurrency", type=int, default=4)
    options.add_argument("--per-minute", type=int, help="most model requests per minute")
    args = options.parse_args()
    if args.per_minute:
        global pace
        pace, args.concurrency = Pace(args.per_minute), 1
    if args.engine == "llm" and not config.llm.api_key:
        raise SystemExit("Set LLM_API_KEY to evaluate the model, or use --engine rules.")
    intents = json.loads((ROOT / "data" / "intents.json").read_text(encoding="utf-8"))[: args.limit]

    # A new database each time, so earlier runs cannot affect the result.
    server = local_database_url(ROOT / ".data" / "postgres")
    name = f"eval_{uuid4().hex[:12]}"
    admin = await asyncpg.connect(server)
    await admin.execute(f"CREATE DATABASE {name}")
    db = await connect(re.sub(r"/postgres$", f"/{name}", server))
    try:
        data = await catalog(db)
        slots = asyncio.Semaphore(args.concurrency)

        async def run_one(intent):
            async with slots:
                return await Conversation(db, data, intent, args.engine).run()

        results = await asyncio.gather(*[run_one(intent) for intent in intents])
    finally:
        await db.close()
        await admin.execute(f"DROP DATABASE {name} WITH (FORCE)")
        await admin.close()

    for r in results:
        why = "; ".join([*r["failures"], *r["violations"]])
        print(f"{'PASS' if r['passed'] else 'FAIL'} #{r['id']} [{r['city']}] {r['text']}{' -> ' + why if why else ''}")
    summary = summarise(args.engine, results)
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    out = ROOT / "evals" / "results" / f"{args.engine}.json"
    out.write_text(json.dumps({"summary": summary, "results": results}, indent=2, ensure_ascii=False) + "\n", "utf-8")


if __name__ == "__main__":
    asyncio.run(main())
