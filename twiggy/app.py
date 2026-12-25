"""The web server: REST API, live updates, the MCP endpoint and the built web app."""

import asyncio
import json
import logging
import re
import time
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, FastAPI, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import AfterValidator, BaseModel, Field, StringConstraints

from . import auth, cart, catalog, groups, orders
from .agent import genie, llm
from .config import ROOT, config
from .db import Db, open_db
from .demo import ensure_demo_users
from .errors import AppError
from .mcp_server import create_mcp_server
from .profile import ProfileInput, User
from .suggestions import suggestions

log = logging.getLogger("twiggy")
app = FastAPI(title="Twiggy Commerce API", version="1.0.0", docs_url="/api/docs", openapi_url="/api/openapi.json")

COOKIE = "twiggy_session"
WEB = ROOT / "dist" / "web"
MAX_BODY = 200_000  # bytes
MAX_RECORDING = 600_000  # about 18 seconds of speech


# ---------- Shared pieces that routes ask for with Depends(...) ----------

_db: Db | None = None
_db_lock = asyncio.Lock()


async def get_db() -> Db:
    """Connects on the first request. A failed start is tried again on the next one."""
    global _db
    async with _db_lock:
        if _db is None:
            db = await open_db()
            await ensure_demo_users(db)
            _db = db
    return _db


def bearer_token(request: Request) -> str | None:
    match = re.fullmatch(r"Bearer (\S+)", request.headers.get("authorization", ""), re.IGNORECASE)
    return match[1] if match else None


def read_token(request: Request) -> str | None:
    if "authorization" in request.headers:
        return bearer_token(request)  # never fall back to someone else's cookie because the header was wrong
    return request.cookies.get(COOKIE)


Database = Annotated[Db, Depends(get_db)]


async def current_user(request: Request, db: Database) -> User:
    return await auth.user_from_token(db, read_token(request))


CurrentUser = Annotated[User, Depends(current_user)]


def rate_limit(per_minute: int):
    """A small per-process limiter. It slows guessing and abuse; it is not a DDoS defence."""
    hits: dict[str, tuple[int, float]] = {}  # address -> (requests so far, when the count restarts)

    def check(request: Request) -> None:
        address = request.client.host if request.client else ""
        if config.on_vercel:  # Vercel's proxy adds the visitor's address at the end
            address = request.headers.get("x-forwarded-for", address).split(",")[-1].strip()
        now = time.monotonic()
        if len(hits) > 5000:
            for key in [k for k, (_, restart) in hits.items() if restart < now]:
                del hits[key]
        count, restart = hits.get(address, (0, 0))
        if restart < now:
            count, restart = 0, now + 60
        hits[address] = (count + 1, restart)
        if count + 1 > per_minute:
            raise AppError("RATE_LIMITED", "Too many requests. Try again in a minute.", 429)

    return Depends(check)


# ---------- Every response ----------


@app.middleware("http")
async def common_headers(request: Request, call_next):
    is_mcp = request.url.path == "/mcp"
    limit = MAX_RECORDING if request.url.path == "/api/speech" else MAX_BODY
    if int(request.headers.get("content-length") or 0) > limit:
        error = AppError("INVALID_INPUT", "The request body is too large.")
        response = JSONResponse(error.to_dict(), 413)
    elif is_mcp and request.method == "OPTIONS":
        response = Response(status_code=204)
    else:
        response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "same-origin"
    if is_mcp:
        response.headers["Access-Control-Allow-Origin"] = "*"
        response.headers["Access-Control-Allow-Methods"] = "POST, OPTIONS"
        response.headers["Access-Control-Allow-Headers"] = (
            "Authorization, Content-Type, Accept, Mcp-Protocol-Version, Mcp-Session-Id, Mcp-Method, Mcp-Name"
        )
    return response


@app.exception_handler(AppError)
async def on_app_error(request: Request, error: AppError):
    return JSONResponse(error.to_dict(), error.status)


@app.exception_handler(RequestValidationError)
async def on_bad_input(request: Request, error: RequestValidationError):
    first = error.errors()[0]
    field = ".".join(str(part) for part in first["loc"][1:]) or "body"
    message = first["msg"].removeprefix("Value error, ")
    return JSONResponse(AppError("INVALID_INPUT", f"{field}: {message}").to_dict(), 400)


@app.exception_handler(Exception)
async def on_crash(request: Request, error: Exception):
    log.error("Request failed", exc_info=error)
    return JSONResponse(AppError("INTERNAL", "Something went wrong.").to_dict(), 500)


@app.get("/api/health")
async def health(db: Database):
    data = await catalog.catalog(db)
    agent = "llm" if config.llm.api_key else "rules"
    return {"ok": True, "restaurants": len(data.restaurants), "dishes": len(data.dishes), "agent": agent}


# ---------- Accounts ----------

Email = Annotated[
    str, Field(max_length=200, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$"), AfterValidator(lambda email: email.lower())
]


class LogIn(BaseModel):
    email: Email
    password: str = Field(min_length=8, max_length=200)


class SignUp(LogIn):
    profile: ProfileInput = ProfileInput()


def set_session(response: Response, token: str) -> None:
    """Page scripts cannot read an HttpOnly cookie, so injected code cannot steal the login."""
    response.set_cookie(COOKIE, token, max_age=7 * 86_400, httponly=True, samesite="lax", secure=config.on_vercel)


@app.post("/api/auth/signup", status_code=201, dependencies=[rate_limit(20)])
async def sign_up(body: SignUp, response: Response, db: Database):
    user, token = await auth.sign_up(db, body.email, body.password, body.profile)
    set_session(response, token)
    return {"user": user, "token": token}


@app.post("/api/auth/login", dependencies=[rate_limit(20)])
async def log_in(body: LogIn, response: Response, db: Database):
    user, token = await auth.log_in(db, body.email, body.password)
    set_session(response, token)
    return {"user": user, "token": token}


@app.post("/api/auth/logout")
async def log_out(request: Request, response: Response, db: Database):
    token = read_token(request)
    if token:
        await auth.revoke_token(db, token)
    response.delete_cookie(COOKIE)
    return {"ok": True}


@app.post("/api/eval/token", dependencies=[rate_limit(120)])
async def eval_token(db: Database, profile: ProfileInput = ProfileInput()):
    user, token = await auth.create_eval_user(db, profile)
    return {"token": token, "user_id": user.id}


@app.get("/api/me")
async def me(user: CurrentUser):
    return {"user": user}


@app.patch("/api/me")
async def change_me(changes: ProfileInput, user: CurrentUser, db: Database):
    return {"user": await auth.update_profile(db, user, changes)}


@app.post("/api/me/mcp-token")
async def new_mcp_token(user: CurrentUser, db: Database):
    return {"token": await auth.rotate_mcp_token(db, user), "expires_in_days": 30}


# ---------- Commerce ----------


class AddItem(BaseModel):
    dish_id: str
    quantity: int = 1
    mode: str = Field("add", pattern="^(add|set)$")
    replace_cart: bool = False


class PlaceOrder(BaseModel):
    confirmation_id: str = Field(max_length=100)


@app.get("/api/restaurants")
async def search(filters: Annotated[catalog.SearchFilters, Query()], user: CurrentUser, db: Database):
    return await catalog.search_restaurants(db, user, filters)


@app.get("/api/restaurants/{restaurant_id}/menu")
async def menu(restaurant_id: str, user: CurrentUser, db: Database, include_unsafe: bool = False):
    return await catalog.get_menu(db, user, restaurant_id, include_unsafe)


@app.get("/api/cart")
async def view_cart(user: CurrentUser, db: Database):
    return await cart.view_cart(db, user)


@app.post("/api/cart/items")
async def add_item(item: AddItem, user: CurrentUser, db: Database):
    return await cart.add_to_cart(db, user, item.dish_id, item.quantity, item.mode, item.replace_cart)


@app.post("/api/orders/preview")
async def preview_order(user: CurrentUser, db: Database):
    return await orders.preview_order(db, user)


@app.post("/api/orders")
async def place_order(body: PlaceOrder, user: CurrentUser, db: Database):
    return await orders.place_order(db, user, body.confirmation_id)


@app.get("/api/orders")
async def list_orders(user: CurrentUser, db: Database):
    return {"orders": await orders.list_orders(db, user, 20)}


@app.get("/api/orders/{order_id}")
async def track_order(order_id: str, user: CurrentUser, db: Database):
    return await orders.track_order(db, user, order_id)


@app.post("/api/orders/{order_id}/cancel")
async def cancel_order(order_id: str, user: CurrentUser, db: Database):
    return await orders.cancel_order(db, user, order_id)


# ---------- Live updates (server-sent events) ----------


def event_stream(events: AsyncIterator[dict]) -> StreamingResponse:
    async def lines():
        async for event in events:
            yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"

    headers = {"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"}
    return StreamingResponse(lines(), media_type="text/event-stream", headers=headers)


@app.get("/api/orders/{order_id}/stream")
async def order_stream(order_id: str, user: CurrentUser, db: Database):
    """Sends each status change. Closes after 50 seconds and the browser reconnects, which suits serverless limits."""
    first = await orders.track_order(db, user, order_id)

    async def changes():
        last = first
        yield last
        end = time.monotonic() + 50
        while last["status"] not in orders.FINISHED and time.monotonic() < end:
            await asyncio.sleep(1.5)
            now = await orders.track_order(db, user, order_id)
            if now["status"] != last["status"]:
                yield now
            last = now

    return event_stream(changes())


# ---------- Genie ----------


class ChatMessage(BaseModel):
    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


_running: set[asyncio.Task] = set()  # keeps a chat alive until it is saved, even if the browser leaves


@app.get("/api/chat")
async def load_chat(user: CurrentUser, db: Database):
    return await genie.load_chat(db, user)


@app.delete("/api/chat")
async def reset_chat(user: CurrentUser, db: Database):
    await genie.reset_chat(db, user)
    return {"ok": True}


@app.get("/api/suggestions")
async def get_suggestions(user: CurrentUser, db: Database):
    return await suggestions(db, user)


@app.post("/api/chat", dependencies=[rate_limit(40)])
async def chat(body: ChatMessage, user: CurrentUser, db: Database):
    queue: asyncio.Queue[dict | None] = asyncio.Queue()

    async def work():
        try:
            await genie.chat(db, user, body.message, queue.put_nowait)
        except Exception:
            log.exception("Chat failed")
            queue.put_nowait({"type": "error", "message": "Genie hit a problem. Please try again."})
        finally:
            queue.put_nowait(None)

    async def events():
        while (event := await queue.get()) is not None:
            yield event

    task = asyncio.create_task(work())
    _running.add(task)
    task.add_done_callback(_running.discard)
    return event_stream(events())


@app.post("/api/speech", dependencies=[rate_limit(20)])
async def speech(request: Request, user: CurrentUser):
    """Turns a WAV recording into text, for browsers whose own speech recognition is missing or unreliable."""
    recording = bytearray()
    async for chunk in request.stream():
        recording += chunk
        if len(recording) > MAX_RECORDING:
            raise AppError("INVALID_INPUT", "The recording is too long.", 413)
    if recording[:4] != b"RIFF" or recording[8:12] != b"WAVE":
        raise AppError("INVALID_INPUT", "Send a WAV recording.")
    unavailable = AppError(
        "SPEECH_UNAVAILABLE", "I can't listen right now. Type your order, or use the microphone on your keyboard.", 503
    )
    if not config.llm.api_key:
        raise unavailable
    try:
        return {"text": await llm.transcribe(bytes(recording))}
    except llm.ModelError as error:
        log.warning("Speech failed: %s", error)
        raise unavailable from None


# ---------- Group orders ----------


class GroupItem(BaseModel):
    guest: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]
    dish_id: str = Field(max_length=20)


@app.post("/api/groups")
async def create_group(user: CurrentUser, db: Database):
    return await groups.create_group(db, user)


@app.get("/api/groups/{code}", dependencies=[rate_limit(120)])
async def view_group(code: str, db: Database):
    return await groups.view_group(db, code)


@app.post("/api/groups/{code}/items", dependencies=[rate_limit(30)])
async def add_to_group(code: str, item: GroupItem, db: Database):
    return await groups.add_to_group(db, code, item.guest, item.dish_id)


# ---------- MCP over Streamable HTTP ----------


class McpResponse(Response):
    """Hands the request to an MCP server built for this user. Stateless: every request brings its own token."""

    def __init__(self, db: Db, user: User):
        super().__init__()
        self.server = create_mcp_server(db, user)

    async def __call__(self, scope, receive, send):
        self.server.streamable_http_app(stateless_http=True, json_response=True, host="")
        manager = self.server.session_manager
        async with manager.run():
            await manager.handle_request(scope, receive, send)


@app.post("/mcp")
async def mcp_endpoint(request: Request, db: Database):
    try:
        # Only the header counts here, so another site cannot use a signed-in browser's cookie.
        user = await auth.user_from_token(db, bearer_token(request))
    except AppError as error:
        return JSONResponse(error.to_dict(), 401, headers={"WWW-Authenticate": 'Bearer realm="twiggy"'})
    return McpResponse(db, user)


@app.api_route("/mcp", methods=["GET", "DELETE", "PUT", "PATCH"], include_in_schema=False)
async def mcp_wrong_method():
    error = {"jsonrpc": "2.0", "error": {"code": -32000, "message": "Use POST."}, "id": None}
    return JSONResponse(error, 405, headers={"Allow": "POST"})


# ---------- Everything else ----------


@app.api_route("/api/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"], include_in_schema=False)
async def unknown_endpoint(path: str):
    raise AppError("NOT_FOUND", "No such endpoint.", 404)


@app.api_route("/{path:path}", methods=["GET", "HEAD"], include_in_schema=False)
async def web_app(path: str):
    """Serves the built web app locally. On Vercel its CDN does this instead."""
    file = (WEB / path).resolve()
    if path and file.is_file() and file.is_relative_to(WEB):
        return FileResponse(file)
    if (WEB / "index.html").is_file():
        return FileResponse(WEB / "index.html")
    raise AppError("NOT_BUILT", "Build the web app first: npm install && npm run build", 404)
