"""
Liikeanalyysien PDF-raportit.

Tiedostot tallennetaan ANALYSIS_FILES_PATH-kansioon palvelimen antamalla nimellä.
Käyttäjän antamaa tiedostonimeä käytetään vain näyttämiseen, ei koskaan polkuna.
"""
import logging
import os
import re
import uuid
from pathlib import Path
from typing import BinaryIO, Optional

from sqlalchemy.orm import Session

from app.config import settings
from app.models import MovementAnalysis, utc_now

logger = logging.getLogger(__name__)

PDF_MAGIC = b"%PDF-"
_CHUNK = 1024 * 1024
_STORED_NAME_RE = re.compile(r"^analysis-\d+-[0-9a-f]{12}\.pdf$")


class PdfUploadError(ValueError):
    """Virheellinen lataus. `code` vastaa web-UI:n ilmoitusavainta (ui.FLASH_MESSAGES)."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def max_bytes() -> int:
    return settings.ANALYSIS_PDF_MAX_MB * 1024 * 1024


def base_dir() -> Path:
    return Path(settings.ANALYSIS_FILES_PATH).resolve()


def clean_display_name(filename: Optional[str]) -> str:
    """Näytettävä nimi: ei polkua eikä ohjausmerkkejä, päätteenä .pdf."""
    name = Path((filename or "").replace("\\", "/")).name
    name = "".join(ch for ch in name if ch.isprintable()).strip()[:200]
    if not name:
        name = "liikeanalyysi.pdf"
    if not name.lower().endswith(".pdf"):
        name += ".pdf"
    return name


def read_pdf_upload(stream: BinaryIO, filename: Optional[str]) -> tuple[bytes, str]:
    """Lukee ladatun tiedoston kokorajaan asti ja varmistaa, että se on PDF (sisällön, ei nimen perusteella)."""
    limit = max_bytes()
    chunks, total = [], 0
    while True:
        chunk = stream.read(_CHUNK)
        if not chunk:
            break
        total += len(chunk)
        if total > limit:
            raise PdfUploadError("pdf-liian-suuri", f"PDF on liian suuri (enintään {settings.ANALYSIS_PDF_MAX_MB} Mt).")
        chunks.append(chunk)
    data = b"".join(chunks)
    if not data:
        raise PdfUploadError("pdf-tyhja", "Tiedosto puuttuu tai on tyhjä.")
    if PDF_MAGIC not in data[:1024]:
        raise PdfUploadError("pdf-ei-pdf", "Tiedosto ei ole PDF.")
    return data, clean_display_name(filename)


def _path_for(stored_name: str) -> Path:
    if not _STORED_NAME_RE.match(stored_name):
        raise ValueError("Virheellinen tiedostonimi.")
    path = (base_dir() / stored_name).resolve()
    if path.parent != base_dir():
        raise ValueError("Tiedosto on sallitun kansion ulkopuolella.")
    return path


def store_pdf(db: Session, analysis: MovementAnalysis, data: bytes, display_name: str) -> None:
    """Tallentaa PDF:n analyysille (korvaa mahdollisen aiemman) ja päivittää tietokannan."""
    folder = base_dir()
    folder.mkdir(parents=True, exist_ok=True)
    stored_name = f"analysis-{analysis.id}-{uuid.uuid4().hex[:12]}.pdf"
    target = _path_for(stored_name)
    tmp = target.with_suffix(".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, target)

    previous = analysis.pdf_stored_name
    analysis.pdf_stored_name = stored_name
    analysis.pdf_original_name = display_name
    analysis.pdf_size_bytes = len(data)
    analysis.pdf_uploaded_at = utc_now()
    db.commit()

    if previous and previous != stored_name:
        try:
            _path_for(previous).unlink(missing_ok=True)
        except (OSError, ValueError):
            logger.warning("Vanhaa PDF-tiedostoa %s ei voitu poistaa", previous)
    logger.info("Analyysiin %s liitettiin PDF %s (%d tavua)", analysis.id, stored_name, len(data))


def pdf_path(analysis: MovementAnalysis) -> Optional[Path]:
    """Polku analyysin PDF:ään, tai None jos PDF:ää ei ole tai se puuttuu levyltä."""
    if not analysis.pdf_stored_name:
        return None
    try:
        path = _path_for(analysis.pdf_stored_name)
    except ValueError:
        return None
    return path if path.is_file() else None
