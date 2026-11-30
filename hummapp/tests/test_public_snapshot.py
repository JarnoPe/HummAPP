"""hummapp.fi-tilannekuva: sisältörajaus ja GitHub-julkaisu vain muuttuneesta sisällöstä."""
import asyncio
import base64
import datetime
import json

import httpx
import pytest

from app.config import settings
from app.models import Horse, HorseNote, MovementAnalysis, NfcEvent, StableAirMeasurement, SystemEvent, WaterMeasurement
from app.services.public_snapshot import (
    GitHubSnapshotPublisher,
    PublicSnapshotService,
    SnapshotPublishError,
    build_public_snapshot,
    serialize,
)

TOKEN = "github_pat_SALAINEN"
NOW = datetime.datetime(2026, 11, 30, 8, 0, tzinfo=datetime.timezone.utc)


def seed(db):
    antero = db.query(Horse).filter_by(name="Antero").one()
    antero.owner_name = "Matti Meikäläinen"
    antero.breed = "Suomenhevonen"
    db.add(Horse(name="Poistunut", active=False))
    db.add(Horse(name="Uusi heppa", breed="Shetlanninponi", stall_box="Karsina 7", active=True))
    db.add(HorseNote(horse_id=antero.id, content="Ontuu vasenta etujalkaa"))
    db.add(MovementAnalysis(horse_id=antero.id, analysis_method="Askellus", summary="Lievä epäpuhtaus"))
    db.add(NfcEvent(horse_id=antero.id, nfc_uid="04A31B92C56F80", phone_timestamp=NOW.replace(tzinfo=None),
                    status="READY"))
    db.add(StableAirMeasurement(sensor_id="MOCK", measured_at=NOW.replace(tzinfo=None), temperature=10.0))
    db.add(WaterMeasurement(horse_id=antero.id, external_measurement_id="HAMK-20261130T0700Z",
                            external_water_id=settings.WATER_EXTERNAL_ID,
                            measured_at=datetime.datetime(2026, 11, 30, 7, 0), liters=0.42))
    db.commit()


def test_snapshot_contains_only_horses_and_water(db_session):
    seed(db_session)
    snap = build_public_snapshot(db_session, NOW)
    text = serialize(snap)

    assert [h["name"] for h in snap["horses"]] == ["Antero", "Uusi heppa"]  # vain aktiiviset
    assert snap["horses"][1]["stall_box"] == "Karsina 7"
    assert snap["water_measurements"] == [{"id": 1, "measured_at": "2026-11-30T07:00:00Z", "liters": 0.42}]
    assert snap["air_readings"] == []
    assert set(snap) == {"read_only", "generated_at", "drinking_horse_name", "horses",
                         "water_daily", "water_measurements", "air_readings"}
    for forbidden in ("Matti", "Ontuu", "Lievä epäpuhtaus", "04A31B92C56F80", "owner", "video", "nfc"):
        assert forbidden not in text, forbidden
    assert all(h["notes"] == [] and h["analyses"] == [] for h in snap["horses"])


class FakeGitHub:
    def __init__(self, published=None, get_status=200, put_status=200):
        self.published = published
        self.get_status = get_status
        self.put_status = put_status
        self.puts = []
        self.auth = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.auth.append(request.headers.get("Authorization"))
        assert request.url.path == "/repos/JarnoPe/HummAPP/contents/public/public-data.json"
        if request.method == "GET":
            assert request.url.params["ref"] == "main"
            if self.published is None:
                return httpx.Response(self.get_status, json={"message": "Not Found"})
            content = base64.b64encode(serialize(self.published).encode()).decode()
            return httpx.Response(self.get_status, json={"sha": "abc123", "content": content})
        self.puts.append(json.loads(request.content))
        return httpx.Response(self.put_status, json={})


def publisher(fake):
    return GitHubSnapshotPublisher(TOKEN, "JarnoPe/HummAPP", "main", "public/public-data.json",
                                   transport=httpx.MockTransport(fake))


def test_unchanged_snapshot_is_not_committed(db_session):
    snap = build_public_snapshot(db_session, NOW)
    older = dict(snap, generated_at="2026-11-29T00:00:00Z")  # vain aikaleima eroaa
    fake = FakeGitHub(published=older)
    assert asyncio.run(publisher(fake).publish(snap)) is False
    assert fake.puts == []
    assert fake.auth[0] == f"Bearer {TOKEN}"


def test_changed_snapshot_is_committed_with_sha(db_session):
    old = build_public_snapshot(db_session, NOW)
    db_session.add(Horse(name="Uusi heppa", active=True))
    db_session.commit()
    fake = FakeGitHub(published=old)
    assert asyncio.run(publisher(fake).publish(build_public_snapshot(db_session, NOW))) is True
    put = fake.puts[0]
    assert put["sha"] == "abc123" and put["branch"] == "main"
    written = json.loads(base64.b64decode(put["content"]))
    assert [h["name"] for h in written["horses"]] == ["Antero", "Uusi heppa"]


def test_missing_file_is_created(db_session):
    fake = FakeGitHub(published=None, get_status=404, put_status=201)
    assert asyncio.run(publisher(fake).publish(build_public_snapshot(db_session, NOW))) is True
    assert "sha" not in fake.puts[0]


@pytest.mark.parametrize("fake", [FakeGitHub(get_status=401), FakeGitHub(published={}, put_status=403)])
def test_errors_never_reveal_token(db_session, fake):
    with pytest.raises(SnapshotPublishError) as exc:
        asyncio.run(publisher(fake).publish(build_public_snapshot(db_session, NOW)))
    assert TOKEN not in str(exc.value)


def test_service_disabled_by_default(db_session):
    fake = FakeGitHub()
    assert asyncio.run(PublicSnapshotService(publisher(fake)).publish(db_session)) is False
    assert fake.auth == []


def test_service_records_one_event_on_repeated_failure(db_session, monkeypatch):
    monkeypatch.setattr(settings, "PUBLIC_SNAPSHOT_ENABLED", True)
    monkeypatch.setattr(settings, "PUBLIC_SNAPSHOT_GITHUB_TOKEN", TOKEN)
    service = PublicSnapshotService(publisher(FakeGitHub(get_status=401)))
    before = db_session.query(SystemEvent).count()
    for _ in range(3):
        assert asyncio.run(service.publish(db_session)) is False
    events = db_session.query(SystemEvent).all()
    assert len(events) == before + 1
    assert TOKEN not in events[-1].message
