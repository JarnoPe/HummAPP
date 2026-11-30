"""
HAMKin juoma-automaattirajapinta (Azure Function `water-15min`).

Rajapinta palauttaa 15 minuutin jaksoittain arvioidun vedenkulutuksen:

    GET <WATER_API_URL>?code=<WATER_API_KEY>&start=YYYY-MM-DD&end=YYYY-MM-DD
    -> [{"time": "2026-11-29T00:15:00+02:00", "estimated_water_consumption_l": 0.42}, ...]

- `time` on jakson alku paikallisaikana UTC-poikkeamalla, `end`-päivä ei sisälly väliin.
- Haetaan aina WATER_SYNC_DAYS viimeistä vuorokautta. Jo tallennetut jaksot tunnistetaan
  aikaleimasta, joten sama jakso ei tallennu kahdesti; jos HAMK korjaa jakson lukemaa
  myöhemmin, tallennettu arvo päivitetään.
- Kesken oleva jakso ohitetaan, ettei sen osittainen lukema jää talteen.
- Nollajaksoja ei tallenneta (mittauksia = jaksot, joilla vettä kului).

Avain kulkee kyselyparametrina, joten osoitetta ei koskaan kirjata lokiin eikä virheviesteihin.
"""
import datetime
import json
import logging
from typing import List, Optional

import httpx

from app.config import settings
from app.providers.water_base import AbstractWaterProvider, WaterMeasurementDTO
from app.timeutils import LOCAL_TZ, utc_now

logger = logging.getLogger(__name__)

INTERVAL = datetime.timedelta(minutes=15)
REQUEST_TIMEOUT_SECONDS = 30
ID_PREFIX = "HAMK-"


class WaterApiError(RuntimeError):
    """Rajapintavirhe ilman osoitetta ja avainta."""


class HamkWaterProvider(AbstractWaterProvider):
    def __init__(
        self,
        api_url: Optional[str] = None,
        api_key: Optional[str] = None,
        external_water_id: Optional[str] = None,
        sync_days: Optional[int] = None,
        transport: Optional[httpx.AsyncBaseTransport] = None,
    ):
        self.api_url = api_url or settings.WATER_API_URL
        self.api_key = api_key or settings.WATER_API_KEY
        self.external_water_id = external_water_id or settings.WATER_EXTERNAL_ID
        self.sync_days = sync_days or settings.WATER_SYNC_DAYS
        self.transport = transport

    async def fetch_recent_measurements(
        self, since: Optional[datetime.datetime] = None, now: Optional[datetime.datetime] = None
    ) -> List[WaterMeasurementDTO]:
        now = now or utc_now()
        today = now.astimezone(LOCAL_TZ).date()
        start = today - datetime.timedelta(days=self.sync_days - 1)
        end = today + datetime.timedelta(days=1)
        records = await self._get(start, end)
        return self.parse_records(records, now)

    async def _get(self, start: datetime.date, end: datetime.date) -> list:
        params = {"code": self.api_key, "start": start.isoformat(), "end": end.isoformat()}
        try:
            async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS, transport=self.transport) as client:
                response = await client.get(self.api_url, params=params)
        except httpx.HTTPError as e:
            raise WaterApiError(f"HAMK-rajapintaan ei saatu yhteyttä ({type(e).__name__}).") from None
        if response.status_code != 200:
            raise WaterApiError(f"HAMK-rajapinta vastasi HTTP {response.status_code}.")
        try:
            data = response.json()
        except ValueError:
            raise WaterApiError("HAMK-rajapinnan vastaus ei ole JSONia.") from None
        if not isinstance(data, list):
            raise WaterApiError("HAMK-rajapinnan vastaus ei ole lista.")
        logger.info("HAMK-rajapinta: %s jaksoa ajalta %s – %s", len(data), start, end)
        return data

    def parse_records(self, records: list, now: datetime.datetime) -> List[WaterMeasurementDTO]:
        result: List[WaterMeasurementDTO] = []
        for record in records:
            try:
                start = datetime.datetime.fromisoformat(record["time"])
                liters = float(record["estimated_water_consumption_l"])
            except (KeyError, TypeError, ValueError):
                logger.warning("Ohitetaan virheellinen HAMK-rivi: %r", record)
                continue
            if start.tzinfo is None:
                start = start.replace(tzinfo=LOCAL_TZ)
            if start + INTERVAL > now:
                continue  # jakso on vielä kesken
            if liters <= 0:
                continue
            start_utc = start.astimezone(datetime.timezone.utc)
            result.append(
                WaterMeasurementDTO(
                    external_measurement_id=f"{ID_PREFIX}{start_utc:%Y%m%dT%H%MZ}",
                    external_water_id=self.external_water_id,
                    measured_at=start_utc,
                    liters=round(liters, 3),
                    raw_data_json=json.dumps(record, ensure_ascii=False),
                )
            )
        return result
