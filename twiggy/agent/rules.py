"""A keyword planner over the same MCP tools. It runs when no model key is set or every model is down,
so ordering keeps working. It understands common English and Hinglish requests, not free conversation."""

import re
from dataclasses import dataclass
from math import inf

from ..cart import MAX_QUANTITY
from ..catalog import Restaurant, catalog
from ..profile import other_city
from .language import is_yes, without_allergy_words

NUMBERS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "ek": 1, "teen": 3, "char": 4, "chaar": 4, "paanch": 5, "panch": 5, "chhe": 6,
}  # fmt: skip
HUNDREDS = {
    "ek": 100, "dedh": 150, "do": 200, "dhai": 250, "teen": 300, "char": 400, "chaar": 400, "paanch": 500,
    "panch": 500,
}  # fmt: skip
NOT_THIS = r"ye nahi|yeh nahi|not this|not that|not these|something else|kuch aur"
POSITIONS = {
    "1": 0, "first": 0, "pehla": 0, "2": 1, "second": 1, "doosra": 1, "3": 2, "third": 2, "teesra": 2,
}  # fmt: skip
CUISINES = {
    r"\bchinese\b": "Chinese",
    r"\bsouth indian\b": "South Indian",
    r"\b(north indian|punjabi)\b": "North Indian",
    r"\b(street food|chaat|snacks?)\b": "Street Food",
    r"\b(healthy|light|halka)\b": "Healthy",
    r"\bseafood\b": "Seafood",
    r"\b(desserts?|sweets?|meetha|meethi|mitha|mithai)\b": "Desserts",
}
SEAFOOD = {"prawn", "crab", "fish"}
CHEAPER = "cheap|cheaper|cheapest|sasta|sasti|saste|less expensive"
SHOW_CART = r"\b(what|show|see|view|check|is|kya)\b.*\bcart\b|\bcart\b.*\b(dikhao|dikha do|kya)\b"
EMPTY_CART = r"\b(clear|empty|khali)\b.*\bcart\b|\bcart\b.*\b(clear|khali)\b|\bremove (everything|all)\b|\bstart over\b"
NOT_DISH_WORDS = {"veg", "special", "combo", "large", "regular", "coastal", "bowl"}


def tokens(text: str) -> list[str]:
    words = re.findall(r"[a-z]+", text.lower())
    return [w[:-1] if len(w) > 3 and w.endswith("s") else w for w in words]


@dataclass
class Request:
    """What a message asks for."""

    terms: list[str]  # words that appear in dish names
    cuisine: str | None
    quantity: int | None
    limit: int | None  # rupees
    eta: int | None  # minutes
    mild: bool
    spicy: bool


def understand(message: str, vocabulary: set[str]) -> Request:
    text = f" {message.lower()} "
    # "dhai sau tak" is "up to 250".
    text = re.sub(r"\b(ek|dedh|do|dhai|teen|chaa?r|paa?nch) sau\b", lambda m: str(HUNDREDS[m[1]]), text)

    def take(pattern: str) -> int | None:
        """Finds a number and removes it, so "in 30 minutes" is not also read as a quantity."""
        nonlocal text
        match = re.search(pattern, text)
        if not match:
            return None
        text = text[: match.start()] + " " + text[match.end() :]
        return int(match[1])

    eta = take(r"(?:\b(?:in|within|under)\s+)?(\d{1,3})\s*(?:minutes?|mins?)\b")
    limit = take(r"\b(?:under|below|less than|within|up ?to|max(?:imum)?)\s*(?:rs\.?|₹|inr)?\s*(\d{2,5})\b")
    if limit is None:
        limit = take(
            r"(\d{2,5})\s*(?:rs\.?|rupees|rupaye|rupay|rupaiye|₹)?\s*(?:se kam|se neeche|se niche|ke andar|ke under|tak|or less)"
        )
    # Words about what to avoid must not be read as dishes to look for.
    text = without_allergy_words(text)
    text = re.sub(r"\b(?:no|without|allergic to|bina)\s+\w+|\b\w+[\s-]free\b", " ", text)  # "no onion" too

    mild = bool(
        re.search(
            r"\b(less spicy|not (?:too )?spicy|mild|kam (?:teekha|tikha|mirchi?)|mirchi? kam|(?:teekha|tikha) (?:kam|nahi|mat))\b",
            text,
        )
    )
    spicy = not mild and bool(re.search(r"\b(spicy|teekha|tikha|fiery)\b", text))
    words = tokens(text)
    digits = re.search(r"\bx? ?(\d{1,2})x?\b", text)  # "4", "x4" and "4x"
    quantity = int(digits[1]) if digits else next((NUMBERS[w] for w in words if w in NUMBERS), None)
    # "do" is two in "do dosa chahiye", but not in "kar do" or "what do you have".
    two = re.search(r"(?<!kar )(?<!mangwa )(?<!bhej )(?<!de )\bdo ([a-z]+)", text)
    make_two = re.search(r"\bdo (?:kar ?do|plates?|logon)\b", text)  # "isko do kar do", "do plate"
    if quantity is None and (make_two or two and dish_words(tokens(two[1]), vocabulary)):
        quantity = 2
    return Request(
        terms=dish_words(words, vocabulary),
        cuisine=next((name for pattern, name in CUISINES.items() if re.search(pattern, text)), None),
        quantity=quantity,
        limit=limit,
        eta=eta,
        mild=mild,
        spicy=spicy,
    )


def limits_in(message: str) -> dict:
    """The price and time limits a message gives, for the planner to respect if the model goes down later."""
    ask = understand(message, set())
    return _given({"price": ask.limit, "eta": ask.eta})


def dish_words(words: list[str], vocabulary: set[str]) -> list[str]:
    return [w for w in dict.fromkeys(words) if w in vocabulary and w not in NOT_DISH_WORDS]


def _best(dishes: list[dict]) -> dict | None:
    return max(dishes, key=lambda d: d["rating"], default=None)


async def run(turn, message: str) -> None:
    """Works out what the message asks for and does it with tools."""
    await Planner(turn, message.lower()).run(await catalog(turn.db))


class Planner:
    def __init__(self, turn, text: str):
        self.text, self.user, self.state = text, turn.user, turn.state
        self.call, self.say, self.preview = turn.call, turn.say, turn.preview
        self.options, turn.state.options = turn.state.options, []

    def says(self, words: str) -> bool:
        return bool(re.search(rf"\b({words})\b", self.text))

    async def add(self, dish_id: str, quantity: int, **options) -> bool:
        result = await self.call("add_to_cart", dish_id=dish_id, quantity=quantity, **options)
        if not result.ok:
            self.say(result.data["message"])
        return result.ok

    async def recent_orders(self) -> list[dict]:
        result = await self.call("track_order")
        return result.data["orders"] if result.ok else []

    async def run(self, data) -> None:
        # Things that do not depend on the cart.
        if self.says("cancel"):
            return await self.cancel()
        if self.says("track|status|where is|where's|kahan"):
            return await self.track()
        if self.says("usual"):
            return await self.usual()
        if self.options and is_yes(self.text):  # "yes" to a numbered list: ask which one, keep the list
            self.state.options = self.options
            last = len(self.options)
            return self.say(f"Which one would you like? Reply with a number from 1 to {last}.")
        picked = re.fullmatch(
            r"\W*(?:the |option |number )?(1|2|3|first|second|third|pehla|doosra|teesra)(?: one| wala)?\W*", self.text
        )
        if picked and not self.options:
            self.options = self.offered_by_the_model(data)
        if picked and POSITIONS[picked[1]] < len(self.options):
            option = self.options[POSITIONS[picked[1]]]
            if await self.add(option["dish_id"], option["quantity"], replace_cart=True):
                await self.preview()
            return
        if picked and not picked[1].isdigit():
            kind = self.kind_offered_by_the_model(POSITIONS[picked[1]])
            if not kind:
                return self.say("Which dish would you like? Tell me its name, or a kind of food.")
            self.text = kind  # carry on as if the user had asked for it

        if city := other_city(self.text, self.user.city):
            return self.say(
                f"I'm ordering for you in {self.user.city}. To order in {city}, tap your name at the top and change "
                "your city."
            )

        viewed = await self.call("view_cart")
        self.cart = viewed.data if viewed.ok and viewed.data["items"] else None
        self.vocabulary = {word for dish in data.dishes.values() for word in tokens(dish.name)}
        here = [r for r in data.restaurants.values() if r.city == self.user.city]
        place = next((r for r in here if r.name.lower() in self.text), None)
        # The digits in a name such as "Spice House 7" are not a quantity.
        ask = understand(self.text.replace(place.name.lower(), " ") if place else self.text, self.vocabulary)

        if (ask.quantity or 0) > MAX_QUANTITY:
            return self.say(f"I can add at most {MAX_QUANTITY} of one dish. How many would you like?")

        # Changes to the cart.
        if re.search(SHOW_CART, self.text):
            return await self.preview()
        if re.search(EMPTY_CART, self.text):
            return await self.empty()
        if self.cart and ask.quantity and self.about_the_cart(ask):
            if self.says("more|extra|aur"):
                return await self.set_quantity(ask, self.mentioned(ask)["quantity"] + ask.quantity)
            if self.says("less|fewer|kam"):
                return await self.set_quantity(ask, max(0, self.mentioned(ask)["quantity"] - ask.quantity))
            if self.says("change|make|instead"):
                return await self.set_quantity(ask, ask.quantity)
        if self.cart and self.says("remove|hata|hatao|delete"):
            return await self.remove(ask)
        if self.says("swap|replace|change|instead") or (
            self.cart and (ask.mild or self.says(CHEAPER)) and not ask.terms and not ask.cuisine
        ):
            return await self.swap(ask)

        # "From" with a name nobody has: say so, rather than guess or read its number as a quantity.
        if not place and not ask.cuisine and not ask.terms:
            unknown = re.search(r"\bfrom\s+([a-z][\w' ]*?)\s*(?:[,.?!]|$)", self.text)
            if unknown:
                reason = f'I can\'t find a restaurant called "{unknown[1]}" in {self.user.city}.'
                return await self.offer_closest(reason, [], {}, 1)

        something_to_search = (
            place
            or ask.terms
            or ask.cuisine
            or ask.spicy
            or ask.mild
            or ask.limit
            or ask.eta
            or self.says(f"jain|{CHEAPER}")
        )
        if something_to_search:
            return await self.order(ask, place)
        if self.cart and ask.quantity:
            await self.set_quantity(ask, ask.quantity)
        elif self.cart and self.says("order|checkout|done|yes|confirm"):
            await self.preview()
        elif ask.quantity:
            self.say(f"Which dish would you like {ask.quantity} of?")
        else:
            self.say("What are you in the mood for: something spicy, something light, or a particular dish?")

    def offered_by_the_model(self, data) -> list[dict]:
        """The dishes named in Genie's last message, in order, for "the first one" when the model has since gone down."""
        last = [turn["text"] for turn in self.state.transcript[-2:]]
        if len(last) < 2 or "?" not in last[1] or "Shall I place it" in last[1]:
            return []
        asked, offer = last[0].lower(), last[1].lower()
        found = []
        for r in data.restaurants.values():
            place = re.search(rf"\b{re.escape(r.name.lower())}(?!\w)", offer)
            if not place or r.city != self.user.city:
                continue
            for dish in data.menus[r.id]:
                if at := re.search(rf"\b{re.escape(dish.name.lower())}", offer):
                    found.append((at.start(), -len(dish.name), abs(at.start() - place.start()), dish.id))
        options, end = [], 0
        quantity = (
            understand(asked, {word for dish in data.dishes.values() for word in tokens(dish.name)}).quantity or 1
        )
        for start, length, _, dish_id in sorted(found):  # the longest name at each place, at the nearest restaurant
            if start >= end:
                options.append({"dish_id": dish_id, "quantity": quantity})
                end = start - length
        return options

    def kind_offered_by_the_model(self, position: int) -> str | None:
        """The same for "some street food or something healthy?": the request it stands for, with the earlier limits."""
        last = [turn["text"].lower() for turn in self.state.transcript[-2:]]
        questions = re.findall(r"[^.?!\n]+\?", last[1]) if len(last) == 2 else []
        if not questions:
            return None
        places = {name: at.start() for pattern, name in CUISINES.items() if (at := re.search(pattern, questions[-1]))}
        kinds = sorted(places, key=places.get)
        if position >= len(kinds):
            return None
        asked = understand(last[0], set())
        limits = [f" under {asked.limit}" if asked.limit else "", f" in {asked.eta} minutes" if asked.eta else ""]
        return f"{asked.quantity or 1} {kinds[position].lower()}{''.join(limits)}"

    async def cancel(self) -> None:
        order = next((o for o in await self.recent_orders() if o["can_cancel"]), None)
        if not order:
            return self.say("You have no order that can still be cancelled.")
        done = await self.call("cancel_order", order_id=order["order_id"])
        self.say(f"Your order from {order['restaurant_name']} is cancelled." if done.ok else done.data["message"])

    async def track(self) -> None:
        orders = await self.recent_orders()
        if not orders:
            return self.say("You have no orders yet.")
        status = orders[0]["status"].replace("_", " ").lower()
        self.say(f"Your order from {orders[0]['restaurant_name']} is {status}.")

    async def usual(self) -> None:
        def fits(order):
            named = "from" not in self.text.split() or order["restaurant_name"].lower() in self.text
            return named and order["status"] != "CANCELLED"

        past = next((o for o in await self.recent_orders() if fits(o)), None)
        if not past:
            return self.say("I don't have a past order like that yet. What would you like to eat?")
        for i, item in enumerate(past["items"]):
            if not await self.add(item["dish_id"], item["quantity"], replace_cart=i == 0):
                return
        await self.preview()

    def mentioned(self, ask: Request) -> dict:
        """The cart item the user mentions, or the last one added."""
        items = self.cart["items"]
        return next((i for i in items if set(ask.terms) & set(tokens(i["name"]))), items[-1])

    def about_the_cart(self, ask: Request) -> bool:
        """True if the message names no other dish or kind of food than what is in the cart."""
        in_cart = {word for item in self.cart["items"] for word in tokens(item["name"])}
        return set(ask.terms) <= in_cart and not (ask.cuisine or ask.spicy or ask.mild or ask.limit)

    async def set_quantity(self, ask: Request, quantity: int) -> None:
        if quantity > MAX_QUANTITY:
            return self.say(f"I can add at most {MAX_QUANTITY} of one dish. How many would you like?")
        if await self.add(self.mentioned(ask)["dish_id"], quantity, mode="set"):
            await self.preview()

    async def empty(self) -> None:
        for item in self.cart["items"] if self.cart else []:
            if not await self.add(item["dish_id"], 0, mode="set"):
                return
        self.say("Your cart is empty now. What would you like to order?")

    async def remove(self, ask: Request) -> None:
        if not await self.add(self.mentioned(ask)["dish_id"], 0, mode="set"):
            return
        if len(self.cart["items"]) > 1:
            return await self.preview()
        self.say("Removed. Your cart is empty now. What would you like instead?")

    async def swap(self, ask: Request) -> None:
        if not self.cart:
            return self.say("Your cart is empty. What would you like to order?")
        old, restaurant = self.mentioned(ask), self.cart["restaurant"]
        target = re.search(r"\b(?:for|with|to)\b(.*)$", self.text)
        wanted = dish_words(tokens(target[1]) if target else [], self.vocabulary)
        if ask.limit:
            self.state.limits["price"] = ask.limit
        price, eta = self.state.limits.get("price") or inf, self.state.limits.get("eta") or inf
        cheaper = self.says(CHEAPER)
        others = self.cart["total"] - old["line_total"]

        menu = await self.call("get_menu", restaurant_id=restaurant["restaurant_id"])
        if not menu.ok:
            return self.say(menu.data["message"])
        fitting = [
            d
            for d in menu.data["dishes"]
            if d["dish_id"] != old["dish_id"]
            and set(wanted) <= set(tokens(d["name"]))
            and (not ask.mild or d["spice_level"] < old["spice_level"])
            and (not ask.spicy or d["spice_level"] >= 3)
            and others + d["price"] * old["quantity"] <= price
            and d["eta_minutes"] <= eta
            and (not cheaper or d["price"] < old["unit_price"])
        ]
        if cheaper:  # stay close to what they chose: prawn curry becomes another prawn dish if there is one
            shared = {d["dish_id"]: len(set(tokens(d["name"])) & set(tokens(old["name"]))) for d in fitting}
            fitting = [d for d in fitting if shared[d["dish_id"]] == max(shared.values())]
        new = _best(fitting)
        if not new:
            within = f" within ₹{price}" if price < inf else ""
            return self.say(
                f"{restaurant['name']} has nothing like that{within} for you. Which dish should I look for elsewhere?"
            )
        if await self.add(new["dish_id"], old["quantity"], mode="set") and await self.add(
            old["dish_id"], 0, mode="set"
        ):
            same = cheaper and new["name"] == old["name"]
            self.say(f"Found a cheaper {new['name']}.\n\n" if same else f"Swapped {old['name']} for {new['name']}.\n\n")
            await self.preview()

    async def order(self, ask: Request, place: Restaurant | None) -> None:
        if self.cart and self.says(NOT_THIS):  # "not this, something with paneer": the same order otherwise
            ask.quantity = ask.quantity or self.cart["items"][0]["quantity"]
            ask.limit = ask.limit or self.state.limits.get("price")
            ask.eta = ask.eta or self.state.limits.get("eta")
        quantity = ask.quantity or 1
        per_dish = ask.limit / quantity if ask.limit else None
        adding = bool(self.cart) and self.says("add|also|aur|bhi")
        if not adding:
            self.state.limits = {"price": ask.limit, "eta": ask.eta}

        if place and not ask.terms:  # a restaurant but no dish: take its best one
            if not place.is_open:
                return self.say(
                    f"{place.name} is closed right now. Would you like the same kind of food from somewhere else?"
                )
            menu = await self.call("get_menu", restaurant_id=place.id)
            if not menu.ok:
                return self.say(menu.data["message"])
            limit = per_dish or self.user.budget or inf
            choice = _best([d for d in menu.data["dishes"] if d["price"] <= limit])
            unsafe_hidden = menu.data["hidden_unsafe_dishes"] > 0
        else:
            filters = {
                "query": " ".join([*ask.terms, *([place.name] if place else [])]) or None,
                "cuisine": ask.cuisine,
                "max_price": per_dish,
                "max_eta_minutes": ask.eta,
                "min_spice": 3 if ask.spicy else None,
                "max_spice": 1 if ask.mild else None,
                "sort": "price" if self.says(CHEAPER) else None,
            }
            found = await self.call("search_restaurants", limit=20, **_given(filters))
            if not found.ok:
                return self.say(found.data["message"])
            matches = found.data["restaurants"]
            if adding and matches:
                here = self.cart["restaurant"]
                matches = [r for r in matches if r["restaurant_id"] == here["restaurant_id"]]
                if not matches:
                    return self.say(
                        f"{here['name']} does not have that for you, and one order comes from one restaurant. "
                        "Would you like something else from there?"
                    )
            choice = matches[0]["dishes"][0] if matches else None
            if matches and self.says(CHEAPER):
                choice = min((d for r in matches for d in r["dishes"]), key=lambda d: d["price"])
            unsafe_hidden = any(found.data["hidden_for_safety"].values())

        if choice:
            if await self.add(choice["dish_id"], quantity, replace_cart=not adding):
                await self.preview()
            return
        if unsafe_hidden:
            allergies = ", ".join(self.user.allergens).replace("_", " ")
            rules = f"allergies ({allergies}) or {self.user.diet} diet" if allergies else f"{self.user.diet} diet"
            reason = f"Everything I found for that conflicts with your {rules}, so I won't add it."
        else:
            reason = f"I could not find an open restaurant in {self.user.city} that matches all of that."
        await self.offer_closest(reason, ask.terms, {"max_price": per_dish, "max_eta_minutes": ask.eta}, quantity)

    async def offer_closest(self, reason: str, terms: list[str], limits: dict, quantity: int) -> None:
        """Offers up to three suitable dishes: part of the name, then the same kind of food, then anything that fits."""
        attempts = [{"query": term} for term in terms]
        if SEAFOOD & set(terms):
            attempts.append({"cuisine": "Seafood"})
        for attempt in [*attempts, {}]:
            found = await self.call("search_restaurants", limit=3, **attempt, **_given(limits))
            if found.ok and found.data["restaurants"]:
                for r in found.data["restaurants"]:
                    dish = r["dishes"][0]
                    name = f"{dish['name']} from {r['name']}, ₹{dish['price']}"
                    self.state.options.append({"dish_id": dish["dish_id"], "quantity": quantity, "name": name})
                break
        if not self.state.options:
            return self.say(f"{reason} Would you like to change something?")
        choices = "\n".join(f"{i}. {o['name']}" for i, o in enumerate(self.state.options, 1))
        self.say(f"{reason} The closest I can offer that suits you:\n{choices}\nWould you like one of these?")


def _given(filters: dict) -> dict:
    return {name: value for name, value in filters.items() if value is not None}
