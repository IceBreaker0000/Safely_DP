"""Run Safely's FastAPI app with `python -m backend.main`."""

import os
from datetime import datetime
from http import HTTPStatus
from pathlib import Path

import uvicorn
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException

from backend.api.nasa_firms_routes import router as nasa_firms_router
from backend.api.open_meteo_routes import router as open_meteo_router
from backend.integrations.open_meteo.forecast_client import UTC, CityNotFound, ProviderError, iso

FRONTEND_DIR = Path(__file__).resolve().parents[1] / "frontend"

app = FastAPI(title="Safely")
app.mount("/static", StaticFiles(directory=FRONTEND_DIR), name="static")
app.include_router(open_meteo_router)
app.include_router(nasa_firms_router)


def api_error(status, code, message, headers=None):
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status, headers=headers)


@app.exception_handler(RequestValidationError)
async def invalid_query(request, exc):
    return api_error(400, "invalid_input", "Provide a city name in the city query parameter.")


@app.exception_handler(CityNotFound)
async def city_not_found(request, exc):
    return api_error(404, "city_not_found", str(exc))


@app.exception_handler(ProviderError)
async def provider_unavailable(request, exc):
    return api_error(503, "provider_unavailable", str(exc))


@app.exception_handler(HTTPException)
async def http_error(request, exc):
    code = "invalid_input" if exc.status_code == 400 else HTTPStatus(exc.status_code).name.lower()
    return api_error(exc.status_code, code, exc.detail, exc.headers)


@app.middleware("http")
async def api_headers(request, call_next):
    response = await call_next(request)
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@app.get("/", include_in_schema=False)
def homepage():
    return FileResponse(FRONTEND_DIR / "page1.html")


@app.get("/api/health")
def health():
    return {"status": "ok", "service": "Safely", "time": iso(datetime.now(UTC))}


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("PORT", "5001")))
