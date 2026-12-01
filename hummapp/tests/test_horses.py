def test_list_horses(client, auth_headers):
    """Testaa hevosten hakeminen."""
    response = client.get("/api/horses", headers=auth_headers)
    assert response.status_code == 200
    data = response.json()
    assert len(data) >= 1
    assert any(h["name"] == "Antero" for h in data)


def test_create_horse(client, auth_headers):
    """Testaa uuden hevosen luominen."""
    response = client.post("/api/horses", json={"name": "Valo"}, headers=auth_headers)
    assert response.status_code == 201
    assert response.json()["name"] == "Valo"

    # Yritetään luoda sama nimi uudelleen -> virhe
    dup_resp = client.post("/api/horses", json={"name": "Valo"}, headers=auth_headers)
    assert dup_resp.status_code == 400


def test_assign_nfc_tag(client, auth_headers):
    """Testaa NFC-tagin yhdistäminen hevoseen."""
    # Haetaan Antero
    horses_resp = client.get("/api/horses", headers=auth_headers)
    antero_id = [h["id"] for h in horses_resp.json() if h["name"] == "Antero"][0]

    # Yhdistetään uusi tagi Anteroon (pienillä kirjaimilla ja välilyönneillä)
    tag_resp = client.post(
        f"/api/horses/{antero_id}/nfc-tag",
        json={"nfc_uid": "04 b1 22 aa bb cc dd"},
        headers=auth_headers,
    )
    assert tag_resp.status_code == 201
    data = tag_resp.json()
    assert data["nfc_uid"] == "04B122AABBCCDD"  # Normalisoitu heksamuotoon
    assert data["horse_id"] == antero_id


def test_horse_list_and_detail_include_active_nfc_tags(client, auth_headers, db_session):
    """Android-sovellus näyttää tagit hevosvastauksen nfc_tags-kentästä: myös toisen käyttäjän liittämät."""
    from app.models import NfcTag

    antero_id = client.post("/api/horses", json={"name": "Sorppa"}, headers=auth_headers).json()["id"]
    assert client.post(f"/api/horses/{antero_id}/nfc-tag", json={"nfc_uid": "04:A3:1B:92"},
                       headers=auth_headers).status_code == 201
    # Vanha, käytöstä poistettu tagi ei saa näkyä
    db_session.add(NfcTag(horse_id=antero_id, nfc_uid="0499AA", active=False))
    db_session.commit()

    listed = next(h for h in client.get("/api/horses", headers=auth_headers).json() if h["id"] == antero_id)
    detail = client.get(f"/api/horses/{antero_id}", headers=auth_headers).json()
    for horse in (listed, detail):
        assert [t["nfc_uid"] for t in horse["nfc_tags"]] == ["04A31B92"]
        assert horse["nfc_tags"][0]["active"] is True


def test_new_horse_has_empty_tag_list(client, auth_headers):
    resp = client.post("/api/horses", json={"name": "Tagiton"}, headers=auth_headers)
    assert resp.status_code == 201
    assert resp.json()["nfc_tags"] == []
