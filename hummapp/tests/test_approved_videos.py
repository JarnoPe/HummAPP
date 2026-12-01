"""Hyväksytyt videot: API-lista ja web-välilehti."""
import datetime

import pytest

from app.constants import ClipStatus
from app.models import Horse, NfcEvent, VideoClip


def make_clip(db, horse, status, minutes, location="kuvausalue-1", deleted=False):
    ev = NfcEvent(horse_id=horse.id if horse else None, nfc_uid="04A31B92C56F80",
                  phone_timestamp=datetime.datetime(2026, 12, 1, 8, 0) + datetime.timedelta(minutes=minutes),
                  location=location, status=status)
    db.add(ev)
    db.flush()
    clip = VideoClip(nfc_event_id=ev.id, relative_file_path=f"clips/{ev.id}.mp4", status=status,
                     approved_at=datetime.datetime(2026, 12, 1, 9, 0) if status == ClipStatus.APPROVED.value else None,
                     deleted_at=datetime.datetime(2026, 12, 1, 10, 0) if deleted else None)
    db.add(clip)
    db.commit()
    return clip


def seed(db):
    antero = db.query(Horse).filter_by(name="Antero").one()
    sorppa = Horse(name="Sorppa", active=True)
    db.add(sorppa)
    db.commit()
    a1 = make_clip(db, antero, ClipStatus.APPROVED.value, 1)
    s1 = make_clip(db, sorppa, ClipStatus.APPROVED.value, 5, location="maneesi")
    make_clip(db, antero, ClipStatus.READY.value, 10)       # odottaa tarkastusta
    make_clip(db, antero, ClipStatus.REJECTED.value, 11)    # hylätty
    make_clip(db, antero, ClipStatus.APPROVED.value, 12, deleted=True)
    return antero, sorppa, a1, s1


def test_api_lists_only_approved_newest_first(client, auth_headers, db_session):
    antero, sorppa, a1, s1 = seed(db_session)
    body = client.get("/api/video-clips", headers=auth_headers).json()
    assert [c["id"] for c in body] == [s1.id, a1.id]
    assert body[0]["horse_name"] == "Sorppa" and body[0]["location"] == "maneesi"
    assert body[0]["recorded_at"].startswith("2026-12-01T08:05")

    only_antero = client.get(f"/api/video-clips?horse_id={antero.id}", headers=auth_headers).json()
    assert [c["id"] for c in only_antero] == [a1.id]


def test_api_requires_login(client):
    assert client.get("/api/video-clips").status_code == 401


def test_single_clip_route_still_works(client, auth_headers, db_session):
    _, _, a1, _ = seed(db_session)
    assert client.get(f"/api/video-clips/{a1.id}", headers=auth_headers).json()["status"] == "APPROVED"


@pytest.fixture
def web(client, admin_token):
    client.cookies.set("access_token", f"Bearer {admin_token}")
    return client


def test_web_videos_tab_lists_and_filters(web, db_session):
    antero, sorppa, a1, s1 = seed(db_session)
    client = web
    page = client.get("/web/videos").text
    assert "Hyväksytyt videot" in page
    assert f"/api/video-clips/{a1.id}/download" in page and f"/api/video-clips/{s1.id}/download" in page
    assert 'href="/web/videos" aria-current="page"' in page
    assert "Leimaukset" in page

    filtered = client.get(f"/web/videos?hevonen={sorppa.id}").text
    assert f"/api/video-clips/{s1.id}/download" in filtered
    assert f"/api/video-clips/{a1.id}/download" not in filtered
    assert "Hevonen: Sorppa" in filtered

    searched = client.get("/web/videos?haku=manee").text
    assert f"/api/video-clips/{s1.id}/download" in searched
    assert f"/api/video-clips/{a1.id}/download" not in searched


def test_web_videos_empty_states(web, db_session):
    client = web
    assert "Hyväksyttyjä videoita ei vielä ole" in client.get("/web/videos").text
    seed(db_session)
    assert "Hakuehdoilla ei löytynyt videoita" in client.get("/web/videos?haku=eiloydy").text


def test_web_videos_pagination(web, db_session):
    antero = db_session.query(Horse).filter_by(name="Antero").one()
    for i in range(14):
        make_clip(db_session, antero, ClipStatus.APPROVED.value, i)
    client = web
    first = client.get("/web/videos").text
    assert "sivu 1/2" in first and 'href="/web/videos?sivu=2"' in first
    second = client.get("/web/videos?sivu=2").text
    assert second.count('class="videocard"') == 2
    assert 'aria-disabled="true">Seuraava' in second
