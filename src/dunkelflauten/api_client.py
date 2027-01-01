"""Thin client for the parts of the Energy-Charts API used by this project.

Data source: https://api.energy-charts.info/ (operated by Fraunhofer ISE).
Please respect the API's rate limits (see /README.md) and cache results
locally instead of re-fetching on every run.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any
from typing import NamedTuple

import requests

API_BASE_URL = "https://api.energy-charts.info"
REQUEST_TIMEOUT_SECONDS = 60


class EnergyChartsError(RuntimeError):
    """Base error for failed Energy-Charts requests."""


class EnergyChartsUnavailableError(EnergyChartsError):
    """Energy-Charts is unreachable, overloaded or answered unexpectedly.

    This covers connection/TLS errors, timeouts, HTTP 5xx, rate limiting (429)
    and responses that are not the expected JSON. The CLI reports these as an
    API outage and aborts without writing the affected year.
    """


class EnergyChartsRequestError(EnergyChartsError):
    """Energy-Charts rejected the request (HTTP 4xx, other than 429)."""


class DailyShare(NamedTuple):
    day: date
    renewable_share_percent: float


def _request_url(path: str, params: dict[str, Any] | None) -> str:
    """Return the full request URL, including query parameters, for messages."""
    request = requests.Request("GET", f"{API_BASE_URL}{path}", params=params)
    return request.prepare().url or f"{API_BASE_URL}{path}"


def get_json(path: str, params: dict[str, Any] | None = None) -> Any:
    """GET JSON from Energy-Charts and translate transport failures.

    All callers share this function so an outage is reported consistently for
    both the renewable-share and the public-power endpoint.
    """
    url = _request_url(path, params)
    try:
        response = requests.get(
            f"{API_BASE_URL}{path}",
            params=params,
            timeout=REQUEST_TIMEOUT_SECONDS,
        )
    except requests.Timeout as exc:
        raise EnergyChartsUnavailableError(
            f"timeout after {REQUEST_TIMEOUT_SECONDS} s (GET {url}): {exc}"
        ) from exc
    except requests.exceptions.SSLError as exc:
        raise EnergyChartsUnavailableError(
            f"TLS/SSL connection failed (GET {url}): {exc}"
        ) from exc
    except requests.ConnectionError as exc:
        raise EnergyChartsUnavailableError(
            f"connection failed (GET {url}): {exc}"
        ) from exc
    except requests.RequestException as exc:
        raise EnergyChartsUnavailableError(
            f"request failed (GET {url}): {type(exc).__name__}: {exc}"
        ) from exc

    try:
        response.raise_for_status()
    except requests.HTTPError as exc:
        status = response.status_code
        reason = f"HTTP {status}"
        if response.reason:
            reason = f"{reason} {response.reason}"
        request_url = response.url or url
        if status == 429:
            raise EnergyChartsUnavailableError(
                f"rate limited ({reason}; GET {request_url})"
            ) from exc
        if status >= 500:
            raise EnergyChartsUnavailableError(
                f"server error ({reason}; GET {request_url})"
            ) from exc
        raise EnergyChartsRequestError(
            f"request rejected ({reason}; GET {request_url})"
        ) from exc

    try:
        return response.json()
    except ValueError as exc:
        content_type = response.headers.get("Content-Type", "unknown")
        raise EnergyChartsUnavailableError(
            "invalid JSON response "
            f"(HTTP {response.status_code}, Content-Type: {content_type}; GET {response.url or url})"
        ) from exc


def find_missing_days(
    daily_shares: list[DailyShare], start: date, end: date
) -> list[date]:
    """Return calendar days in [start, end] that have no renewable-share value."""
    available = {entry.day for entry in daily_shares if start <= entry.day <= end}
    missing: list[date] = []
    day = start
    while day <= end:
        if day not in available:
            missing.append(day)
        day = date.fromordinal(day.toordinal() + 1)
    return missing


def get_daily_renewable_share(country: str = "de", year: int = -1) -> list[DailyShare]:
    """Fetch the average daily renewable share of load for one calendar year.

    Uses GET /ren_share_daily_avg. ``year=-1`` returns the trailing 365 days.
    Returns a list of (day, share) sorted chronologically; days with a
    missing (null) value are omitted.
    """
    payload = get_json("/ren_share_daily_avg", {"country": country, "year": year})

    if (
        not isinstance(payload, dict)
        or not isinstance(payload.get("days"), list)
        or not isinstance(payload.get("data"), list)
    ):
        raise EnergyChartsUnavailableError(
            "unexpected response from /ren_share_daily_avg: "
            "missing 'days' or 'data' list"
        )

    days: list[str] = payload["days"]
    values: list[float | None] = payload["data"]
    if len(days) != len(values):
        raise EnergyChartsUnavailableError(
            "unexpected response from /ren_share_daily_avg: "
            f"'days' has {len(days)} entries but 'data' has {len(values)}"
        )

    result: list[DailyShare] = []
    for day_str, value in zip(days, values):
        if value is None:
            continue
        try:
            day = datetime.strptime(day_str, "%d.%m.%Y").date()
        except (TypeError, ValueError) as exc:
            raise EnergyChartsUnavailableError(
                f"unexpected response from /ren_share_daily_avg: invalid day {day_str!r}"
            ) from exc
        result.append(DailyShare(day=day, renewable_share_percent=value))

    result.sort(key=lambda entry: entry.day)
    return result


def get_daily_renewable_share_range(
    country: str, start: date, end: date
) -> list[DailyShare]:
    """Fetch daily renewable shares covering [start, end], across calendar-year boundaries."""
    all_shares: dict[date, float] = {}
    for year in range(start.year, end.year + 1):
        for entry in get_daily_renewable_share(country=country, year=year):
            all_shares[entry.day] = entry.renewable_share_percent

    return sorted(
        (DailyShare(day=day, renewable_share_percent=share)
         for day, share in all_shares.items()
         if start <= day <= end),
        key=lambda entry: entry.day,
    )
