"""FireHarmonics' direct NASA FIRMS endpoints in the Safely app."""

import os
import re
from datetime import date, datetime, timezone
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from starlette.exceptions import HTTPException as StarletteHTTPException

from backend.integrations.nasa_firms import firms_client, locations, nasa_services
from backend.integrations.nasa_firms.coverage import source_missing_days
from backend.integrations.nasa_firms.schemas import (
    DEFAULT_SOURCE,
    ErrorResponse,
    FireDataResponse,
    ParsedDataResponse,
    Source,
)
from backend.integrations.nasa_firms.search import search_location


SOURCE = DEFAULT_SOURCE.value


def require_live_downloads():
    if os.getenv("FIREHARMONICS_READ_ONLY", "false").lower() == "true":
        raise HTTPException(
            403, "Live NASA downloads and uploads are disabled in this demo"
        )


async def http_error_handler(exc: StarletteHTTPException):
    content = {
        "status_code": exc.status_code,
        "detail": exc.detail,
        "recoverable": getattr(exc, "recoverable", False),
    }
    if getattr(exc, "retry_after", None):
        content["retry_after_seconds"] = exc.retry_after
    return JSONResponse(
        status_code=exc.status_code, content=content, headers=exc.headers
    )


async def validation_error_handler(exc: RequestValidationError):
    return JSONResponse(
        status_code=422,
        content=jsonable_encoder(
            {
                "status_code": 422,
                "detail": "Request validation failed",
                "errors": [
                    {
                        key: value
                        for key, value in item.items()
                        if key not in {"input", "ctx"}
                    }
                    for item in exc.errors()
                ],
                "recoverable": False,
            },
            custom_encoder={ValueError: str},
        ),
    )


class FIRMSRoute(APIRoute):
    """Keep the original FIRMS error responses local to its routes."""

    def get_route_handler(self):
        handler = super().get_route_handler()

        async def route_handler(request: Request):
            try:
                return await handler(request)
            except RequestValidationError as exc:
                return await validation_error_handler(exc)
            except StarletteHTTPException as exc:
                return await http_error_handler(exc)

        return route_handler


router = APIRouter(
    route_class=FIRMSRoute,
    tags=["NASA FIRMS"],
    responses={
        500: {"model": ErrorResponse, "description": "Missing configuration or internal failure"},
        502: {"model": ErrorResponse, "description": "NASA request or CSV failure"},
        504: {"model": ErrorResponse, "description": "NASA request timeout"},
    },
)


@router.get("/fires", response_model=FireDataResponse, include_in_schema=False)
@router.get("/api/v1/fires", response_model=FireDataResponse, include_in_schema=False)
@router.get("/api/v1/nasa-firms/detections", response_model=FireDataResponse)
def fire_detections(
    source: Source = DEFAULT_SOURCE,
    area: str = Query(default="world", max_length=160),
    day_range: int = Query(default=1, ge=1, le=5),
    selected_date: date | None = Query(default=None, alias="date"),
    api: str = Query(default="global", pattern="^(global|usfs)$"),
):
    """All raw CSV columns and string values. Area is world or west,south,east,north."""
    require_live_downloads()
    area = firms_client.validate_area(area)
    if selected_date and selected_date > datetime.now(timezone.utc).date():
        raise HTTPException(422, "date must not be in the future")
    rows = firms_client.fetch_area(source.value, area, day_range, selected_date, api=api)
    return FireDataResponse(
        source=source.value,
        api=api,
        area=area,
        date=str(selected_date) if selected_date else None,
        day_range=day_range,
        count=len(rows),
        rows=rows,
    )


@router.get("/availability", response_model=ParsedDataResponse, include_in_schema=False)
@router.get("/api/v1/availability", response_model=ParsedDataResponse, include_in_schema=False)
@router.get("/api/v1/nasa-firms/availability", response_model=ParsedDataResponse)
def availability(
    source: str = Query(default=SOURCE),
    api: str = Query(default="global", pattern="^(global|usfs)$"),
):
    require_live_downloads()
    if source != "ALL" and source not in {item.value for item in Source}:
        raise HTTPException(422, "source must be ALL or a documented FIRMS source")
    rows = firms_client.fetch_availability(source, api=api)
    return ParsedDataResponse(source=source, api=api, count=len(rows), rows=rows)


@router.get("/api/v1/sources", include_in_schema=False)
@router.get("/api/v1/nasa-firms/datasets")
def sources():
    return {
        "status_code": 200,
        "default": SOURCE,
        "sources": [item.value for item in Source],
        "area_day_range": {"min": 1, "max": 5},
        "location_search_day_range": {"min": 1, "max": 30},
        "notes": [
            "S-NPP observation delivery ended on 2026-11-02. Use NOAA-20 or NOAA-21 for current observations.",
            "LANDSAT_NRT covers the US and Canada only. Check availability before requesting dates.",
        ],
        "documentation": {
            "area": "https://firms.modaps.eosdis.nasa.gov/api/area/",
            "availability": "https://firms.modaps.eosdis.nasa.gov/api/data_availability/",
        },
    }


@router.get("/api/v1/nasa/missing-data", include_in_schema=False)
@router.get("/api/v1/nasa-firms/outages")
def missing_data(
    api: Literal["global", "usfs"] = "global",
    source: Source | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
):
    if start_date and end_date and start_date > end_date:
        raise HTTPException(422, "Invalid date range")
    value = nasa_services.missing_data(api)
    rows = value["rows"]
    if source:
        rows = source_missing_days(
            rows, source.value, start_date or date.min, end_date or date.max
        )
    else:
        rows = [
            row
            for row in rows
            if (start_date is None or row["date"] >= str(start_date))
            and (end_date is None or row["date"] <= str(end_date))
        ]
    value.update(status_code=200, rows=rows, count=len(rows))
    return value


@router.get("/api/v1/nasa/status", include_in_schema=False)
@router.get("/api/v1/nasa-firms/quota")
def status():
    return {"status_code": 200, **nasa_services.quota_status()}


@router.get("/api/v1/nasa-firms/search", responses={
    404: {"description": "No matching city or country"},
    409: {"description": "Ambiguous name with matching locations in detail.choices"},
})
def search_by_name(
    city: str | None = Query(default=None, min_length=1, max_length=160),
    country: str | None = Query(default=None, min_length=1, max_length=160),
    source: Source = DEFAULT_SOURCE,
    day_range: int = Query(default=30, ge=1, le=30),
    end_date: date | None = None,
    radius_km: float | None = Query(default=None, ge=0.1, le=500),
    city_id: int | None = Query(default=None, gt=0),
):
    """Search by city name and radius or by a country's geographic boundary."""
    require_live_downloads()
    if (city is None) == (country is None) or not (city or country or "").strip():
        raise HTTPException(422, "Provide exactly one non-empty city or country name.")
    if country is not None:
        if radius_km is not None or city_id is not None:
            raise HTTPException(422, "radius_km and city_id apply only to city searches.")
        return search_location("country", country, source.value, day_range, end_date)
    return search_location("city", city, source.value, day_range, end_date,
                           radius_km or locations.DEFAULT_RADIUS_KM, city_id)


@router.get("/api/v1/nasa/countries", include_in_schema=False)
@router.get("/api/v1/nasa-firms/countries")
def countries():
    rows = [
        {"country": country.name, "country_code": country.code,
         "extent": ",".join(map(str, country.geometry.bounds))}
        for country in locations.country_boundaries()
    ]
    return {
        "status_code": 200,
        "count": len(rows),
        "rows": rows,
        "notes": [
            f"Boundaries come from {locations.BOUNDARY_DATASET}."
        ],
    }


@router.get(
    "/api/v1/nasa/countries/{country_code}/fires", include_in_schema=False
)
@router.get("/api/v1/nasa-firms/countries/{country_code}/detections")
def country_fires(
    country_code: str,
    source: Source = DEFAULT_SOURCE,
    day_range: int = Query(default=1, ge=1, le=30),
    end_date: date | None = None,
):
    if os.getenv("FIREHARMONICS_READ_ONLY", "false").lower() == "true":
        raise HTTPException(403, "Live downloads are disabled in this demo")
    country_code = country_code.upper()
    if not re.fullmatch("[A-Z]{3}", country_code):
        raise HTTPException(422, "Use a three-letter country code")
    result = search_location("country_code", country_code, source.value, day_range, end_date)
    rows = result.pop("detections")
    result["country_code"] = country_code
    result["rows"] = [{**row, "latitude": str(row["latitude"]), "longitude": str(row["longitude"])} for row in rows]
    return result
