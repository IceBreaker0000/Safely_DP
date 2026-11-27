"""Fetch available FIRMS dates for a resolved city or country."""

import json
from datetime import date, datetime, timedelta, timezone
from threading import Condition

from cachetools import TTLCache, cached
from fastapi import HTTPException

from . import firms_client, locations, nasa_services
from .coverage import source_missing_days

ONE_DAY = timedelta(days=1)
SEARCH_CACHE = TTLCache(maxsize=32 * 1024 * 1024, ttl=900, getsizeof=len)


def contiguous_ranges(days: list[date]) -> list[tuple[date, date]]:
    if not days:
        return []
    ranges = []
    first = previous = days[0]
    for day in days[1:]:
        if (day - previous).days != 1:
            ranges.append((first, previous))
            first = day
        previous = day
    ranges.append((first, previous))
    return ranges


def available_days(source: str, requested: list[date]) -> tuple[list[date], str]:
    available = firms_client.available_ranges(source)
    covered = [day for day in requested if any(start <= day <= end for start, end in available)]
    if not covered:
        return [], "not_checked"

    outage_feed = nasa_services.missing_data()
    outage_status = outage_feed["status"]
    if outage_status == "available":
        outages = source_missing_days(outage_feed["rows"], source, covered[0], covered[-1])
        missing = {date.fromisoformat(row["date"]) for row in outages}
        covered = [day for day in covered if day not in missing]
    return covered, outage_status


def acquisition(row: dict) -> tuple[float, float, datetime]:
    try:
        latitude, longitude = float(row["latitude"]), float(row["longitude"])
        clock = row["acq_time"].strip()
        if not (-90 <= latitude <= 90 and -180 <= longitude <= 180) or not (1 <= len(clock) <= 4 and clock.isascii() and clock.isdigit()):
            raise ValueError("Invalid detection coordinates or time")
        day = date.fromisoformat(row["acq_date"])
        hour, minute = divmod(int(clock), 100)
        stamp = datetime(day.year, day.month, day.day, hour, minute, tzinfo=timezone.utc)
        return latitude, longitude, stamp
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise firms_client.FIRMSException(502, "FIRMS returned a detection with invalid coordinates or acquisition time.") from exc


def fetch_detections(area: locations.SearchArea, source: str, ranges: list[tuple[date, date]]) -> list[dict]:
    boxes = [",".join(f"{value:.8f}" for value in bounds) for bounds in area.boxes]
    detections = {}
    for start, end in ranges:
        while start <= end:
            days = min(5, (end - start).days + 1)
            batch_end = start + timedelta(days=days - 1)
            for bounds in boxes:
                for row in firms_client.fetch_area(source, bounds, days, start):
                    lat, lon, stamp = acquisition(row)
                    if not start <= stamp.date() <= batch_end or not area.contains(lat, lon):
                        continue
                    identity = (stamp, lat, lon, row.get("satellite"), row.get("instrument"))
                    detections.setdefault(identity, {
                        **row, "latitude": lat, "longitude": lon,
                        "timestamp": stamp.isoformat().replace("+00:00", "Z"),
                    })
            start = batch_end + ONE_DAY
    return sorted(detections.values(), key=lambda row: (row["timestamp"], row["latitude"], row["longitude"]))


def date_range(start: date, end: date) -> dict:
    return {"start": start.isoformat(), "end": end.isoformat()}


@cached(SEARCH_CACHE, condition=Condition())
def cached_search(kind: str, name: str, source: str, end: date, days: int, radius_km: float | None, city_id: int | None) -> bytes:
    try:
        start = end - timedelta(days=days - 1)
    except OverflowError as exc:
        raise HTTPException(422, "The requested date range is invalid.") from exc
    if kind == "city":
        area = locations.resolve_city(name, radius_km, city_id=city_id)
    else:
        area = locations.resolve_country(name, code_only=kind == "country_code")

    requested = [start + timedelta(days=offset) for offset in range(days)]
    covered, outage_status = available_days(source, requested)
    ranges = contiguous_ranges(covered)
    unavailable = contiguous_ranges(sorted(set(requested) - set(covered)))
    detections = fetch_detections(area, source, ranges)
    status = "complete" if not unavailable else "partial" if ranges else "unavailable"
    result = {
        "status_code": 200,
        "requested_location": {"type": "city" if kind == "city" else "country", "query": name},
        "resolved_location": area.location,
        "search_area": {**area.description, "bounding_boxes": area.boxes},
        "requested_date_range": date_range(start, end),
        "covered_date_range": date_range(covered[0], covered[-1]) if covered else None,
        "coverage": {
            "status": status,
            "covered_ranges": [date_range(first, last) for first, last in ranges],
            "unavailable_ranges": [date_range(first, last) for first, last in unavailable],
            "outage_feed_status": outage_status,
        },
        "source": source,
        "timezone": "UTC",
        "count": len(detections),
        "detections": detections,
    }
    return json.dumps(result, separators=(",", ":")).encode()


def search_location(kind: str, name: str, source: str, days: int, end_date: date | None,
                    radius_km: float | None = None, city_id: int | None = None) -> dict:
    today = datetime.now(timezone.utc).date()
    end = end_date or today
    if end > today:
        raise HTTPException(422, "end_date must not be in the future.")
    return json.loads(cached_search(kind, name.strip(), source, end, days, radius_km, city_id))
