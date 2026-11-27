"""Existing request sources and response schemas for NASA FIRMS."""

from enum import Enum
from typing import Literal

from pydantic import BaseModel


class Source(str, Enum):
    landsat = "LANDSAT_NRT"
    modis = "MODIS_NRT"
    modis_standard = "MODIS_SP"
    noaa20 = "VIIRS_NOAA20_NRT"
    noaa20_standard = "VIIRS_NOAA20_SP"
    noaa21 = "VIIRS_NOAA21_NRT"
    noaa21_standard = "VIIRS_NOAA21_SP"
    snpp = "VIIRS_SNPP_NRT"
    snpp_standard = "VIIRS_SNPP_SP"


DEFAULT_SOURCE = Source.noaa20


class ParsedDataResponse(BaseModel):
    status_code: Literal[200] = 200
    source: str
    api: Literal["global", "usfs"] = "global"
    count: int
    rows: list[dict[str, str]]


class FireDataResponse(ParsedDataResponse):
    area: str
    date: str | None
    day_range: int


class ErrorResponse(BaseModel):
    status_code: int
    detail: str
    recoverable: bool = False
