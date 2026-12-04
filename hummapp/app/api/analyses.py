from typing import List, Optional

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.auth import (
    create_analysis_pdf_link_token,
    get_current_user,
    get_token_from_request,
    require_role,
    user_from_token,
    verify_analysis_pdf_link_token,
)
from app.config import settings
from app.constants import EDITOR_ROLES
from app.database import get_db
from app.models import Horse, MovementAnalysis, User, VideoClip
from app.schemas import AnalysisPdfLinkResponse, MovementAnalysisCreate, MovementAnalysisResponse
from app.services import analysis_files

router = APIRouter(tags=["Liikeanalyysi"])


@router.get("/api/horses/{horse_id}/analyses", response_model=List[MovementAnalysisResponse])
def get_horse_analyses(
    horse_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Hakee hevosen liikeanalyysitulokset."""
    if not db.get(Horse, horse_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Hevosta ei löydy.")
    return (
        db.query(MovementAnalysis)
        .filter(MovementAnalysis.horse_id == horse_id)
        .order_by(MovementAnalysis.analysis_timestamp.desc())
        .all()
    )


@router.post("/api/analyses", response_model=MovementAnalysisResponse, status_code=status.HTTP_201_CREATED)
def create_movement_analysis(
    analysis_in: MovementAnalysisCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(EDITOR_ROLES)),
):
    """
    Lisää manuaalisesti tai ulkoisesta palvelusta saadun liikeanalyysin tuloksen.
    Joustava JSON-rakenne tulevia automaattisia API-integraatioita varten.
    """
    if not db.get(Horse, analysis_in.horse_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Hevosta ei löydy.")
    if analysis_in.video_clip_id and not db.get(VideoClip, analysis_in.video_clip_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Viitattua videoleikettä ei löydy.")

    analysis = MovementAnalysis(**analysis_in.model_dump(), created_by=current_user.id)
    db.add(analysis)
    db.commit()
    db.refresh(analysis)
    return analysis


# --- PDF-raportit ---
def _analysis_or_404(db: Session, analysis_id: int) -> MovementAnalysis:
    analysis = db.get(MovementAnalysis, analysis_id)
    if not analysis:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Liikeanalyysiä ei löydy.")
    return analysis


@router.post("/api/analyses/{analysis_id}/pdf", response_model=MovementAnalysisResponse)
def upload_analysis_pdf(
    analysis_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(EDITOR_ROLES)),
):
    """Liittää analyysiin PDF-raportin (korvaa aiemman). Kokoraja: ANALYSIS_PDF_MAX_MB."""
    analysis = _analysis_or_404(db, analysis_id)
    try:
        data, name = analysis_files.read_pdf_upload(file.file, file.filename)
    except analysis_files.PdfUploadError as e:
        code = 413 if e.code == "pdf-liian-suuri" else status.HTTP_400_BAD_REQUEST
        raise HTTPException(status_code=code, detail=str(e))
    analysis_files.store_pdf(db, analysis, data, name)
    db.refresh(analysis)
    return analysis


@router.get("/api/analyses/{analysis_id}/pdf")
def download_analysis_pdf(
    analysis_id: int,
    sig: Optional[str] = None,
    token: Optional[str] = Depends(get_token_from_request),
    db: Session = Depends(get_db),
):
    """
    Avaa analyysin PDF-raportin selaimessa.
    Tunnistautuminen: Bearer-token, web-UI:n eväste tai /pdf-link -allekirjoitus.
    """
    if not (user_from_token(token, db) or (sig and verify_analysis_pdf_link_token(sig, analysis_id))):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Kirjautumistieto puuttuu tai se on vanhentunut")
    analysis = _analysis_or_404(db, analysis_id)
    path = analysis_files.pdf_path(analysis)
    if path is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Analyysillä ei ole PDF-raporttia.")
    return FileResponse(
        path=str(path),
        media_type="application/pdf",
        filename=analysis.pdf_original_name or path.name,
        content_disposition_type="inline",
        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"},
    )


@router.post("/api/analyses/{analysis_id}/pdf-link", response_model=AnalysisPdfLinkResponse)
def create_analysis_pdf_link(
    analysis_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Lyhytikäinen linkki, jolla Android-sovellus avaa PDF:n selaimessa paljastamatta istuntotokenia."""
    analysis = _analysis_or_404(db, analysis_id)
    if analysis_files.pdf_path(analysis) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Analyysillä ei ole PDF-raporttia.")
    token = create_analysis_pdf_link_token(analysis_id)
    return AnalysisPdfLinkResponse(
        url=f"/api/analyses/{analysis_id}/pdf?sig={token}",
        expires_in_seconds=settings.VIDEO_LINK_EXPIRE_MINUTES * 60,
    )
