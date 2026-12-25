"""Talks to any language model that offers an OpenAI-compatible API, such as Gemini."""

import asyncio
import base64
import json
import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field

import httpx2

from ..config import config

log = logging.getLogger("twiggy.llm")


@dataclass
class Answer:
    text: str = ""
    tool_calls: list[dict] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    finished: bool = False  # the model said it was done; False if the answer was cut off

    def looks_unfinished(self) -> bool:
        """True for text that stops in the middle of a sentence, such as "You are in Bengaluru! Please"."""
        last_line = self.text.strip().rpartition("\n")[2]
        in_a_list = re.match(r"(\d+[.)]|[-*•])\s", last_line)
        return bool(not self.tool_calls and last_line and last_line[-1].isalpha() and not in_a_list)


class ModelError(Exception):
    pass


# The last model that answered, so one slow model does not delay every message.
_working = ""


async def _start(client: httpx2.AsyncClient, model: str, body: dict) -> httpx2.Response:
    """Sends the request and waits for the answer to begin."""
    request = client.build_request(
        "POST",
        f"{config.llm.base_url}/chat/completions",
        headers={"Authorization": f"Bearer {config.llm.api_key}"},
        json={**body, "model": model},
    )
    try:
        async with asyncio.timeout(config.llm.start_timeout):
            response = await client.send(request, stream=True)
    except TimeoutError:
        raise ModelError("no answer in time") from None
    except httpx2.HTTPError as error:
        raise ModelError(type(error).__name__) from error
    if response.status_code != 200:
        detail = " ".join((await response.aread()).decode(errors="replace").split())
        raise ModelError(f"{response.status_code} {detail[:300]}")
    return response


async def _ask_each_model(client: httpx2.AsyncClient, body: dict) -> httpx2.Response:
    """Asks each model in turn until one starts to answer."""
    global _working
    failures = []
    for model in sorted(config.llm.models, key=lambda m: m != _working):  # the working one first
        try:
            response = await _start(client, model, body)
        except ModelError as error:
            failures.append(f"{model}: {error}")
            continue
        if failures:
            log.warning("Using %s after: %s", model, " | ".join(failures))
        _working = model
        return response
    _working = ""
    raise ModelError(" | ".join(failures))


async def _read(response: httpx2.Response, answer: Answer, on_text: Callable[[str], None]) -> None:
    async for line in response.aiter_lines():
        if not line.startswith("data:") or "[DONE]" in line:
            continue
        event = json.loads(line[5:])
        if usage := event.get("usage"):
            answer.input_tokens = usage.get("prompt_tokens") or 0
            answer.output_tokens = usage.get("completion_tokens") or 0
        choice = (event.get("choices") or [{}])[0]
        if choice.get("finish_reason"):  # "length" and "content_filter" also mean cut off
            answer.finished = choice["finish_reason"] in ("stop", "tool_calls")
        delta = choice.get("delta") or {}
        if delta.get("content"):
            answer.text += delta["content"]
            on_text(delta["content"])
        for piece in delta.get("tool_calls") or []:
            _add_piece(answer.tool_calls, piece)


async def complete(messages: list[dict], tools: list[dict], on_text: Callable[[str], None]) -> Answer:
    """Gets one answer, passing text to `on_text` as it arrives."""
    body = {"messages": messages, "stream": True, "stream_options": {"include_usage": True}}
    if tools:
        body["tools"] = tools
    if config.llm.reasoning_effort:
        body["reasoning_effort"] = config.llm.reasoning_effort

    answer = Answer()
    async with httpx2.AsyncClient(timeout=20) as client:
        response = await _ask_each_model(client, body)
        try:
            await _read(response, answer, on_text)
        except (httpx2.HTTPError, ValueError) as error:  # the connection dropped part way
            log.warning("The answer broke off: %s", type(error).__name__)
            answer.finished = False
        await response.aclose()

    for i, call in enumerate(answer.tool_calls):
        call["id"] = call["id"] or f"call_{time.time_ns()}_{i}"
    return answer


LISTEN = (
    "Write down what the person in this recording says. They are ordering food in India, in English, Hindi or a mix. "
    "Use English letters only, so Hindi becomes Hinglish, and digits for prices. Reply with their words and nothing "
    "else. If nobody speaks clearly, reply with NOTHING."
)


async def transcribe(wav: bytes) -> str:
    """Turns a short WAV recording into text. Returns "" if no words were heard."""
    recording = {"data": base64.b64encode(wav).decode(), "format": "wav"}
    parts = [{"type": "text", "text": LISTEN}, {"type": "input_audio", "input_audio": recording}]
    answer = await complete([{"role": "user", "content": parts}], [], lambda text: None)
    if not answer.finished:
        raise ModelError("the transcript was cut off")
    text = " ".join(answer.text.split()).strip("\"'")
    return "" if text.strip(".").upper() == "NOTHING" else text[:1000]


def _add_piece(calls: list[dict], piece: dict) -> None:
    """A tool call can arrive in several pieces, which are joined by their index."""
    index = piece.get("index")
    if index is None:  # some providers leave out the index and send each call whole
        index = len(calls) if piece.get("id") or not calls else len(calls) - 1
    while len(calls) <= index:
        calls.append({"id": "", "type": "function", "function": {"name": "", "arguments": ""}})
    call, function = calls[index], piece.get("function") or {}
    call["id"] = piece.get("id") or call["id"]
    call["function"]["name"] = function.get("name") or call["function"]["name"]
    call["function"]["arguments"] += function.get("arguments") or ""
    if piece.get("extra_content"):
        call["extra_content"] = piece["extra_content"]  # Gemini expects its thought signature back
