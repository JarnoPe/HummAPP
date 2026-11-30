"""HAMKin water-15min-rajapinta: jäsennys, kesken oleva jakso, nollat, korjaukset ja avaimen suojaus."""
import asyncio
import datetime
import json

import httpx
import pytest

from app.config import settings
from app.models import SystemEvent, WaterMeasurement
from app.providers.water_hamk import HamkWaterProvider, WaterApiError
from app.services.water import WaterService

API_URL = "https://example.invalid/api/water-15min"
API_KEY = "SALAINEN-AVAIN"
# 30.11.2026 klo 09:32 Suomen aikaa
NOW = datetime.datetime(2026, 11, 30, 7, 32, tzinfo=datetime.timezone.utc)


def records():
    return [
        {"time": "2026-11-30T09:00:00+02:00", "estimated_water_consumption_l": 0.42},
        {"time": "2026-11-30T09:15:00+02:00", "estimated_water_consumption_l": 0},
        {"time": "2026-11-30T08:45:00+02:00", "estimated_water_consumption_l": 1.25},
        {"time": "2026-11-30T09:30:00+02:00", "estimated_water_consumption_l": 0.1},  # kesken
        {"time": "rikki", "estimated_water_consumption_l": 3},
    ]


def provider(handler, sync_days=2):
    return HamkWaterProvider(API_URL, API_KEY, settings.WATER_EXTERNAL_ID, sync_days,
                             transport=httpx.MockTransport(handler))


def test_request_uses_local_dates_and_key():
    seen = {}

    def handler(request):
        seen.update(request.url.params)
        return httpx.Response(200, json=[])

    asyncio.run(provider(handler).fetch_recent_measurements(now=NOW))
    assert seen == {"code": API_KEY, "start": "2026-11-29", "end": "2026-12-01"}


def test_parses_completed_non_zero_intervals():
    dtos = asyncio.run(provider(lambda r: httpx.Response(200, json=records())).fetch_recent_measurements(now=NOW))
    assert [(d.external_measurement_id, d.liters) for d in dtos] == [
        ("HAMK-20261130T0700Z", 0.42),
        ("HAMK-20261130T0645Z", 1.25),
    ]
    assert dtos[0].measured_at == datetime.datetime(2026, 11, 30, 7, 0, tzinfo=datetime.timezone.utc)
    assert json.loads(dtos[0].raw_data_json)["estimated_water_consumption_l"] == 0.42


@pytest.mark.parametrize("response", [
    httpx.Response(401, text="Unauthorized"),
    httpx.Response(200, text="<html>"),
    httpx.Response(200, json={"error": "x"}),
])
def test_errors_never_reveal_key(response):
    with pytest.raises(WaterApiError) as exc:
        asyncio.run(provider(lambda r: response).fetch_recent_measurements(now=NOW))
    assert API_KEY not in str(exc.value)
    assert "example.invalid" not in str(exc.value)


def test_connection_error_never_reveals_key():
    def handler(request):
        raise httpx.ConnectError(f"failed {request.url}")

    with pytest.raises(WaterApiError) as exc:
        asyncio.run(provider(handler).fetch_recent_measurements(now=NOW))
    assert API_KEY not in str(exc.value)


class FixedProvider(HamkWaterProvider):
    def __init__(self, data):
        super().__init__(API_URL, API_KEY, settings.WATER_EXTERNAL_ID, 2)
        self.data = data

    async def fetch_recent_measurements(self, since=None, now=None):
        return self.parse_records(self.data, NOW)


def test_sync_stores_once_and_updates_corrected_value(db_session):
    service = WaterService(FixedProvider(records()))
    assert asyncio.run(service.sync_measurements(db_session)) == 2
    assert asyncio.run(service.sync_measurements(db_session)) == 0  # ei kaksoiskappaleita
    assert db_session.query(WaterMeasurement).filter(
        WaterMeasurement.external_measurement_id.like("HAMK-%")).count() == 2

    corrected = records()
    corrected[0]["estimated_water_consumption_l"] = 0.5
    asyncio.run(WaterService(FixedProvider(corrected)).sync_measurements(db_session))
    row = db_session.query(WaterMeasurement).filter_by(external_measurement_id="HAMK-20261130T0700Z").one()
    assert row.liters == 0.5
    assert row.horse_id is not None


def test_failed_sync_logs_one_system_event(db_session):
    class Failing(HamkWaterProvider):
        async def fetch_recent_measurements(self, since=None, now=None):
            raise WaterApiError("HAMK-rajapinta vastasi HTTP 401.")

    service = WaterService(Failing(API_URL, API_KEY))
    before = db_session.query(SystemEvent).count()
    for _ in range(3):
        assert asyncio.run(service.sync_measurements(db_session)) == 0
    assert db_session.query(SystemEvent).count() == before + 1


def test_provider_selection(monkeypatch):
    from app.providers.water_mock import MockWaterProvider
    from app.services import water as water_module

    monkeypatch.setattr(settings, "WATER_USE_MOCK", True)
    assert isinstance(water_module.build_water_provider(), MockWaterProvider)
    monkeypatch.setattr(settings, "WATER_USE_MOCK", False)
    monkeypatch.setattr(settings, "WATER_API_URL", API_URL)
    monkeypatch.setattr(settings, "WATER_API_KEY", API_KEY)
    assert isinstance(water_module.build_water_provider(), HamkWaterProvider)
    monkeypatch.setattr(settings, "WATER_API_KEY", "")
    assert water_module.build_water_provider() is None
