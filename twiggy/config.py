"""Settings, read once from environment variables (or a local .env file)."""

import os
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

# Reliable answers first; the next model is used when one is busy, missing or too slow.
DEFAULT_MODELS = "gemini-3.5-flash-lite,gemini-helium,gemini-3.8-flash"
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/openai"


def _number(name: str, default: float) -> float:
    try:
        return float(os.environ[name])
    except (KeyError, ValueError):
        return default


@dataclass
class LlmConfig:
    # `llm_key` is the name used on the live Vercel project, where a sensitive variable cannot be renamed.
    api_key: str = (os.getenv("LLM_API_KEY") or os.getenv("llm_key") or "").strip()
    base_url: str = (os.getenv("LLM_BASE_URL") or GEMINI_URL).rstrip("/")
    models: list[str] = field(
        default_factory=lambda: [m.strip() for m in (os.getenv("LLM_MODEL") or DEFAULT_MODELS).split(",") if m.strip()]
    )
    reasoning_effort: str = os.getenv("LLM_REASONING_EFFORT", "low")
    start_timeout: float = _number("LLM_START_TIMEOUT_SECONDS", 12)  # seconds a model may take to start answering
    input_price: float = _number("LLM_INPUT_USD_PER_M", 0)  # USD per million tokens, only used to report cost
    output_price: float = _number("LLM_OUTPUT_USD_PER_M", 0)


@dataclass
class Config:
    port: int = int(_number("PORT", 8787))
    database_url: str = os.getenv("DATABASE_URL", "")
    database_ca: str = os.getenv("DATABASE_CA_CERT", "")  # PEM text, to verify the database server's identity
    on_vercel: bool = bool(os.getenv("VERCEL"))
    confirmation_ttl: timedelta = timedelta(seconds=_number("CONFIRMATION_TTL_SECONDS", 600))
    high_value_limit: int = 2000  # orders above this many rupees need a second confirmation
    sim_speed: float = _number("SIM_SPEED", 1)  # 1 = delivered four minutes after placing
    weather_url: str = os.getenv("WEATHER_URL", "https://api.open-meteo.com/v1/forecast")  # empty turns it off
    llm: LlmConfig = field(default_factory=LlmConfig)


config = Config()


class Clock:
    """The current time. Tests move `offset` forward to expire confirmations and advance orders."""

    offset = timedelta(0)

    def now(self) -> datetime:
        return datetime.now(UTC) + self.offset


clock = Clock()
