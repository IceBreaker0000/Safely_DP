"""City-based forecast endpoint for Open-Meteo."""

from datetime import datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request

from backend.integrations.open_meteo.forecast_client import (
    SOURCE,
    UNITS,
    UTC,
    ProviderError,
    fetch_forecast,
    geocode_city,
    iso,
)

router = APIRouter(tags=["Open-Meteo"])


@router.get("/api/weather", include_in_schema=False)
@router.get("/api/v1/open-meteo/forecast", responses={
    "4XX": {"description": "Missing or invalid city query (400), or city not found (404)."},
    503: {"description": "Open-Meteo is unavailable or returned unusable data."},
})
def weather(request: Request, city: Annotated[str, Query(description="City name")]):
    city = city.strip()
    if not city or len(request.query_params.multi_items()) != 1:
        raise HTTPException(400, "Provide only one query parameter, city, with a city name.")

    (lat, lon), location = geocode_city(city)
    rows = fetch_forecast(lat, lon)
    now = datetime.now(UTC)
    start = now.replace(minute=0, second=0, microsecond=0)
    end = start + timedelta(days=7)
    freshness_limit = now + timedelta(hours=2)
    hourly = []
    has_upcoming_data = False
    for row in rows:
        timestamp = datetime.fromisoformat(row["time"])
        if start <= timestamp < end:
            hourly.append(row)
            if now <= timestamp <= freshness_limit:
                has_upcoming_data = True
    if not has_upcoming_data:
        raise ProviderError("Weather provider returned an empty or outdated forecast.")

    return {
        "location": location,
        "collected_at": iso(now),
        "source": SOURCE,
        "timezone": "UTC",
        "units": UNITS,
        "hourly": hourly,
    }
