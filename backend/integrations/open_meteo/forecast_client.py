"""Client for Open-Meteo geocoding and hourly forecasts."""

import math
from datetime import datetime, timedelta, timezone

import httpx

UTC = timezone.utc
GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
SOURCE = {"name": "Open-Meteo", "url": "https://open-meteo.com/"}
UNITS = {
    "temperature_2m": "°C",
    "rain": "mm",
    "showers": "mm",
    "precipitation": "mm",
    "precipitation_probability": "%",
    "snowfall": "cm",
    "wind_speed_10m": "km/h",
    "wind_gusts_10m": "km/h",
    "weather_code": "WMO",
}


class ProviderError(Exception):
    pass


class CityNotFound(Exception):
    pass


def iso(value):
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def coordinates(values):
    result = []
    for key, bound in (("latitude", 90), ("longitude", 180)):
        try:
            raw = values[key]
            if isinstance(raw, bool):
                raise ValueError
            value = float(raw)
            if not math.isfinite(value) or not -bound <= value <= bound:
                raise ValueError
        except (KeyError, ValueError, TypeError, OverflowError):
            raise ValueError(f"{key} must be a number between {-bound} and {bound}.") from None
        result.append(round(value, 4))
    return tuple(result)


def request_json(url, params):
    response = httpx.get(url, params=params, timeout=httpx.Timeout(15.0, connect=5.0))
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict) or payload.get("error"):
        raise ValueError("Invalid Open-Meteo response")
    return payload


def geocode_city(city):
    try:
        payload = request_json(GEOCODING_URL, {"name": city, "count": 1, "language": "en"})
        matches = payload.get("results", [])
        if not isinstance(matches, list):
            raise ValueError("Invalid geocoding results")
        if not matches:
            raise CityNotFound(f"No matching city found for {city!r}.")
        place = matches[0]
        name = place["name"]
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Missing city name")
        return coordinates(place), {"city": name, "region": place.get("admin1"), "country": place.get("country")}
    except (httpx.HTTPError, ValueError, TypeError, KeyError, OverflowError) as exc:
        raise ProviderError("Open-Meteo city search is unavailable or returned unusable data.") from exc


def normalize_forecast(payload):
    if not isinstance(payload, dict) or payload.get("error"):
        raise ValueError("Invalid forecast response")
    hourly = payload.get("hourly")
    if not isinstance(hourly, dict):
        raise ValueError("Missing hourly forecast")
    times = hourly.get("time")
    if not isinstance(times, list) or not times:
        raise ValueError("Missing hourly timeline")
    for key in UNITS:
        values = hourly.get(key)
        if not isinstance(values, list) or len(values) != len(times):
            raise ValueError(f"Hourly {key} values must align with the forecast timeline")

    rows = []
    previous = None
    for index, value in enumerate(times):
        stamp = datetime.fromisoformat(value)
        stamp = stamp.replace(tzinfo=UTC) if stamp.tzinfo is None else stamp.astimezone(UTC)
        if previous is not None and stamp - previous != timedelta(hours=1):
            raise ValueError("Expected consecutive hourly forecast data")
        previous = stamp
        row = {"time": iso(stamp)}
        for key in UNITS:
            number = hourly[key][index]
            if number is not None:
                if isinstance(number, bool) or not isinstance(number, (int, float)) or not math.isfinite(number):
                    raise ValueError(f"Invalid hourly {key} measurement")
                if key != "temperature_2m" and number < 0:
                    raise ValueError(f"Negative hourly {key} measurement")
                if key == "precipitation_probability" and number > 100:
                    raise ValueError("Hourly precipitation probability must be between 0 and 100")
            row[key] = number
        rows.append(row)
    return rows


def fetch_forecast(latitude, longitude):
    try:
        payload = request_json(FORECAST_URL, {
            "latitude": latitude,
            "longitude": longitude,
            "hourly": ",".join(UNITS),
            "forecast_days": 8,
            "timezone": "GMT",
            "temperature_unit": "celsius",
            "wind_speed_unit": "kmh",
            "precipitation_unit": "mm",
        })
        return normalize_forecast(payload)
    except (httpx.HTTPError, ValueError, TypeError, KeyError, OverflowError) as exc:
        raise ProviderError("Weather provider is unavailable or returned unusable data.") from exc
