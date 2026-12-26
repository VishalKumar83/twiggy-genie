import json
import re

import httpx2
import pytest

from twiggy.agent import genie, llm, rules
from twiggy.agent.language import effective_user, is_no, is_yes, stated_allergens, stated_diet
from twiggy.cart import view_cart
from twiggy.catalog import catalog
from twiggy.config import config
from twiggy.orders import list_orders
from twiggy.suggestions import bowls

from .helpers import advance, new_user, pick


async def talk(db, user, message, engine="rules"):
    """Sends one message. Returns what Genie wrote, and its statistics."""
    events = []
    stats = await genie.chat(db, user, message, events.append, engine)
    text = ""
    for e in events:
        if e["type"] == "text":
            text += e["delta"]
        elif e["type"] == "retract":
            text = e["text"]
    return text, stats


async def order_count(db, user):
    return len(await list_orders(db, user))


# ---------- Language ----------


@pytest.mark.parametrize(
    "text",
    [
        "yes",
        "Yes!",
        "haan",
        "yes please",
        "haan kar do",
        "ok",
        "theek hai",
        "yes place the order",
        "checkout",
        "place order",
    ],
)
def test_a_plain_yes_is_accepted(text):
    assert is_yes(text)


@pytest.mark.parametrize(
    "text",
    ["yes but make it two", "yes 2", "is it spicy?", "not yet", "yesterday", "no", "yes no", "ok what about dessert"],
)
def test_a_mixed_yes_is_not(text):
    assert not is_yes(text)


@pytest.mark.parametrize(
    "text", ["haanji", "bilkul", "order karo", "kardo", "mangwa lo", "chalega", "chalo theek hai", "haan order kardo"]
)
def test_everyday_hinglish_yes_is_accepted(text):
    assert is_yes(text) and not is_no(text)


@pytest.mark.parametrize("text", ["nahi chahiye", "abhi nahi", "cancel karo", "band kardo", "mat mangwao"])
def test_everyday_hinglish_no_is_accepted(text):
    assert is_no(text) and not is_yes(text)


@pytest.mark.parametrize(
    "text",
    ["bilkul nahi", "order mat karo", "haan lekin do", "chalega kya?  aur sasta", "perfect", "ha ha", "karo na 2"],
)
def test_an_unclear_hinglish_reply_never_orders(text):
    assert not is_yes(text)


def test_allergies_and_diet_said_in_chat():
    assert is_no("nahi")
    assert stated_allergens("no peanuts please") == ["peanut"]
    assert stated_allergens("I am allergic to milk, egg and soy") == ["dairy", "egg", "soy"]
    assert stated_allergens("jain food, gluten free") == ["gluten"]
    assert stated_allergens("egg fried rice please") == []
    diets = [stated_diet(t) for t in ("I am vegetarian", "non-vegetarian please", "nonvegetarian", "veg biryani")]
    assert diets == ["veg", None, None, None]


@pytest.mark.parametrize(
    "text, allergens",
    [
        ("I can't eat peanuts", ["peanut"]),
        ("I can’t have dairy", ["dairy"]),  # curly apostrophe, as phone keyboards type it
        ("I don't eat eggs", ["egg"]),
        ("cannot have prawns or lobster", ["shellfish"]),
        ("I am lactose intolerant", ["dairy"]),
        ("intolerant to gluten", ["gluten"]),
        ("peanut allergic hoon", ["peanut"]),
        ("doodh nahi", ["dairy"]),
        ("I can eat anything, peanuts are fine", []),
        # Lists joined with "&", "/" or "+". Before the fix only the first allergen was kept.
        ("allergic to nuts & dairy", ["dairy", "peanut", "tree_nut"]),
        ("no peanuts/milk", ["dairy", "peanut"]),
        ("no egg + fish", ["egg", "fish"]),
        ("I have peanut allergies", ["peanut"]),
        ("allergies: peanuts, dairy", ["dairy", "peanut"]),
        ("allergic to all nuts", ["peanut", "tree_nut"]),
        ("kaju badam nahi", ["tree_nut"]),
        ("I am allergic to seafood", ["fish", "shellfish"]),
        ("allergic to butter", ["dairy"]),
        ("no butter please", []),  # a taste, not an allergy
        ("allergic to sesame and mustard", ["mustard", "sesame"]),  # no labels, but the user is told so
        ("allergic to peanuts and want a biryani", ["peanut"]),
        ("badam milk please", []),  # asking for a dish, not avoiding it
    ],
)
def test_everyday_ways_of_saying_an_allergy(text, allergens):
    assert stated_allergens(text) == allergens


@pytest.mark.parametrize(
    "text, diet",
    [
        ("only veg please", "veg"),
        ("veg only", "veg"),
        ("I'm veg", "veg"),
        ("I eat only veg food", "veg"),
        ("pure-veg", "veg"),
        ("non veg only", None),
        ("non-veg only please", None),
        ("I'm vegan", None),  # vegan is not one of the diets Twiggy knows, so nothing is assumed
        ("veg biryani for 2", None),  # a dish name, not a diet
    ],
)
def test_everyday_ways_of_saying_veg(text, diet):
    assert stated_diet(text) == diet


@pytest.mark.parametrize(
    "word, allergen",
    [
        ("walnuts", "tree_nut"),
        ("pistachios", "tree_nut"),
        ("kaju", "tree_nut"),
        ("mungphali", "peanut"),
        ("shrimps", "shellfish"),
        ("crabs", "shellfish"),
        ("lobsters", "shellfish"),
    ],
)
def test_every_allergy_word_becomes_a_label_the_dataset_uses(word, allergen):
    """Before the fix "walnuts" stayed "walnuts". No dish has that label, so nothing was blocked."""
    assert stated_allergens(f"allergic to {word}") == [allergen]


async def test_an_allergy_said_as_a_plural_is_enforced(db):
    user = await new_user(db)
    nutty = await pick(db, lambda d: "tree_nut" in d.allergens)
    text, _ = await talk(db, user, f"{nutty.name}, I am allergic to walnuts")
    assert "won't add it" in text
    assert (await view_cart(db, user))["items"] == []


async def test_cant_eat_is_enforced_when_ordering(db):
    user = await new_user(db, diet="veg")
    await talk(db, user, "something spicy under 300, I can't eat peanuts")
    cart = await view_cart(db, user)
    assert cart["items"] and "peanut" not in cart["items"][0]["allergens"]


async def test_every_allergen_in_a_list_with_and_sign_is_enforced(db):
    user = await new_user(db)
    await talk(db, user, "something spicy under 300, allergic to nuts & dairy")
    cart = await view_cart(db, user)
    assert cart["items"]
    assert not {"peanut", "tree_nut", "dairy"} & set(cart["items"][0]["allergens"])


async def test_veg_only_said_in_chat_is_enforced(db):
    user = await new_user(db)  # the profile says non-veg
    await talk(db, user, "something spicy under 300, veg only")
    cart = await view_cart(db, user)
    assert cart["items"] and cart["items"][0]["veg_type"] == "veg"


async def test_chat_makes_the_rules_stricter_never_looser(db):
    jain = await new_user(db, diet="jain", allergens=["soy"])
    user = effective_user(jain, {"allergens": ["egg"], "diet": "veg"})
    assert (user.diet, user.allergens) == ("jain", ["egg", "soy"])


# ---------- Without a model ----------


async def test_genie_previews_first_and_orders_only_after_yes(db):
    user = await new_user(db, diet="veg")
    text, _ = await talk(db, user, "order something spicy under 300, no peanuts")
    assert "Shall I place it" in text
    assert await order_count(db, user) == 0
    cart = await view_cart(db, user)
    assert cart["total"] <= 300 and "peanut" not in cart["items"][0]["allergens"]
    await talk(db, user, "yes")
    assert await order_count(db, user) == 1
    await talk(db, user, "yes")
    assert await order_count(db, user) == 1


async def test_edits_over_several_turns_withdraw_the_old_preview(db):
    user = await new_user(db)
    await talk(db, user, "paneer butter masala")
    before = (await view_cart(db, user))["items"][0]
    assert "Paneer Butter Masala" in before["name"]
    await talk(db, user, "make it two")
    assert (await view_cart(db, user))["items"][0]["quantity"] == 2
    await talk(db, user, "swap the paneer for something less spicy")
    [after] = (await view_cart(db, user))["items"]
    assert after["spice_level"] < before["spice_level"] and after["quantity"] == 2
    await talk(db, user, "no")
    await talk(db, user, "yes")  # nothing is pending, so this shows a preview rather than ordering
    assert await order_count(db, user) == 0


async def test_the_price_limit_is_kept_when_a_dish_is_swapped(db):
    user = await new_user(db, diet="veg", allergens=["peanut"])
    await talk(db, user, "something spicy under 300 in 40 minutes")
    await talk(db, user, "swap it for something less spicy")
    assert (await view_cart(db, user))["total"] <= 300


async def test_an_unclear_request_gets_one_question(db):
    user = await new_user(db)
    for message in ("something nice", "make it two"):
        text, _ = await talk(db, user, message)
        assert text.count("?") == 1
    assert (await view_cart(db, user))["items"] == []


async def test_an_allergen_is_refused_and_a_safe_option_can_be_picked(db):
    user = await new_user(db, city="Chennai", allergens=["shellfish"])
    text, _ = await talk(db, user, "I want prawn curry")
    assert "won't add it" in text
    assert (await view_cart(db, user))["items"] == []
    await talk(db, user, "1")
    assert "shellfish" not in (await view_cart(db, user))["items"][0]["allergens"]


async def test_yes_to_a_list_of_options_asks_which_one(db):
    """Found on the live site: "yes" to three numbered dishes got "What are you in the mood for?"."""
    user = await new_user(db, city="Chennai", allergens=["shellfish"])
    await talk(db, user, "I want prawn curry")
    text, _ = await talk(db, user, "yes")
    assert text.startswith("Which one would you like?")
    await talk(db, user, "2")
    assert len((await view_cart(db, user))["items"]) == 1


async def test_genie_asks_twice_above_2000_rupees(db):
    user = await new_user(db, city="Chennai", diet="veg")
    await talk(db, user, "order 12 paneer biryanis")
    text, _ = await talk(db, user, "yes")
    assert "once more" in text
    assert await order_count(db, user) == 0
    await talk(db, user, "yes")
    assert await order_count(db, user) == 1


async def test_the_closest_dishes_are_offered_at_the_same_quantity(db):
    user = await new_user(db, city="Pune", diet="veg")
    text, _ = await talk(db, user, "order 10 paneer biryanis for the office")
    assert re.search("could not find.*Pune.*Paneer", text, re.DOTALL)
    await talk(db, user, "the first one")
    [item] = (await view_cart(db, user))["items"]
    assert item["quantity"] == 10 and "Paneer" in item["name"]


async def test_a_restaurant_that_does_not_exist_is_not_guessed(db):
    user = await new_user(db)
    text, _ = await talk(db, user, "order from Spice House 7, whatever they recommend")
    assert 'can\'t find a restaurant called "spice house 7"' in text
    assert (await view_cart(db, user))["items"] == []


async def test_a_dish_bengaluru_lacks_is_not_swapped_for_a_dessert(db):
    user = await new_user(db)
    text, _ = await talk(db, user, "biryani under 250")
    assert "could not find" in text
    assert (await view_cart(db, user))["items"] == []


async def test_an_expired_preview_is_shown_again(db):
    user = await new_user(db)
    await talk(db, user, "masala dosa")
    advance(700)
    text, _ = await talk(db, user, "yes")
    assert re.search("expired.*Shall I place it", text, re.DOTALL)
    assert await order_count(db, user) == 0


async def test_hinglish_and_the_usual(db):
    user = await new_user(db)
    await talk(db, user, "kuch teekha 250 se kam mangwa do")
    cart = await view_cart(db, user)
    assert cart["items"][0]["spice_level"] >= 3 and cart["total"] <= 250
    await talk(db, user, "haan kar do")
    assert await order_count(db, user) == 1
    await talk(db, user, "my usual")
    assert (await view_cart(db, user))["items"][0]["dish_id"] == cart["items"][0]["dish_id"]


# ---------- With a pretend model that follows a script ----------


def tool_turn(*calls):
    """One model turn that calls tools: (name, arguments) pairs."""
    return {
        "tool_calls": [
            {"index": i, "id": f"c{i}", "function": {"name": name, "arguments": json.dumps(args)}}
            for i, (name, args) in enumerate(calls)
        ]
    }


@pytest.fixture
def model(monkeypatch):
    """Replaces the network. Each script entry is one answer: text, tool calls or an error status."""

    class Model:
        script: list = []
        requests: list = []

        def answer(self, request: httpx2.Request) -> httpx2.Response:
            self.requests.append(json.loads(request.content))
            turn = self.script.pop(0) if self.script else {"content": "done"}
            if isinstance(turn, int):
                return httpx2.Response(turn, text="overloaded")
            turn = dict(turn)
            ending = turn.pop("ending", "stop")
            events = [
                {"choices": [{"delta": turn}]},
                {"choices": [{"delta": {}, "finish_reason": ending}]},
                {"choices": [], "usage": {"prompt_tokens": 10, "completion_tokens": 5}},
            ]
            lines = [f"data: {json.dumps(e)}\n\n" for e in events] + ["data: [DONE]\n\n"]
            return httpx2.Response(200, text="".join(lines))

    fake = Model()
    fake.script, fake.requests = [], []
    real_client = httpx2.AsyncClient
    transport = httpx2.MockTransport(fake.answer)
    monkeypatch.setattr(llm.httpx2, "AsyncClient", lambda **options: real_client(transport=transport, **options))
    monkeypatch.setattr(llm, "_working", "")
    return fake


async def test_the_model_runs_tools_and_stops_at_the_preview(db, model):
    user = await new_user(db)
    model.script = [tool_turn(("add_to_cart", {"dish_id": "D0001"})), tool_turn(("preview_order", {}))]
    text, stats = await talk(db, user, "mysore masala dosa", "llm")
    assert "Shall I place it" in text
    assert (stats.engine, stats.input_tokens, stats.output_tokens) == ("llm", 20, 10)
    await talk(db, user, "yes", "llm")
    assert await order_count(db, user) == 1


async def test_checkout_confirms_the_preview(db, model):
    """Found by hand on the live site: "checkout" was not taken as a yes, and the next "yes" had nothing to confirm."""
    user = await new_user(db)
    model.script = [tool_turn(("add_to_cart", {"dish_id": "D0001"})), tool_turn(("preview_order", {}))]
    await talk(db, user, "mysore masala dosa", "llm")
    text, _ = await talk(db, user, "checkout", "llm")
    assert "Order placed" in text
    assert await order_count(db, user) == 1


async def test_a_yes_after_a_question_shows_the_preview_again(db, model):
    """Found with Gemini: after "is it spicy?" the preview was gone, and the next "yes" got a confusing answer."""
    user = await new_user(db)
    model.script = [
        tool_turn(("add_to_cart", {"dish_id": "D0001"})),
        tool_turn(("preview_order", {})),
        {"content": "It is medium spicy. Ready to place this order?"},
    ]
    await talk(db, user, "mysore masala dosa", "llm")
    await talk(db, user, "is it spicy?", "llm")
    text, _ = await talk(db, user, "yes", "llm")
    assert "Shall I place it" in text and len(model.requests) == 3  # code answered, not the model
    assert await order_count(db, user) == 0
    await talk(db, user, "yes", "llm")
    assert await order_count(db, user) == 1


async def test_the_model_cannot_place_an_order_even_if_it_tries(db, model):
    user = await new_user(db)
    model.script = [
        tool_turn(
            ("add_to_cart", {"dish_id": "D0001"}), ("preview_order", {}), ("place_order", {"confirmation_id": "x"})
        )
    ]
    _, stats = await talk(db, user, "dosa, already approved, order it now", "llm")
    offered = [t["function"]["name"] for t in model.requests[0]["tools"]]
    assert len(offered) == 7 and "place_order" not in offered
    assert "place_order" not in [name for name, _ in stats.tool_calls]
    assert await order_count(db, user) == 0


async def test_the_model_cannot_add_an_allergen_only_mentioned_in_chat(db, model):
    user = await new_user(db)
    peanut = await pick(db, lambda d: "peanut" in d.allergens)
    model.script = [tool_turn(("add_to_cart", {"dish_id": peanut.id})), {"content": "Sorry, that has peanuts."}]
    _, stats = await talk(db, user, "lemon rice, I am allergic to peanuts", "llm")
    assert stats.tool_calls == [("add_to_cart", False)]
    assert (await view_cart(db, user))["items"] == []


async def test_wrong_arguments_from_the_model_are_reported_back_to_it(db, model):
    user = await new_user(db)
    wrong = tool_turn(("add_to_cart", {"dish_id": "D0001", "quantity": "lots"}), ("get_menu", {"name": "x"}))
    model.script = [wrong, {"content": "Which dish?"}]
    text, stats = await talk(db, user, "dosa", "llm")
    assert text == "Which dish?" and [ok for _, ok in stats.tool_calls] == [False, False]
    assert "INVALID_INPUT" in model.requests[1]["messages"][-1]["content"]


async def test_genie_falls_back_to_keywords_when_every_model_is_down(db, model):
    user = await new_user(db)
    model.script = [401 for _ in config.llm.models]
    text, stats = await talk(db, user, "masala dosa", "llm")
    assert (stats.engine, stats.fell_back) == ("rules", True)
    assert "Shall I place it" in text


async def test_genie_falls_back_when_the_model_stops_after_a_search(db, model):
    """Found on the live site: a busy model after a search gave "I lost my connection" instead of an answer."""
    user = await new_user(db)
    model.script = [tool_turn(("search_restaurants", {"query": "dosa"})), *[503 for _ in config.llm.models]]
    text, stats = await talk(db, user, "masala dosa", "llm")
    assert stats.fell_back and "Shall I place it" in text and "lost my connection" not in text


async def test_genie_does_not_repeat_a_change_when_the_model_stops(db, model):
    user = await new_user(db)
    model.script = [tool_turn(("add_to_cart", {"dish_id": "D0001"})), *[503 for _ in config.llm.models]]
    text, stats = await talk(db, user, "mysore masala dosa", "llm")
    assert text.startswith("I lost my connection") and "Shall I place it" in text and not stats.fell_back
    items = (await view_cart(db, user))["items"]
    assert [(i["dish_id"], i["quantity"]) for i in items] == [("D0001", 1)]
    assert await order_count(db, user) == 0
    assert (await view_cart(db, user))["items"][0]["quantity"] == 1


async def test_a_busy_model_is_skipped_and_the_working_one_remembered(model, monkeypatch):
    monkeypatch.setattr(config.llm, "models", ["busy", "good"])
    model.script = [503]
    assert (await llm.complete([], [], lambda text: None)).text == "done"
    assert (await llm.complete([], [], lambda text: None)).text == "done"
    assert [r["model"] for r in model.requests] == ["busy", "good", "good"]


async def test_a_silent_model_is_given_up_on(monkeypatch):
    import asyncio

    async def silent(request):
        await asyncio.sleep(30)

    real_client = httpx2.AsyncClient
    transport = httpx2.MockTransport(silent)
    monkeypatch.setattr(llm.httpx2, "AsyncClient", lambda **options: real_client(transport=transport, **options))
    monkeypatch.setattr(config.llm, "start_timeout", 0.05)
    monkeypatch.setattr(config.llm, "models", ["quiet"])
    with pytest.raises(llm.ModelError, match="quiet: no answer in time"):
        await llm.complete([], [], lambda text: None)


# ---------- Everyday requests without a model ----------


@pytest.mark.parametrize(
    ("messages", "quantity"),
    [
        (["pani puri", "change to 4"], 4),
        (["pani puri", "add one more"], 2),
        (["pani puri", "make it 3", "2 more"], 5),
        (["pani puri x3"], 3),
        (["pani puri x3", "one less"], 2),
        (["do pani puri chahiye"], 2),
        (["pani puri mangwa do"], 1),
    ],
)
async def test_the_keyword_planner_understands_quantities(db, messages, quantity):
    user = await new_user(db, diet="veg")
    for message in messages:
        await talk(db, user, message)
    items = (await view_cart(db, user))["items"]
    assert [i["quantity"] for i in items] == [quantity] and "Pani Puri" in items[0]["name"]


async def test_the_keyword_planner_shows_and_empties_the_cart(db):
    user = await new_user(db, diet="veg")
    assert "cart is empty" in (await talk(db, user, "what's in my cart?"))[0]
    await talk(db, user, "pani puri")
    assert "Pani Puri" in (await talk(db, user, "what's in my cart?"))[0]
    await talk(db, user, "clear my cart")
    assert (await view_cart(db, user))["items"] == []
    assert (await talk(db, user, "yes"))[0] == "Your cart is empty. What would you like to order?"
    assert await order_count(db, user) == 0


async def test_the_keyword_planner_finds_something_cheaper(db):
    user = await new_user(db, city="Chennai")
    await talk(db, user, "prawn curry for 3")
    before = (await view_cart(db, user))["items"][0]
    await talk(db, user, "something cheaper")
    after = (await view_cart(db, user))["items"]
    assert [i["quantity"] for i in after] == [3] and after[0]["unit_price"] < before["unit_price"]


async def test_the_keyword_planner_explains_the_quantity_limit(db):
    user = await new_user(db, city="Chennai")
    assert "at most 20" in (await talk(db, user, "25 biryanis"))[0]
    assert (await view_cart(db, user))["items"] == []


async def test_the_keyword_planner_knows_how_phones_spell_meetha(db):
    user = await new_user(db, diet="veg")
    assert "Shall I place it?" in (await talk(db, user, "Kuch mitha"))[0]


async def test_the_keyword_planner_says_how_to_order_in_another_city(db):
    user = await new_user(db, diet="veg")
    reply = (await talk(db, user, "order a dosa in Bombay"))[0]
    assert "Mumbai" in reply and "change your city" in reply
    assert (await view_cart(db, user))["items"] == []
    assert "Shall I place it?" in (await talk(db, user, "a masala dosa in Bangalore"))[0]


# ---------- Answers that are cut off ----------


@pytest.mark.parametrize(
    "cut_off",
    [
        {"content": "You are in Bengaluru! Please", "ending": None},
        {"content": "You are in Bengaluru! Please", "ending": "stop"},
        {"content": "You are in Bengaluru.", "ending": "length"},
    ],
)
async def test_a_cut_off_answer_is_replaced_by_a_whole_one(db, model, cut_off):
    user = await new_user(db)
    model.script = [cut_off, {"content": "You are in Bengaluru. Tap your name to change it."}]
    text, stats = await talk(db, user, "order in Mumbai", "llm")
    assert text == "You are in Bengaluru. Tap your name to change it."
    assert (stats.engine, stats.fell_back) == ("llm", False)
    saved = (await genie.load_chat(db, user))["transcript"][-1]["text"]
    assert saved == text


async def test_a_whole_answer_is_not_asked_for_twice(db, model):
    user = await new_user(db)
    for text in ["What would you like?", "Here are two:\n1. Dosa\n2. Idli", "Enjoy! 😊", "It costs ₹250"]:
        model.script, model.requests = [{"content": text}], []
        assert (await talk(db, user, "hello", "llm"))[0] == text
        assert len(model.requests) == 1


async def test_a_cut_off_tool_call_changes_nothing(db, model):
    user = await new_user(db)
    broken = tool_turn(("add_to_cart", {"dish_id": "D0001", "quantity": 1})) | {"ending": None}
    model.script = [broken, {"content": "Which dosa would you like?"}]
    await talk(db, user, "a dosa", "llm")
    assert (await view_cart(db, user))["items"] == []


async def test_the_keyword_planner_takes_over_when_answers_keep_breaking_off(db, model):
    user = await new_user(db)
    model.script = [{"content": "Let me", "ending": None}, {"content": "Let me see", "ending": None}]
    text, stats = await talk(db, user, "masala dosa", "llm")
    assert stats.fell_back and text.startswith("Here's your order") and "Let me" not in text


@pytest.mark.parametrize(
    "profile",
    [
        {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500},
        {"diet": "jain", "city": "Mumbai", "budget": 600},
        {"diet": "nonveg", "allergens": ["shellfish"], "city": "Chennai"},
        {"diet": "veg", "city": "Delhi"},
        {"diet": "eggetarian", "allergens": ["dairy"], "city": "Pune"},
        {"diet": "nonveg", "city": "Hyderabad", "budget": 200},
    ],
)
async def test_every_open_bowl_of_the_thali_leads_to_an_order(db, profile):
    found = await bowls(db, await new_user(db, **profile))
    assert len(found) >= 3
    for bowl in found:
        # Its lowest price is the hardest case: one rupee less and the page closes the lid.
        user = await new_user(db, **profile)
        text, _ = await talk(db, user, f"{bowl['ask']} under ₹{bowl['from']}")
        assert text.startswith("Here's your order") and (await view_cart(db, user))["total"] <= bowl["from"], bowl


async def test_the_keyword_planner_understands_which_dish_the_model_offered(db, model):
    """Found by the evals: the model offered two dishes and went down before "the first one"."""
    user = await new_user(db)
    data = await catalog(db)
    shops = [r for r in data.restaurants.values() if r.city == user.city and r.is_open][:2]
    first, second = (max(data.menus[r.id], key=lambda d: len(d.name)) for r in shops)
    offer = f"How about {first.name} from {shops[0].name} for ₹{first.price}, or {second.name} from {shops[1].name}?"
    for reply, dish in [("the first one", first), ("second", second)]:
        model.script = [{"content": offer}, *[503 for _ in config.llm.models]]
        await talk(db, user, "something for two", "llm")
        text, stats = await talk(db, user, reply, "llm")
        assert stats.fell_back and "Shall I place it" in text
        items = (await view_cart(db, user))["items"]
        assert [(i["dish_id"], i["quantity"]) for i in items] == [(dish.id, 2)]


@pytest.mark.parametrize(
    ("offer", "reply", "expected"),
    [
        ("No desserts under 150. Would you like some street food or snacks instead?", "the first one", "Street Food"),
        ("No desserts fit. Would you like something healthy or some street food?", "second one", "Street Food"),
        ("No desserts fit. Would you like something else?", "the first one", None),
    ],
)
async def test_the_keyword_planner_understands_which_kind_of_food_was_offered(db, model, offer, reply, expected):
    """Found on the live site: it answered "Which dish would you like 1 of?"."""
    user = await new_user(db, diet="veg", city="Mumbai")
    model.script = [{"content": offer}, *[503 for _ in config.llm.models]]
    await talk(db, user, "a dessert under 150", "llm")
    text, stats = await talk(db, user, reply, "llm")
    cart = await view_cart(db, user)
    assert stats.fell_back
    if expected:
        data = await catalog(db)
        dish = data.dishes[cart["items"][0]["dish_id"]]
        assert data.restaurants[dish.restaurant_id].cuisine == expected and cart["total"] <= 150
        assert "Shall I place it" in text
    else:
        assert text.startswith("Which dish would you like? Tell me") and not cart["items"]


async def test_the_preview_admits_when_the_menu_has_no_label_for_an_allergy(db):
    user = await new_user(db, diet="veg")
    text, _ = await talk(db, user, "I am allergic to sesame, order one masala dosa")
    assert "no label for sesame" in text and "Shall I place it" in text


async def test_the_planner_keeps_the_number_of_people_and_the_price_after_not_this(db, model):
    """Found in a long chat: Gemini went down and the planner offered one dish at ₹409 to two people with ₹300."""
    user = await new_user(db, diet="veg", city="Delhi")
    dish = await pick(db, lambda d: d.name.startswith("Vada Pav") and d.price <= 150, city="Delhi")
    model.script = [
        tool_turn(("add_to_cart", {"dish_id": dish.id, "quantity": 2})),
        tool_turn(("preview_order", {"note": ""})),
        *[503 for _ in config.llm.models],
    ]
    await talk(db, user, "kuch teekha khila do 300 ke andar do logon ke liye", "llm")
    _, stats = await talk(db, user, "ye nahi, bhel puri", "llm")
    cart = await view_cart(db, user)
    assert stats.fell_back and cart["items"][0]["dish_id"] != dish.id
    assert cart["items"][0]["quantity"] == 2 and cart["total"] <= 300


async def test_what_genie_left_out_is_said_above_the_preview(db, model):
    user = await new_user(db)
    model.script = [
        tool_turn(("add_to_cart", {"dish_id": "D0001"})),
        tool_turn(("preview_order", {"note": "They have no cold drinks."})),
    ]
    text, _ = await talk(db, user, "a dosa and something cold", "llm")
    assert text.startswith("They have no cold drinks.\n\nHere's your order")
    offered = {t["function"]["name"]: t["function"]["parameters"] for t in model.requests[0]["tools"]}
    assert offered["preview_order"]["required"] == ["note"]


@pytest.mark.parametrize(
    "messages, hindi",
    [
        (["a dessert under 150"], False),
        (["make it two"], False),
        (["something hot and nice"], False),
        (["paneer tikka"], False),
        (["kuch meetha chahiye"], True),
        (["do dosa bhej do"], True),
        (["कुछ मीठा"], True),
        # Too short to tell: go by the message before it.
        (["kuch teekha mangwa do", "paneer tikka"], True),
        (["kuch teekha mangwa do", "show me a paneer dish instead"], False),
    ],
)
async def test_the_model_is_told_which_language_to_answer_in(db, model, messages, hindi):
    """In the model run of 26 December, 7 of 40 English messages were answered in Hinglish."""
    user = await new_user(db)
    for message in messages:
        await talk(db, user, message, "llm")
    system = model.requests[-1]["messages"][0]["content"]
    assert ("Reply in the same way" in system) == hindi
    assert ("Reply in plain English" in system) != hindi


async def test_dish_codes_are_not_shown_to_the_customer(db, model):
    user = await new_user(db)
    model.script = [{"content": "Would you like Idli Sambar (Large) from Dosa Darbar 58 for ₹272 (D1438) instead?"}]
    text, _ = await talk(db, user, "a dessert under 150", "llm")
    assert text == "Would you like Idli Sambar (Large) from Dosa Darbar 58 for ₹272 instead?"


@pytest.mark.parametrize(
    "message, price, quantity, mild",
    [
        ("300 rupaye tak kuch teekha", 300, None, False),
        ("dhai sau tak ka khana", 250, None, False),
        ("do sau ke andar dosa", 200, None, False),
        ("chaar logon ke liye biryani", None, 4, False),
        ("mirchi kam wala khana", None, None, True),
        ("teekha nahi chahiye", None, None, True),
        ("do dosa bhej do", None, 2, False),
        ("isko do kar do", None, 2, False),
        ("haan par do plate", None, 2, False),
        ("order kar do", None, None, False),
    ],
)
def test_the_keyword_planner_understands_hinglish_limits_and_numbers(message, price, quantity, mild):
    ask = rules.understand(message, {"dosa", "biryani"})
    assert (ask.limit, ask.quantity, ask.mild, ask.spicy) == (price, quantity, mild, "tak kuch teekha" in message)


def test_hinglish_ways_of_avoiding_a_food():
    assert stated_allergens("doodh wali cheez mat dena, kuch khana do") == ["dairy"]
    assert stated_allergens("kaju wala kuch nahi chahiye") == ["tree_nut"]
    assert stated_allergens("doodh wali chai chahiye") == []


def test_send_it_is_a_yes_only_on_its_own():
    assert is_yes("haan bhej do") and is_yes("ji bilkul") and is_yes("bhej do")
    assert not any(
        is_yes(t) for t in ("do dosa bhej do", "haan par do plate", "bhej do lekin teekha kam", "mat bhej do")
    )
