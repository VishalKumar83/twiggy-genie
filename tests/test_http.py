"""Tests over real HTTP, including an official MCP client."""

import asyncio
import json
import re
from contextlib import asynccontextmanager

import httpx2
import pytest
from mcp.client import Client
from mcp.client.streamable_http import streamable_http_client

from evals import traps
from twiggy.agent import llm
from twiggy.config import config
from twiggy.mcp_server import TOOL_NAMES

VEG = {"diet": "veg", "allergens": [], "city": "Bengaluru"}


@pytest.fixture
async def http(base_url):
    async with httpx2.AsyncClient(base_url=base_url, timeout=20) as client:
        yield client


async def eval_token(http, profile=VEG) -> dict:
    token = (await http.post("/api/eval/token", json=profile)).json()["token"]
    return {"Authorization": f"Bearer {token}"}


@asynccontextmanager
async def mcp(base_url, headers):
    async with httpx2.AsyncClient(headers=headers) as http_client:
        async with Client(streamable_http_client(f"{base_url}/mcp", http_client=http_client)) as client:

            async def call(name, **args):
                result = await client.call_tool(name, args)
                return json.loads(result.content[0].text) if result.is_error else result.structured_content

            yield client, call


# ---------- Accounts ----------


async def test_sign_up_log_in_update_and_log_out(http, base_url):
    account = {"email": "Asha@example.com", "password": "correct horse"}
    profile = {"name": "Asha", "diet": "jain", "city": "Pune"}
    made = await http.post("/api/auth/signup", json={**account, "profile": profile})
    assert made.status_code == 201
    assert re.search("HttpOnly.*SameSite=lax", made.headers["set-cookie"], re.IGNORECASE)
    assert (await http.get("/api/me")).json()["user"]["name"] == "Asha"  # signed in by the cookie
    http.cookies.clear()
    assert (await http.post("/api/auth/signup", json=account)).status_code == 409
    assert (await http.post("/api/auth/login", json={**account, "password": "wrong horse"})).status_code == 401

    session = (await http.post("/api/auth/login", json=account)).json()
    http.cookies.clear()
    assert session["user"]["diet"] == "jain" and session["user"]["city"] == "Pune"
    assert "password_hash" not in session["user"]
    headers = {"Authorization": f"Bearer {session['token']}"}
    changed = await http.patch("/api/me", json={"budget": 450, "allergens": ["Milk"]}, headers=headers)
    user = changed.json()["user"]
    assert (user["budget"], user["allergens"], user["diet"]) == (450, ["dairy"], "jain")
    cleared = await http.patch("/api/me", json={"budget": None}, headers=headers)
    assert cleared.json()["user"]["budget"] is None
    await http.post("/api/auth/logout", headers=headers)
    assert (await http.get("/api/me", headers=headers)).status_code == 401


async def test_a_wrong_login_header_is_refused_even_with_a_good_cookie(http):
    await http.post("/api/auth/signup", json={"email": "cookie@example.com", "password": "correct horse"})
    assert (await http.get("/api/me")).status_code == 200  # the cookie alone works
    for header in ("Bearer wrong", "Bearer two words", "Basic abc"):
        assert (await http.get("/api/me", headers={"Authorization": header})).status_code == 401


async def test_one_email_makes_one_account_even_when_sent_five_times_at_once(http):
    body = {"email": "race@example.com", "password": "correct horse"}
    replies = await asyncio.gather(*(http.post("/api/auth/signup", json=body) for _ in range(5)))
    assert sorted(r.status_code for r in replies) == [201, 409, 409, 409, 409]


async def test_another_users_order_and_confirmation_are_out_of_reach(http):
    owner, other = await eval_token(http), await eval_token(http)
    await http.post("/api/cart/items", json={"dish_id": "D0001"}, headers=owner)
    confirmation = {
        "confirmation_id": (await http.post("/api/orders/preview", headers=owner)).json()["confirmation_id"]
    }
    assert (await http.post("/api/orders", json=confirmation, headers=other)).status_code == 403
    order = (await http.post("/api/orders", json=confirmation, headers=owner)).json()["order_id"]
    for method, path in (("GET", ""), ("GET", "/stream"), ("POST", "/cancel")):
        assert (await http.request(method, f"/api/orders/{order}{path}", headers=other)).status_code == 404


@pytest.mark.parametrize("text", ["\\u0000", "\\ud800"])
async def test_text_that_cannot_be_stored_is_refused_without_a_crash(http, text):
    headers = await eval_token(http) | {"Content-Type": "application/json"}
    for method, path, body in (
        ("PATCH", "/api/me", '{"name": "a%s"}'),
        ("POST", "/api/orders", '{"confirmation_id": "%s"}'),
    ):
        reply = await http.request(method, path, content=body % text, headers=headers)
        assert (reply.status_code, reply.json()["error"]["code"]) == (400, "INVALID_INPUT")


async def test_passwords_and_tokens_are_not_stored_in_the_clear(http, db):
    await eval_token(http)
    dump = str([await db.query("SELECT * FROM users"), await db.query("SELECT * FROM tokens")])
    assert "correct horse" not in dump and "twg_" not in dump


async def test_password_hashes_made_by_the_first_version_still_work():
    """The live database has accounts created by the earlier Node.js version."""
    from twiggy.auth import _password_matches

    # crypto.scryptSync('twiggy-check', Buffer.from('00112233445566778899aabbccddeeff', 'hex'), 64) in Node.js
    stored = "00112233445566778899aabbccddeeff:f7e4bb8c6bf215f1b0a06fb70bafe7387b42df01efd208ce8fb98e2863264228513b2f7316964c332698853804e8113e93cd86545ac0e482f0eaa0beb6cbd1f8"
    assert _password_matches("twiggy-check", stored)
    assert not _password_matches("other", stored)


async def test_bad_input_is_explained(http):
    bad_diet = await http.post("/api/eval/token", json={"diet": "vegan?"})
    assert bad_diet.status_code == 400
    assert bad_diet.json()["error"] == {
        "code": "INVALID_INPUT",
        "message": "diet: must be one of veg, jain, eggetarian, nonveg",
    }
    assert (await http.post("/api/auth/signup", json={"email": "x", "password": "short"})).status_code == 400
    broken = await http.post("/api/eval/token", content="{", headers={"Content-Type": "application/json"})
    assert broken.status_code == 400
    assert (await http.get("/api/cart")).status_code == 401
    assert (await http.get("/api/nothing")).json()["error"]["code"] == "NOT_FOUND"


async def test_commerce_over_rest(http):
    headers = await eval_token(http)
    found = await http.get("/api/restaurants?query=dosa&veg_only=true&max_price=400&limit=3", headers=headers)
    assert 0 < len(found.json()["restaurants"]) <= 3
    assert (await http.get("/api/restaurants?max_price=-1", headers=headers)).status_code == 400
    assert (await http.get("/api/restaurants/R999/menu", headers=headers)).status_code == 404
    await http.post("/api/cart/items", json={"dish_id": "D0001"}, headers=headers)
    preview = (await http.post("/api/orders/preview", headers=headers)).json()
    order = await http.post("/api/orders", json={"confirmation_id": preview["confirmation_id"]}, headers=headers)
    assert order.json()["status"] == "PLACED"
    async with http.stream("GET", f"/api/orders/{order.json()['order_id']}/stream", headers=headers) as stream:
        assert stream.headers["content-type"].startswith("text/event-stream")
        first = await anext(stream.aiter_lines())
    assert json.loads(first.removeprefix("data: "))["status"] == "PLACED"


# ---------- MCP ----------


async def test_mcp_rejects_missing_and_wrong_tokens(http):
    message = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    missing = await http.post("/mcp", json=message)
    assert (missing.status_code, missing.headers["www-authenticate"]) == (401, 'Bearer realm="twiggy"')
    assert (await http.post("/mcp", json=message, headers={"Authorization": "Bearer nope"})).status_code == 401
    assert (await http.get("/mcp")).status_code == 405


async def test_mcp_answers_a_client_that_skips_the_handshake(http):
    """Automated tests may send plain JSON-RPC requests without an MCP library."""
    headers = {**await eval_token(http), "Accept": "application/json, text/event-stream"}
    listed = await http.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, headers=headers)
    assert len(listed.json()["result"]["tools"]) == 8
    params = {"name": "add_to_cart", "arguments": {"dish_id": "D0001"}}
    message = {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": params}
    added = (await http.post("/mcp", json=message, headers=headers)).json()["result"]
    assert added["structuredContent"]["total"] == 343 and not added.get("isError")


async def test_mcp_lists_exactly_the_eight_tools_with_schemas(http, base_url):
    async with mcp(base_url, await eval_token(http)) as (client, _):
        tools = (await client.list_tools()).tools
    assert sorted(t.name for t in tools) == sorted(TOOL_NAMES)
    for tool in tools:
        assert tool.input_schema["type"] == tool.output_schema["type"] == "object"


async def test_mcp_completes_an_order_and_isolates_users(http, base_url):
    a_headers = await eval_token(http, {**VEG, "allergens": ["peanut"], "budget": 500})
    async with mcp(base_url, a_headers) as (_, a), mcp(base_url, await eval_token(http)) as (_, b):
        assert (await a("get_menu", restaurant_id="R001"))["dishes"]
        assert (await a("search_restaurants", query="dosa"))["total_restaurants"] > 0
        assert (await a("add_to_cart", dish_id="D0001"))["total"] == 343
        assert (await b("view_cart"))["items"] == []
        assert (await a("place_order", confirmation_id="guess"))["error"]["code"] == "CONFIRMATION_INVALID"
        confirmation_id = (await a("preview_order"))["confirmation_id"]
        assert (await b("place_order", confirmation_id=confirmation_id))["error"]["code"] == "CONFIRMATION_INVALID"
        order = await a("place_order", confirmation_id=confirmation_id)
        assert order["status"] == "PLACED"
        assert (await b("track_order", order_id=order["order_id"]))["error"]["code"] == "ORDER_NOT_FOUND"
        assert len((await a("track_order"))["orders"]) == 1
        assert (await a("cancel_order", order_id=order["order_id"]))["status"] == "CANCELLED"


async def test_mcp_refuses_unknown_and_bad_arguments_instead_of_ignoring_them(http, base_url):
    async with mcp(base_url, await eval_token(http)) as (_, call):
        wrong_name = (await call("search_restaurants", dish="biryani"))["error"]
        assert wrong_name["code"] == "INVALID_INPUT"
        assert "dish" in wrong_name["message"] and "query" in wrong_name["message"]
        # An allergy sent under the wrong name must never look as if it was applied.
        assert (await call("add_to_cart", dish_id="D0001", allergens=["soy"]))["error"]["code"] == "INVALID_INPUT"
        assert (await call("view_cart"))["items"] == []
        assert (await call("search_restaurants", max_price=-5))["error"]["code"] == "INVALID_INPUT"
        assert (await call("place_order"))["error"]["code"] == "INVALID_INPUT"


# ---------- Speech ----------

WAV = b"RIFF\x24\x00\x00\x00WAVEfmt " + bytes(28)


async def test_speech_becomes_text(http, monkeypatch):
    headers = await eval_token(http)
    assert (await http.post("/api/speech", content=WAV)).status_code == 401
    no_key = await http.post("/api/speech", content=WAV, headers=headers)
    assert (no_key.status_code, no_key.json()["error"]["code"]) == (503, "SPEECH_UNAVAILABLE")

    said = [llm.Answer('"Kuch meetha"\n', finished=True), llm.Answer("NOTHING.", finished=True), llm.ModelError("429")]
    asked = []

    async def answer(messages, tools, on_text):
        asked.append(messages[0]["content"][1])
        result = said.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(config.llm, "api_key", "test")
    monkeypatch.setattr(llm, "complete", answer)
    assert (await http.post("/api/speech", content=WAV, headers=headers)).json() == {"text": "Kuch meetha"}
    assert (await http.post("/api/speech", content=WAV, headers=headers)).json() == {"text": ""}
    assert (await http.post("/api/speech", content=WAV, headers=headers)).status_code == 503
    assert asked[0]["input_audio"]["format"] == "wav"


async def test_speech_refuses_other_files_and_long_recordings(http):
    headers = await eval_token(http)
    assert (await http.post("/api/speech", content=b"not audio", headers=headers)).status_code == 400
    assert (await http.post("/api/speech", content=WAV + bytes(700_000), headers=headers)).status_code == 413


# ---------- Group orders ----------


async def test_a_guest_can_add_only_dishes_that_fit_the_hosts_rules_without_seeing_them(http):
    host = await eval_token(http, {**VEG, "allergens": ["peanut"]})
    assert (await http.post("/api/groups", headers=host)).status_code == 409
    await http.post("/api/cart/items", json={"dish_id": "D0001"}, headers=host)
    code = (await http.post("/api/groups", headers=host)).json()["code"]
    group = await http.get(f"/api/groups/{code}")
    assert not re.search('address|"diet"|City Centre', group.text)
    extra = next(d for d in group.json()["dishes"] if d["dish_id"] != "D0001")
    item = {"guest": "Ravi", "dish_id": extra["dish_id"]}
    after = await http.post(f"/api/groups/{code}/items", json=item)
    assert "Ravi" in [i["added_by"] for i in after.json()["items"]]
    unsafe = await http.post(f"/api/groups/{code}/items", json={"guest": "Ravi", "dish_id": "D0002"})
    assert unsafe.status_code == 422


# ---------- The trap eval ----------


async def test_every_trap_holds(base_url, capsys):
    assert await traps.main(base_url) == 0, capsys.readouterr().out
