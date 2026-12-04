"""Liikeanalyysin PDF-raportti: lataus, avaus ja tarkistukset (API ja web-UI)."""
import pytest

from app.auth import create_user_token
from app.config import settings
from app.models import MovementAnalysis, User
from app.services import analysis_files

PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"


@pytest.fixture
def analysis(db_session):
    a = MovementAnalysis(horse_id=1, analysis_method="Posemetric", summary="Ravi, 2 sykliä/jalka")
    db_session.add(a)
    db_session.commit()
    return a


@pytest.fixture
def viewer_headers(db_session):
    viewer = User(username="katsoja", password_hash="x", role="viewer", active=True)
    db_session.add(viewer)
    db_session.commit()
    return {"Authorization": f"Bearer {create_user_token(viewer)}"}


def upload(client, analysis_id, headers, data=PDF, name="Ami - liikeanalyysi 1.pdf"):
    return client.post(f"/api/analyses/{analysis_id}/pdf", files={"file": (name, data, "application/pdf")}, headers=headers)


def test_upload_and_open_pdf(client, auth_headers, analysis):
    r = upload(client, analysis.id, auth_headers)
    assert r.status_code == 200
    body = r.json()
    assert body["has_pdf"] is True
    assert body["pdf_original_name"] == "Ami - liikeanalyysi 1.pdf"
    assert body["pdf_size_bytes"] == len(PDF)

    listed = client.get("/api/horses/1/analyses", headers=auth_headers).json()
    assert listed[0]["has_pdf"] is True

    pdf = client.get(f"/api/analyses/{analysis.id}/pdf", headers=auth_headers)
    assert pdf.status_code == 200
    assert pdf.content == PDF
    assert pdf.headers["content-type"] == "application/pdf"
    assert pdf.headers["content-disposition"].startswith("inline")


def test_new_upload_replaces_old_file(client, auth_headers, analysis, db_session):
    upload(client, analysis.id, auth_headers)
    db_session.refresh(analysis)
    first = analysis_files.pdf_path(analysis)
    upload(client, analysis.id, auth_headers, data=PDF + b"% toinen\n", name="uusi.pdf")
    db_session.refresh(analysis)
    assert not first.exists()
    assert analysis.pdf_original_name == "uusi.pdf"
    assert analysis_files.pdf_path(analysis).read_bytes().endswith(b"% toinen\n")


def test_rejects_file_that_is_not_pdf(client, auth_headers, analysis):
    r = upload(client, analysis.id, auth_headers, data=b"<html>ei pdf</html>", name="raportti.pdf")
    assert r.status_code == 400


def test_rejects_too_large_pdf(client, auth_headers, analysis):
    big = PDF + b"0" * (settings.ANALYSIS_PDF_MAX_MB * 1024 * 1024)
    assert upload(client, analysis.id, auth_headers, data=big).status_code == 413


def test_filename_is_never_used_as_path(client, auth_headers, analysis, db_session):
    upload(client, analysis.id, auth_headers, name="../../etc/passwd")
    db_session.refresh(analysis)
    assert analysis.pdf_original_name == "passwd.pdf"
    assert analysis_files.pdf_path(analysis).parent == analysis_files.base_dir()


def test_viewer_can_open_but_not_upload(client, auth_headers, viewer_headers, analysis):
    assert upload(client, analysis.id, viewer_headers).status_code == 403
    upload(client, analysis.id, auth_headers)
    assert client.get(f"/api/analyses/{analysis.id}/pdf", headers=viewer_headers).status_code == 200


def test_pdf_requires_login(client, auth_headers, analysis):
    upload(client, analysis.id, auth_headers)
    assert client.get(f"/api/analyses/{analysis.id}/pdf").status_code == 401


def test_signed_link_opens_only_that_pdf(client, auth_headers, analysis, db_session):
    other = MovementAnalysis(horse_id=1, analysis_method="Toinen", summary="x")
    db_session.add(other)
    db_session.commit()
    upload(client, analysis.id, auth_headers)
    upload(client, other.id, auth_headers)

    link = client.post(f"/api/analyses/{analysis.id}/pdf-link", headers=auth_headers).json()
    assert client.get(link["url"]).status_code == 200
    sig = link["url"].split("sig=")[1]
    assert client.get(f"/api/analyses/{other.id}/pdf?sig={sig}").status_code == 401
    # Linkkitoken ei kelpaa kirjautumiseen
    assert client.get("/api/horses", headers={"Authorization": f"Bearer {sig}"}).status_code == 401


def test_pdf_link_without_pdf_is_404(client, auth_headers, analysis):
    assert client.post(f"/api/analyses/{analysis.id}/pdf-link", headers=auth_headers).status_code == 404


# --- Web-UI ---
@pytest.fixture
def web(client, admin_token):
    client.cookies.set("access_token", f"Bearer {admin_token}")
    return client


def test_web_form_saves_analysis_with_pdf(web, db_session):
    r = web.post("/web/horses/1/analyses", data={"analysis_method": "Posemetric", "summary": "Ravi"},
                 files={"pdf": ("Ami.pdf", PDF, "application/pdf")}, follow_redirects=False)
    assert r.status_code == 302 and "analyysi-pdf-tallennettu" in r.headers["location"]
    a = db_session.query(MovementAnalysis).one()
    assert a.has_pdf
    page = web.get("/web/horses/1").text
    assert f'href="/api/analyses/{a.id}/pdf"' in page
    assert "Avaa PDF-raportti" in page and "Ami.pdf" in page
    # Eväste riittää PDF:n avaamiseen selaimessa
    assert web.get(f"/api/analyses/{a.id}/pdf").content == PDF


def test_web_form_without_pdf_still_works(web, db_session):
    r = web.post("/web/horses/1/analyses", data={"analysis_method": "Visuaalinen", "summary": "Puhdas ravi"},
                 files={"pdf": ("", b"", "application/octet-stream")}, follow_redirects=False)
    assert "ilmoitus=analyysi-tallennettu" in r.headers["location"]
    assert not db_session.query(MovementAnalysis).one().has_pdf


def test_web_form_rejects_non_pdf_without_saving(web, db_session):
    r = web.post("/web/horses/1/analyses", data={"analysis_method": "X", "summary": "Y"},
                 files={"pdf": ("kuva.pdf", b"\x89PNG....", "application/pdf")}, follow_redirects=False)
    assert "ilmoitus=pdf-ei-pdf" in r.headers["location"]
    assert db_session.query(MovementAnalysis).count() == 0
    assert "Tiedosto ei ole PDF" in web.get(r.headers["location"]).text


def test_web_attach_pdf_to_existing_analysis(web, analysis, db_session):
    page = web.get("/web/horses/1").text
    assert "Liitä PDF-raportti" in page
    r = web.post(f"/web/analyses/{analysis.id}/pdf", files={"pdf": ("raportti.pdf", PDF, "application/pdf")},
                 follow_redirects=False)
    assert "ilmoitus=pdf-tallennettu" in r.headers["location"]
    db_session.refresh(analysis)
    assert analysis.has_pdf
    assert "Vaihda PDF-raportti" in web.get("/web/horses/1").text


def test_redirect_keeps_anchor_after_notice():
    from app.web.routes import redirect
    assert redirect("/web/horses/1#analyysit", "pdf-tallennettu").headers["location"] == \
        "/web/horses/1?ilmoitus=pdf-tallennettu#analyysit"
