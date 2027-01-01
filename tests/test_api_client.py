"""Tests for the Energy-Charts client and its outage reporting."""

import json
import shutil
import uuid
from datetime import date
from pathlib import Path

import pytest
import requests

from dunkelflauten import api_client, cli
from dunkelflauten.api_client import (
    DailyShare,
    EnergyChartsRequestError,
    EnergyChartsUnavailableError,
    find_missing_days,
    get_daily_renewable_share,
)
from dunkelflauten.energy_analysis import PowerTimeSeries, fetch_power_series


def _response(
    status: int = 200,
    body: bytes = b"",
    content_type: str = "application/json",
    reason: str | None = None,
    url: str = "https://api.energy-charts.info/test",
) -> requests.Response:
    response = requests.Response()
    response.status_code = status
    response.reason = reason or ("OK" if status < 400 else "Error")
    response.url = url
    response._content = body
    response.headers["Content-Type"] = content_type
    response.request = requests.Request("GET", url).prepare()
    return response


@pytest.fixture
def scratch_dir():
    """A writable scratch directory (see test_stats.py for why not tmp_path)."""
    path = Path(f".test_scratch_{uuid.uuid4().hex}")
    path.mkdir()
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def test_get_daily_renewable_share_parses_payload_and_drops_nulls(monkeypatch):
    payload = {
        "days": ["02.01.2026", "01.01.2026", "03.01.2026"],
        "data": [45.5, 50.0, None],
    }
    monkeypatch.setattr(
        api_client.requests,
        "get",
        lambda *args, **kwargs: _response(200, json.dumps(payload).encode()),
    )

    shares = get_daily_renewable_share("de", 2026)

    assert shares == [
        DailyShare(date(2026, 1, 1), 50.0),
        DailyShare(date(2026, 1, 2), 45.5),
    ]


def test_connection_error_is_reported_as_api_unavailable(monkeypatch):
    def fail(*args, **kwargs):
        raise requests.ConnectionError("TLS handshake failed")

    monkeypatch.setattr(api_client.requests, "get", fail)

    with pytest.raises(EnergyChartsUnavailableError) as info:
        get_daily_renewable_share("de", 2026)

    message = str(info.value)
    assert "connection failed" in message
    assert "api.energy-charts.info/ren_share_daily_avg" in message
    assert "country=de" in message
    assert "year=2026" in message
    assert "TLS handshake failed" in message


def test_timeout_is_reported_as_api_unavailable(monkeypatch):
    def fail(*args, **kwargs):
        raise requests.Timeout("read timed out")

    monkeypatch.setattr(api_client.requests, "get", fail)

    with pytest.raises(EnergyChartsUnavailableError, match="timeout after 60 s"):
        get_daily_renewable_share("de", 2026)


def test_gateway_timeout_is_reported_as_api_unavailable(monkeypatch):
    monkeypatch.setattr(
        api_client.requests,
        "get",
        lambda *args, **kwargs: _response(
            504,
            reason="Gateway Time-out",
            url="https://api.energy-charts.info/ren_share_daily_avg?country=de&year=2027",
        ),
    )

    with pytest.raises(EnergyChartsUnavailableError) as info:
        get_daily_renewable_share("de", 2027)

    message = str(info.value)
    assert "server error" in message
    assert "HTTP 504 Gateway Time-out" in message
    assert "year=2027" in message


def test_invalid_json_is_reported_as_api_unavailable(monkeypatch):
    monkeypatch.setattr(
        api_client.requests,
        "get",
        lambda *args, **kwargs: _response(
            200, b"<html>maintenance</html>", content_type="text/html"
        ),
    )

    with pytest.raises(EnergyChartsUnavailableError) as info:
        get_daily_renewable_share("de", 2026)

    message = str(info.value)
    assert "invalid JSON response" in message
    assert "Content-Type: text/html" in message


def test_unexpected_payload_is_reported_as_api_unavailable(monkeypatch):
    monkeypatch.setattr(
        api_client.requests,
        "get",
        lambda *args, **kwargs: _response(200, b'{"unexpected": true}'),
    )

    with pytest.raises(EnergyChartsUnavailableError, match="missing 'days' or 'data'"):
        get_daily_renewable_share("de", 2026)


def test_client_error_is_reported_as_request_error(monkeypatch):
    monkeypatch.setattr(
        api_client.requests,
        "get",
        lambda *args, **kwargs: _response(400, reason="Bad Request"),
    )

    with pytest.raises(EnergyChartsRequestError) as info:
        get_daily_renewable_share("de", 2026)

    assert not isinstance(info.value, EnergyChartsUnavailableError)
    assert "request rejected" in str(info.value)
    assert "HTTP 400 Bad Request" in str(info.value)


def test_power_series_uses_the_shared_outage_detection(monkeypatch):
    def fail(*args, **kwargs):
        raise requests.ConnectionError("network unreachable")

    monkeypatch.setattr(api_client.requests, "get", fail)

    with pytest.raises(EnergyChartsUnavailableError) as info:
        fetch_power_series("de", date(2026, 12, 28), date(2026, 12, 31))

    assert "api.energy-charts.info/public_power" in str(info.value)
    assert "start=2026-12-28" in str(info.value)


def test_power_series_parses_payload(monkeypatch):
    payload = {
        "unix_seconds": [1798329600, 1798333200],
        "production_types": [
            {"name": "Load", "data": [60000, 61000]},
            {"name": "Residual load", "data": [40000, 41000]},
        ],
    }
    monkeypatch.setattr(
        api_client.requests,
        "get",
        lambda *args, **kwargs: _response(200, json.dumps(payload).encode()),
    )

    series = fetch_power_series("de", date(2026, 12, 28), date(2026, 12, 28))

    assert isinstance(series, PowerTimeSeries)
    assert series.load_mw == [60000, 61000]
    assert series.residual_load_mw == [40000, 41000]
    assert len(series.timestamps) == 2


def test_find_missing_days_reports_gaps_at_the_end_and_in_between():
    shares = [
        DailyShare(date(2026, 12, 27), 50.0),
        DailyShare(date(2026, 12, 29), 50.0),
    ]

    assert find_missing_days(shares, date(2026, 12, 27), date(2026, 12, 30)) == [
        date(2026, 12, 28),
        date(2026, 12, 30),
    ]


def test_cli_reports_outage_and_exits_without_writing(monkeypatch, capsys, scratch_dir):
    config = scratch_dir / "config.json"
    config.write_text('{"country": "de", "start": "2026-12-01"}', encoding="utf-8")
    outdir = scratch_dir / "data"

    def fail(*args, **kwargs):
        raise requests.ConnectionError("network unreachable")

    monkeypatch.setattr(api_client.requests, "get", fail)

    with pytest.raises(SystemExit) as info:
        cli.main(
            [
                "--config",
                str(config),
                "--outdir",
                str(outdir),
                "--end",
                "2026-12-31",
            ]
        )

    assert info.value.code == 3
    captured = capsys.readouterr()
    assert "Energy-Charts API is unavailable" in captured.err
    assert "connection failed" in captured.err
    assert "Traceback" not in captured.err + captured.out
    assert not outdir.exists()


def test_empty_api_data_is_an_error_not_a_silent_skip(monkeypatch, scratch_dir):
    monkeypatch.setattr(cli, "get_daily_renewable_share_range", lambda *args: [])

    with pytest.raises(EnergyChartsUnavailableError, match="no renewable-share data"):
        cli._process_year("de", date(2026, 12, 28), date(2026, 12, 31), scratch_dir)


def test_process_year_warns_about_missing_days(monkeypatch, capsys, scratch_dir):
    shares = [
        DailyShare(date(2026, 12, 27), 50.0),
        DailyShare(date(2026, 12, 28), 50.0),
        DailyShare(date(2026, 12, 29), 50.0),
    ]
    monkeypatch.setattr(cli, "get_daily_renewable_share_range", lambda *args: shares)
    monkeypatch.setattr(
        cli,
        "fetch_power_series",
        lambda *args: PowerTimeSeries(timestamps=[], load_mw=[], residual_load_mw=[]),
    )

    cli._process_year("de", date(2026, 12, 27), date(2026, 12, 31), scratch_dir)

    output = capsys.readouterr().out
    assert "WARNING: incomplete renewable-share data" in output
    assert "only 3 of 5 days" in output
    assert "2026-12-30" in output
    assert "2026-12-31" in output
    assert "INCOMPLETE" in output
