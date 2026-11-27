"""Additional documented FIRMS services and the optional published outage feed."""

import re
from datetime import datetime, timezone

from . import firms_client
from .coverage import parse_missing_table


def now():
    return datetime.now(timezone.utc).isoformat()


def missing_data(api="global"):
    url = firms_client.api_base(api) + "/missing_data/?action=fetch_data"
    try:
        payload = firms_client.get_response(url, 15).json()
        rows = parse_missing_table(payload)
    except (firms_client.FIRMSException, ValueError, TypeError):
        return {
            "status": "unavailable",
            "checked_at": now(),
            "rows": [],
            "explanation": "The optional NASA published outage feed could not be verified. Coverage remains unknown.",
            "documentation_url": firms_client.api_base(api) + "/missing_data/",
        }
    return {
        "status": "available",
        "checked_at": now(),
        "rows": rows,
        "documentation_url": firms_client.api_base(api) + "/missing_data/",
        "notes": [
            "This is the website table feed, not a versioned API.",
            "NRT gaps are only listed beyond the corresponding standard-product end date.",
            "No listed outage does not establish local cloud-free observation.",
        ],
    }


def quota_status():
    try:
        key = firms_client.get_map_key()
    except firms_client.FIRMSException:
        return {"status": "not_configured", "configured": False, "checked_at": now()}
    try:
        payload = firms_client.get_response(
            "https://firms.modaps.eosdis.nasa.gov/mapserver/mapkey_status/?MAP_KEY="
            + key
        ).json()
        limit, used = (
            int(payload["transaction_limit"]),
            int(payload["current_transactions"]),
        )
        if limit <= 0 or used < 0:
            raise ValueError
        interval = re.fullmatch(
            r"\s*(\d+)\s*(minutes?|seconds?)\s*",
            str(payload.get("transaction_interval", "")).lower(),
        )
        seconds = (
            int(interval[1]) * (60 if interval[2].startswith("minute") else 1)
            if interval
            else 600
        )
        if not 1 <= seconds <= 86400:
            raise ValueError("Invalid transaction interval")
        # Only documented numeric fields are exposed. Never echo arbitrary upstream text.
        return {
            "status": "available",
            "configured": True,
            "transaction_limit": limit,
            "current_transactions": used,
            "remaining_transactions": max(0, limit - used),
            "usage_fraction": used / limit,
            "transaction_interval_seconds": seconds,
            "checked_at": now(),
            "notes": ["A single HTTP request can consume multiple transactions."],
        }
    except (firms_client.FIRMSException, ValueError, TypeError, KeyError):
        return {
            "status": "unavailable",
            "configured": True,
            "checked_at": now(),
            "explanation": "NASA quota could not be verified. HTTP rate-limit responses will still be respected.",
        }
