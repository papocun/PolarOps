"""Current weather from Open-Meteo (CC-BY 4.0). It never invents data; it has no traffic."""

from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from time import monotonic, sleep
from typing import Any

import httpx

URL = "https://api.open-meteo.com/v1/forecast"
ATTRIBUTION = "Weather data by Open-Meteo.com (CC-BY 4.0)"
FIELDS = ("temperature_2m", "relative_humidity_2m", "precipitation", "wind_speed_10m")
CACHE_SECONDS = 600
ATTEMPTS = 3


@dataclass(frozen=True)
class WeatherResult:
    status: str  # ok, stale or unavailable
    latitude: float
    longitude: float
    observed_at: str = ""
    temperature_c: float | None = None
    humidity_percent: float | None = None
    precipitation_mm: float | None = None
    wind_speed_kmh: float | None = None
    age_seconds: int = 0
    reason: str = ""
    label: str = "current weather now, not an observation at the time of any telemetry"

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


class Weather:
    def __init__(
        self,
        enabled: bool,
        client: httpx.Client | None = None,
        pause: Callable[[float], None] = sleep,
    ) -> None:
        self._enabled = enabled
        self._client = client or httpx.Client(timeout=8)
        self._pause = pause
        self._cache: dict[tuple[float, float], tuple[float, WeatherResult]] = {}

    def current(self, latitude: float, longitude: float) -> WeatherResult:
        if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
            raise ValueError("coordinates are out of range")
        key = (round(latitude, 2), round(longitude, 2))
        cached = self._cache.get(key)
        if cached and monotonic() - cached[0] < CACHE_SECONDS:
            return replace(cached[1], age_seconds=int(monotonic() - cached[0]))
        if not self._enabled:
            return WeatherResult("unavailable", *key, reason="live calls are off")
        reason = ""
        for attempt in range(ATTEMPTS):
            try:
                result = self._fetch(*key)
                self._cache[key] = (monotonic(), result)
                return result
            except httpx.HTTPStatusError as error:
                reason = f"HTTP {error.response.status_code}"
                if error.response.status_code < 500:
                    break
            except httpx.HTTPError as error:
                reason = type(error).__name__
            except (ValueError, KeyError, TypeError):
                reason = "malformed response"
                break
            if attempt + 1 < ATTEMPTS:
                self._pause(2**attempt)
        if cached:
            age = int(monotonic() - cached[0])
            return replace(cached[1], status="stale", age_seconds=age, reason=reason)
        return WeatherResult("unavailable", *key, reason=reason)

    def _fetch(self, latitude: float, longitude: float) -> WeatherResult:
        response = self._client.get(
            URL,
            params={
                "latitude": latitude,
                "longitude": longitude,
                "current": ",".join(FIELDS),
                "timezone": "GMT",
            },
        )
        response.raise_for_status()
        current = response.json()["current"]
        temperature, humidity, rain, wind = (float(current[name]) for name in FIELDS)
        observed = datetime.fromisoformat(current["time"]).replace(tzinfo=UTC)
        return WeatherResult(
            "ok",
            latitude,
            longitude,
            observed.isoformat().replace("+00:00", "Z"),
            temperature,
            humidity,
            rain,
            wind,
        )
