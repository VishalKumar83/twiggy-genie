"""The weather in each Twiggy city now, from Open-Meteo (free, no key). Only the city centres are sent, never a user's
address. If it is slow or down there is simply no weather, and the suggestions go by the time of day alone."""

import logging
import time
from dataclasses import dataclass

import httpx2

from .config import config
from .profile import CITIES

log = logging.getLogger("twiggy.weather")

TIMEOUT = 1.5  # seconds the welcome page may wait for it, at most once per KEEP
KEEP = 30 * 60
RETRY_AFTER = 5 * 60


@dataclass
class Weather:
    celsius: int
    raining: bool

    @property
    def kind(self) -> str:
        if self.raining:
            return "rain"
        return "hot" if self.celsius >= 32 else "cool" if self.celsius <= 20 else "pleasant"


_now: dict[str, Weather] = {}
_good_until = 0.0


async def _fetch() -> dict[str, Weather]:
    params = {
        "latitude": ",".join(str(lat) for lat, _ in CITIES.values()),
        "longitude": ",".join(str(lng) for _, lng in CITIES.values()),
        "current": "temperature_2m,precipitation",
    }
    async with httpx2.AsyncClient(timeout=TIMEOUT) as client:
        answer = await client.get(config.weather_url, params=params)
    answer.raise_for_status()
    readings = [place["current"] for place in answer.json()]
    return {
        city: Weather(round(r["temperature_2m"]), r["precipitation"] > 0)
        for city, r in zip(CITIES, readings, strict=True)
    }


async def weather_in(city: str) -> Weather | None:
    global _now, _good_until
    if not config.weather_url:
        return None
    if time.monotonic() >= _good_until:
        try:
            _now, _good_until = await _fetch(), time.monotonic() + KEEP
        except Exception as error:  # whatever goes wrong, the page must still load
            log.warning("No weather: %r", error)
            _now, _good_until = {}, time.monotonic() + RETRY_AFTER
    return _now.get(city)
