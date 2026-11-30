"""
hummapp.fi:n julkinen tilannekuva NAS-palvelimelta.

Sivusto on GitHub Pagesissa eikä näe Tailscalen takana olevaa NAS:ia, joten NAS vie julkisen
tilannekuvan repoon (`public/public-data.json`) GitHubin rajapinnalla. Pages julkaisee sivun
uudelleen automaattisesti. NAS:iin ei tarvitse avata portteja.

Tilannekuvaan viedään VAIN:
- aktiiviset hevoset: nimi, rotu, syntymävuosi, karsina, kuvaus
- juomahevosen vedenkulutus (vuorokausisummat ja viimeisimmät jaksot)

EI viedä koskaan: videoita, NFC-tapahtumia tai -tunnisteita, muistiinpanoja, videoista tehtyjä
liikeanalyysejä, omistajia eikä käyttäjiä. Talli-ilma on tyhjä, kunnes sensorit ovat käytössä.

Repoon kirjoitetaan vain, kun sisältö on muuttunut (aikaleimaa lukuun ottamatta).
"""
import base64
import datetime
import json
import logging
from typing import Any, Optional

import httpx
from sqlalchemy.orm import Session

from app.config import settings
from app.models import Horse, WaterMeasurement
from app.services.horses import get_drinking_horse
from app.services.system_events import record_system_event
from app.services.water import water_service
from app.timeutils import as_aware_utc, utc_now

logger = logging.getLogger(__name__)

WATER_DAYS = 14
RECENT_WATER_ITEMS = 30
GITHUB_API = "https://api.github.com"
REQUEST_TIMEOUT_SECONDS = 30


class SnapshotPublishError(RuntimeError):
    """Julkaisuvirhe ilman tokenia."""


def _iso(value: Optional[datetime.datetime]) -> Optional[str]:
    if value is None:
        return None
    return as_aware_utc(value).strftime("%Y-%m-%dT%H:%M:%SZ")


def build_public_snapshot(db: Session, now: Optional[datetime.datetime] = None) -> dict[str, Any]:
    horses = db.query(Horse).filter(Horse.active == True).order_by(Horse.name.asc()).all()  # noqa: E712
    drinking_horse = get_drinking_horse(db)
    water_recent = (
        db.query(WaterMeasurement)
        .filter(WaterMeasurement.horse_id == (drinking_horse.id if drinking_horse else -1))
        .order_by(WaterMeasurement.measured_at.desc())
        .limit(RECENT_WATER_ITEMS)
        .all()
    )
    return {
        "read_only": True,
        "generated_at": _iso(now or utc_now()),
        "drinking_horse_name": settings.DRINKING_HORSE_NAME,
        "horses": [
            {
                "id": h.id,
                "name": h.name,
                "breed": h.breed,
                "birth_year": h.birth_year,
                "stall_box": h.stall_box,
                "description": h.description,
                "active": h.active,
                "created_at": _iso(h.created_at),
                "notes": [],
                "analyses": [],
            }
            for h in horses
        ],
        "water_daily": [vars(d) for d in water_service.daily_summary(db, WATER_DAYS)],
        "water_measurements": [
            {"id": w.id, "measured_at": _iso(w.measured_at), "liters": w.liters} for w in water_recent
        ],
        "air_readings": [],
    }


def _comparable(snapshot: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in snapshot.items() if k != "generated_at"}


def serialize(snapshot: dict[str, Any]) -> str:
    return json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n"


class GitHubSnapshotPublisher:
    def __init__(
        self,
        token: Optional[str] = None,
        repo: Optional[str] = None,
        branch: Optional[str] = None,
        path: Optional[str] = None,
        transport: Optional[httpx.AsyncBaseTransport] = None,
    ):
        self.token = token or settings.PUBLIC_SNAPSHOT_GITHUB_TOKEN
        self.repo = repo or settings.PUBLIC_SNAPSHOT_REPO
        self.branch = branch or settings.PUBLIC_SNAPSHOT_BRANCH
        self.path = path or settings.PUBLIC_SNAPSHOT_FILE
        self.transport = transport

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "HummAPP-NAS",
        }

    async def publish(self, snapshot: dict[str, Any]) -> bool:
        """Vie tilannekuvan repoon, jos sisältö muuttui. Palauttaa True, kun uusi versio kirjoitettiin."""
        url = f"{GITHUB_API}/repos/{self.repo}/contents/{self.path}"
        try:
            async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS, transport=self.transport,
                                         headers=self._headers()) as client:
                current = await client.get(url, params={"ref": self.branch})
                sha = None
                if current.status_code == 200:
                    body = current.json()
                    sha = body.get("sha")
                    try:
                        published = json.loads(base64.b64decode(body.get("content", "")).decode("utf-8"))
                    except ValueError:
                        published = None
                    if isinstance(published, dict) and _comparable(published) == _comparable(snapshot):
                        return False
                elif current.status_code != 404:
                    raise SnapshotPublishError(f"GitHub vastasi HTTP {current.status_code} tiedostoa luettaessa.")

                payload = {
                    "message": "Julkinen tilannekuva päivitetty (HummAPP NAS)",
                    "content": base64.b64encode(serialize(snapshot).encode("utf-8")).decode("ascii"),
                    "branch": self.branch,
                }
                if sha:
                    payload["sha"] = sha
                written = await client.put(url, json=payload)
        except httpx.HTTPError as e:
            raise SnapshotPublishError(f"GitHubiin ei saatu yhteyttä ({type(e).__name__}).") from None
        if written.status_code not in (200, 201):
            raise SnapshotPublishError(f"GitHub vastasi HTTP {written.status_code} tiedostoa kirjoitettaessa.")
        return True


class PublicSnapshotService:
    def __init__(self, publisher: Optional[GitHubSnapshotPublisher] = None):
        self.publisher = publisher
        self._failing = False

    async def publish(self, db: Session) -> bool:
        if not settings.PUBLIC_SNAPSHOT_ENABLED or not settings.PUBLIC_SNAPSHOT_GITHUB_TOKEN:
            return False
        publisher = self.publisher or GitHubSnapshotPublisher()
        try:
            changed = await publisher.publish(build_public_snapshot(db))
        except Exception as e:  # viesti ei sisällä tokenia
            logger.error("hummapp.fi-tilannekuvan julkaisu epäonnistui: %s", e)
            if not self._failing:
                record_system_event(db, "ERROR", "PUBLIC", f"hummapp.fi-tilannekuvan julkaisu epäonnistui: {e}", {})
            self._failing = True
            return False
        self._failing = False
        if changed:
            logger.info("hummapp.fi-tilannekuva päivitetty GitHubiin (%s).", settings.PUBLIC_SNAPSHOT_REPO)
        return changed


public_snapshot_service = PublicSnapshotService()
