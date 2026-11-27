"""Resolve named places and provide FIRMS query bounds and point filters."""

import gzip
import json
import math
import re
import unicodedata
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import httpx
from fastapi import HTTPException
from shapely import contains_xy, make_valid, prepare, union_all
from shapely.geometry import box, mapping, shape
from shapely.geometry.base import BaseGeometry

from .firms_client import FIRMSException

GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search"
BOUNDARY_DATASET = "Natural Earth Admin 0 Countries 1:10m v5.1.2"
BOUNDARY_FILE = Path(__file__).with_name("data") / "countries.geojson.gz"
EARTH_RADIUS_KM = 6371.0088
DEFAULT_RADIUS_KM = 25.0
Bounds = tuple[float, float, float, float]


@dataclass(frozen=True)
class SearchArea:
    location: dict
    boxes: tuple[Bounds, ...]
    description: dict
    contains: Callable[[float, float], bool]


@dataclass(frozen=True)
class Country:
    name: str
    code: str
    aliases: frozenset[str]
    geometry: BaseGeometry


def normalize_name(name: str) -> str:
    text = unicodedata.normalize("NFKD", name.casefold())
    text = "".join(char for char in text if not unicodedata.combining(char))
    return " ".join(re.sub(r"[\W_]+", " ", text).split())


def ambiguous(name: str, choices: list[dict]) -> HTTPException:
    return HTTPException(409, {"message": f"Multiple locations match {name!r}.", "choices": choices})


def city_matches(name: str) -> list[dict]:
    try:
        response = httpx.get(
            GEOCODING_URL, params={"name": name, "count": 50, "language": "en"}, timeout=10
        )
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict) or payload.get("error"):
            raise ValueError("Invalid geocoding payload")
        results = payload.get("results", [])
        if not isinstance(results, list) or any(
            not isinstance(row, dict) or not isinstance(row.get("name"), str) for row in results
        ):
            raise ValueError("Invalid geocoding results")
        return [row for row in results if str(row.get("feature_code", "")).startswith("PPL")]
    except (httpx.HTTPError, ValueError) as exc:
        raise FIRMSException(502, "The city geocoder is unavailable.", recoverable=True) from exc


def city_coordinates(row: dict) -> tuple[float, float]:
    try:
        latitude, longitude = float(row["latitude"]), float(row["longitude"])
        if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
            raise ValueError("Invalid coordinates")
        return latitude, longitude
    except (KeyError, TypeError, ValueError) as exc:
        raise FIRMSException(502, "The city geocoder returned invalid coordinates.") from exc


def city_details(row: dict) -> dict:
    latitude, longitude = city_coordinates(row)
    return {
        "city_id": row.get("id"), "name": row["name"], "region": row.get("admin1"),
        "country": row.get("country"), "country_code": row.get("country_code"),
        "latitude": latitude, "longitude": longitude,
    }


def resolve_city(name: str, radius_km: float, *, city_id: int | None = None) -> SearchArea:
    city_name = normalize_name(name.split(",", 1)[0])
    exact = [row for row in city_matches(name) if normalize_name(row.get("name") or "") == city_name]
    if city_id is not None:
        exact = [row for row in exact if row.get("id") == city_id]
    if not exact:
        raise HTTPException(404, f"No city matches {name!r}.")

    significant = [row for row in exact if row.get("population") or row.get("feature_code") == "PPLC"]
    candidates = significant or exact
    if len(candidates) > 1:
        raise ambiguous(name, [city_details(row) for row in candidates[:10]])

    selected = city_details(candidates[0])
    latitude, longitude = selected["latitude"], selected["longitude"]
    center = {"latitude": latitude, "longitude": longitude}
    return SearchArea(
        location={"type": "city", **selected},
        boxes=circle_bounds(latitude, longitude, radius_km),
        description={"type": "circle", "center": center, "radius_km": radius_km},
        contains=lambda lat, lon: distance_km(latitude, longitude, lat, lon) <= radius_km,
    )


def circle_bounds(latitude: float, longitude: float, radius_km: float) -> tuple[Bounds, ...]:
    angle = radius_km / EARTH_RADIUS_KM
    lat, lon = math.radians(latitude), math.radians(longitude)
    south = max(-90.0, math.degrees(lat - angle))
    north = min(90.0, math.degrees(lat + angle))
    if south == -90.0 or north == 90.0:
        return ((-180.0, south, 180.0, north),)
    longitude_delta = math.asin(min(1.0, math.sin(angle) / math.cos(lat)))
    west, east = math.degrees(lon - longitude_delta), math.degrees(lon + longitude_delta)
    if west < -180.0:
        return ((west + 360.0, south, 180.0, north), (-180.0, south, east, north))
    if east > 180.0:
        return ((west, south, 180.0, north), (-180.0, south, east - 360.0, north))
    return ((west, south, east, north),)


def distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    a, b = math.radians(lat1), math.radians(lat2)
    latitude_delta, longitude_delta = b - a, math.radians(lon2 - lon1)
    value = math.sin(latitude_delta / 2) ** 2 + math.cos(a) * math.cos(b) * math.sin(longitude_delta / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(math.sqrt(min(1.0, max(0.0, value))))


@lru_cache(maxsize=1)
def country_boundaries() -> tuple[Country, ...]:
    with gzip.open(BOUNDARY_FILE, "rt", encoding="utf-8") as data_file:
        features = json.load(data_file)["features"]
    by_code = defaultdict(list)
    for feature in features:
        props = feature["properties"]
        code = props.get("ISO_A3") or props.get("ISO_A3_EH") or props["ADM0_A3"]
        geometry = shape(feature["geometry"])
        if not geometry.is_valid:
            geometry = make_valid(geometry)
        by_code[code].append((props, geometry))

    countries = []
    for code, components in by_code.items():
        props = next((props for props, _ in components if props["ADM0_A3"] == code), components[0][0])
        name = props.get("NAME_EN") or props["NAME"]
        geometry = components[0][1] if len(components) == 1 else union_all([part for _, part in components])
        aliases = frozenset(normalize_name(value) for value in (*props.values(), code, name))
        countries.append(Country(name, code, aliases, geometry))
    return tuple(sorted(countries, key=lambda country: country.name))


def country_boxes(geometry: BaseGeometry) -> tuple[Bounds, ...]:
    west, south, east, north = geometry.bounds
    if east - west <= 180:
        return ((west, south, east, north),)
    # Split features that span the antimeridian into two Area API requests.
    sides = (geometry.intersection(box(-180, -90, 0, 90)), geometry.intersection(box(0, -90, 180, 90)))
    return tuple(part.bounds for part in sides if not part.is_empty and part.area > 0)


def resolve_country(name: str, *, code_only: bool = False) -> SearchArea:
    key = normalize_name(name)
    countries = country_boundaries()
    if code_only:
        matches = [country for country in countries if country.code.casefold() == key]
    else:
        ambiguous_codes = {"congo": {"COG", "COD"}, "korea": {"PRK", "KOR"}}.get(key, set())
        matches = [country for country in countries if key in country.aliases or country.code in ambiguous_codes]
    if not matches:
        raise HTTPException(404, f"No country matches {name!r}.")
    if len(matches) > 1:
        raise ambiguous(name, [{"country": country.name, "country_code": country.code} for country in matches])

    country = matches[0]
    prepare(country.geometry)
    return SearchArea(
        location={"type": "country", "name": country.name, "country_code": country.code},
        boxes=country_boxes(country.geometry),
        description={"type": "polygon", "geometry": mapping(country.geometry), "boundary_dataset": BOUNDARY_DATASET},
        contains=lambda lat, lon: bool(contains_xy(country.geometry, lon, lat)),
    )
