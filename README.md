# Safely.ai

Safely is a FastAPI backend for city forecasts from Open-Meteo and fire
detections from NASA FIRMS.

## Run locally

From the project root:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r backend/requirements.txt
.venv/bin/python -m backend.main
```

Open <http://127.0.0.1:5001> to enter a city or
<http://127.0.0.1:5001/docs> for the API reference. Set `PORT` to change the port.

## API routes

All routes in the table use `GET`.

| API | Route | Returns |
| --- | --- | --- |
| Open-Meteo | `/api/v1/open-meteo/forecast?city=London` | Hourly forecast for a city |
| NASA FIRMS | `/api/v1/nasa-firms/detections` | Satellite fire detections for a bounding box |
| NASA FIRMS | `/api/v1/nasa-firms/search?city=Baku` or `?country=Azerbaijan` | Named-place search for up to 30 days |
| NASA FIRMS | `/api/v1/nasa-firms/availability` | Dates available for a dataset |
| NASA FIRMS | `/api/v1/nasa-firms/datasets` | Supported dataset identifiers |
| NASA FIRMS | `/api/v1/nasa-firms/outages` | Reported gaps in NASA data |
| NASA FIRMS | `/api/v1/nasa-firms/quota` | Usage and limits for the configured key |
| NASA FIRMS | `/api/v1/nasa-firms/countries` | Country names, codes, and bounding boxes from the local boundary dataset |
| NASA FIRMS | `/api/v1/nasa-firms/countries/{country_code}/detections` | Country-polygon search using a three-letter code |
| Safely | `/api/health` | Server health |

The earlier URLs, including `/api/weather` and `/api/v1/fires`, remain available
for existing clients. The API documentation lists the paths above.

## Open-Meteo forecast

```http
GET /api/v1/open-meteo/forecast?city=London
```

Pass one city name. The backend resolves it through Open-Meteo and returns the
matched location, collection time, units, and up to 168 hourly records in UTC.
Each record contains temperature, rain, showers, total precipitation,
precipitation probability, snowfall, wind speed, gusts, and a weather code.
Missing measurements are JSON `null`.

## NASA FIRMS

The direct NASA FIRMS routes use the client from FireHarmonics `endpoint-fix`
(`7044021`). Safely serves them from the same FastAPI process as Open-Meteo.

Set `NASA_FIRMS_MAP_KEY` in the process environment or in
`backend/integrations/nasa_firms/.env`. Request
`/api/v1/nasa-firms/detections?area=-125,32,-114,42&day_range=1` for detections in a
bounding box. Omit `date` for the latest data.

### Search by city or country

```http
GET /api/v1/nasa-firms/search?city=Baku&radius_km=25
GET /api/v1/nasa-firms/search?country=Azerbaijan&day_range=30
GET /api/v1/nasa-firms/countries/AZE/detections?day_range=30
```

Pass exactly one of `city` and `country`. City searches default to a 25 km
radius and accept `radius_km` from 0.1 to 500. A name with multiple matches
returns HTTP 409 and `detail.choices`. Use a qualified city name such as
`Springfield, Illinois` or send the choice's `city_id` with the city name.
An unknown name returns HTTP 404.

Name searches default to 30 UTC dates through today. Use `day_range` (1–30),
`end_date` (inclusive, `YYYY-MM-DD`), or `source` (default `VIIRS_NOAA20_NRT`)
to change the request. The country-code route defaults to one day. Safely
checks NASA's dataset availability first and queries the available dates in
non-overlapping batches of at most five days. Successful searches are cached
in memory for 15 minutes.

The response contains `requested_location`, `resolved_location`, `search_area`,
`source`, `count`, and `detections` with numeric coordinates and UTC `timestamp`.
The country-code route adds `country_code` and returns the list under `rows`. Use
`coverage.covered_ranges` and `coverage.unavailable_ranges` to tell which dates
were queried. A successful search can return zero detections. The coverage
fields describe dataset availability and retrieved dates, and satellite
observations depend on local overpasses and conditions.

Countries use [Natural Earth Admin 0 Countries](https://www.naturalearthdata.com/downloads/10m-cultural-vectors/10m-admin-0-countries/)
at 1:10m, [version 5.1.2](https://github.com/nvkelso/natural-earth-vector/blob/f1890d9f152c896d250a77557a5751a93d494776/geojson/ne_10m_admin_0_countries.geojson).
The bundled public-domain GeoJSON retains the published polygons and the
country names and code fields used for lookup. Country searches count points in
the polygon interior, including separate land areas. The dataset uses
generalised de facto boundaries. [Natural Earth terms of use](https://www.naturalearthdata.com/about/terms-of-use/)
