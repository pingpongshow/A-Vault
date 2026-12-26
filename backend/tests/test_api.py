import io
import sqlite3
import time
import zipfile

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader

from conftest import PASSWORD, X, add_pdf, drain, make_zim, text_pdf
from avault import api, auth, config, content, db, library, zims


def test_setup_happens_once(admin):
    assert TestClient(api.app, headers=X).post("/api/setup", json={"name": "Eve", "password": PASSWORD}).status_code == 409


def test_every_api_path_needs_sign_in(admin):
    """Walks the real route table, so a new route without a guard fails here."""
    open_paths = {"/api/me", "/api/setup", "/api/login", "/api/logout", "/api/ping", "/api/{rest:path}"}
    stranger, checked = TestClient(api.app, headers=X), 0
    for route in api.app.routes:
        if not route.path.startswith("/api") or route.path in open_paths:
            continue
        for method in route.methods - {"HEAD"}:
            path = route.path.replace("{action}", "pause").replace("{task}", "scrub").replace("{name}", "x")
            for name in ("item_id", "user_id", "job_id", "note_id", "card_id", "mark_id", "pin_id", "supply_id", "frequency_id"):
                path = path.replace("{%s}" % name, "1")
            assert stranger.request(method, path).status_code == 401, (method, path)
            checked += 1
    assert checked > 45


def test_readers_cannot_administer(reader):
    for method, path in (("GET", "/api/users"), ("GET", "/api/jobs"), ("GET", "/api/settings"), ("DELETE", "/api/items/1"),
                         ("PUT", "/api/uploads?name=a.pdf"), ("GET", "/api/catalog"), ("POST", "/api/health/scrub"), ("GET", "/api/exports")):
        assert reader.request(method, path).status_code == 403, path
    assert reader.put("/api/users/1/password", json={"password": "another password"}).status_code == 403


def test_forged_requests_are_refused(admin):
    del admin.headers["X-AVault"]
    assert admin.post("/api/logout").status_code == 403


def test_login_limits(admin):
    c = TestClient(api.app, headers=X)
    for _ in range(10):
        assert c.post("/api/login", json={"name": "Ada", "password": "wrong"}).status_code == 401
    assert c.post("/api/login", json={"name": "Ada", "password": PASSWORD}).status_code == 429


def test_guest_sees_library_but_nothing_private(admin):
    add_pdf(admin, "g.pdf", text_pdf("candle making"))
    note = admin.post("/api/notes", json={"title": "Secret candle", "body": "candle cache"}).json()["id"]
    guest = TestClient(api.app, headers=X)
    assert guest.get("/api/items").status_code == 401
    db.set_setting("guest_access", True)
    assert len(guest.get("/api/items").json()) == 1
    assert [h["kind"] for h in guest.get("/api/search?q=candle").json()["results"]] == ["pdf"]
    assert guest.get("/api/search?q=candle&kind=note").json()["results"] == []
    assert guest.get(f"/api/items/{note}").status_code == 404
    for path in ("/api/notes", "/api/pins", "/api/supplies", "/api/bookmarks"):
        assert guest.get(path).status_code == 401
    assert guest.post("/api/binder", json={"title": "x", "parts": [{"item_id": note}]}).status_code == 400


def test_notes_belong_to_their_author(admin, reader):
    mine = admin.post("/api/notes", json={"title": "Admin note", "body": "b"}).json()["id"]
    theirs = reader.post("/api/notes", json={"title": "Reader note", "body": "b"}).json()["id"]
    assert reader.put(f"/api/notes/{mine}", json={"title": "x"}).status_code == 403
    assert reader.delete(f"/api/notes/{mine}").status_code == 403
    assert reader.delete(f"/api/notes/{theirs}").status_code == 200


def test_content_address_needs_a_ticket(admin, tmp_path, monkeypatch):
    item, _ = library.ingest(make_zim(tmp_path / "a.zim", [("p/a b?.html", "A", "<p>x</p>")], True, "t"), "a.zim")
    c = TestClient(content.app, follow_redirects=False)
    book = zims.book(db.item(item)["filename"])
    assert c.get(f"/content/{book}/").status_code == 403
    link = admin.get(f"/api/items/{item}/open", params={"path": "p/a b?.html"}).json()["path"]
    r = c.get(link)
    assert r.status_code == 303 and r.headers["location"] == f"/content/{book}/p/a%20b%3F.html"
    assert auth.COOKIE not in r.headers["set-cookie"] and "HttpOnly" in r.headers["set-cookie"]
    good = auth.sign("ticket", 60)
    for bad in ("https://evil.example/", "//evil.example", "/content//evil", "/content/\\evil"):
        assert c.get("/_open", params={"t": good, "next": bad}).status_code == 400
    assert c.get("/_open", params={"t": auth.sign("content", 60), "next": f"/content/{book}/"}).status_code == 403
    assert c.get("/_open", params={"t": auth.sign("ticket", -1), "next": f"/content/{book}/"}).status_code == 403


def test_static_files_stay_inside(admin):
    config.STATIC.mkdir(exist_ok=True)
    (config.STATIC / "index.html").write_text("app")
    assert admin.get("/library").text == "app"
    for path in ("/..%2f..%2fetc%2fpasswd", "/%2e%2e/db/avault.db", "/..%2fdb%2favault.db"):
        assert admin.get(path).text in ("app", '{"detail":"Not found."}')


def test_bad_crawl_addresses(admin):
    for url in ("ftp://a.com", "file:///etc/passwd", "javascript:alert(1)", "https://user:pw@a.com/", "nonsense"):
        assert admin.post("/api/crawls", json={"url": url}).status_code == 400


def test_cards_need_a_source(admin):
    library.seed_cards(); library.seed_cards()
    cards = admin.get("/api/cards").json()
    assert len(cards) == 10 and all(c["source"] and c["source_url"] for c in cards if c["meta"]["steps"])
    empty = next(c for c in cards if not c["meta"]["steps"])
    assert empty["title"] == "Severe bleeding"
    assert admin.post("/api/cards", json={"title": "x", "steps": ["do this"]}).status_code == 400
    assert admin.put(f"/api/cards/{empty['id']}", json={"title": empty["title"], "steps": ["press"], "source": "Manual, p. 4"}).status_code == 200
    assert admin.get("/api/search?q=rolling boil").json()["results"][0]["kind"] == "card"


def test_binder_copies_exact_pages(admin):
    add_pdf(admin, "b.pdf", text_pdf("page one", "page two", "page three"))
    pdf = db.row("SELECT id FROM items WHERE kind='pdf'")["id"]
    note = admin.post("/api/notes", json={"title": "Ünïcode note", "body": "line <b>one</b>\nline two"}).json()["id"]
    r = admin.post("/api/binder", json={"title": "Kit", "parts": [{"item_id": pdf, "page": 2, "to": 99}, {"item_id": note}]})
    pages = [p.extract_text() for p in PdfReader(io.BytesIO(r.content)).pages]
    assert len(pages) == 4 and "page two" in pages[1] and "page three" in pages[2] and "<b>one</b>" in pages[3]


def test_usb_copy(admin):
    add_pdf(admin, "u.pdf", text_pdf("snare </script><script>alert(1)</script> wire"))
    pdf = db.row("SELECT id FROM items WHERE kind='pdf'")["id"]
    admin.post("/api/exports", json={"items": [pdf]}); drain()
    name = admin.get("/api/exports").json()[0]["name"]
    z = zipfile.ZipFile(io.BytesIO(admin.get(f"/api/exports/{name}").content))
    page = z.read("OPEN-ME.html").decode()
    assert page.count("</script>") == 1 and "snare" in page
    assert z.testzip() is None and len(z.namelist()) == 2
    assert admin.get("/api/exports/..%2f..%2fdb").status_code == 404
    assert admin.delete(f"/api/exports/{name}").status_code == 200


def test_supplies_days(admin):
    db.set_setting("household", 2)
    base = {"unit": "jug", "quantity": 10}
    admin.post("/api/supplies", json={**base, "name": "Water", "category": "water", "per_unit": 7.6})
    admin.post("/api/supplies", json={**base, "name": "Old", "category": "water", "per_unit": 7.6, "expires": "2001-01-01"})
    admin.post("/api/supplies", json={"name": "Pills", "category": "medicine", "quantity": 30, "daily_use": 2})
    d = admin.get("/api/supplies").json()
    assert d["water_days"] == 10 and d["food_days"] == 0
    assert next(s for s in d["supplies"] if s["name"] == "Pills")["days"] == 15


def test_gpx_round_trip(admin):
    admin.post("/api/pins", json={"name": "Spring & <creek>", "kind": "water", "lat": 44.1, "lon": -71.2})
    gpx = admin.get("/api/pins.gpx").content
    assert admin.post("/api/pins.gpx", content=gpx).json() == {"added": 1}
    a, b = admin.get("/api/pins").json()
    assert {**a, "id": 0, "created": 0} == {**b, "id": 0, "created": 0}
    bomb = b'<!DOCTYPE x [<!ENTITY a "aaaa">]><gpx><wpt lat="1" lon="1"><name>&a;</name></wpt></gpx>'
    assert admin.post("/api/pins.gpx", content=bomb).status_code == 400


def test_radio_csv(admin):
    chirp = "Location,Name,Frequency,Duplex,Offset,Tone,rToneFreq,Mode,Comment\n0,W1AW,146.940,-,0.600,Tone,88.5,FM,club\n1,Simplex,146.520,,0.600,,88.5,FM,\n"
    assert admin.post("/api/frequencies.csv", content=chirp.encode()).json() == {"added": 2}
    simplex, w1 = admin.get("/api/frequencies").json()
    assert (w1["offset_mhz"], w1["tone"]) == (-0.6, "88.5") and (simplex["offset_mhz"], simplex["tone"]) == (0, "")
    assert admin.post("/api/frequencies.csv", content=b"a,b\n1,2\n").status_code == 400


def test_backup_restores(admin):
    admin.post("/api/notes", json={"title": "Keep me", "body": "b"})
    admin.post("/api/health/backup"); drain()
    newest = sorted(config.BACKUPS.glob("avault-*.db"))[-1]
    con = sqlite3.connect(newest)
    assert con.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    assert con.execute("SELECT title FROM items WHERE kind='note'").fetchone() == ("Keep me",)


def test_password_change_signs_others_out(admin, reader):
    rae = next(u for u in admin.get("/api/users").json() if u["name"] == "Rae")["id"]
    assert admin.put(f"/api/users/{rae}/password", json={"password": "brand new password"}).status_code == 200
    assert reader.get("/api/items").status_code == 401
    assert admin.delete("/api/users/%d" % rae).status_code == 200


def test_no_backup_before_setup(web):
    from avault import worker
    worker.schedule()
    assert not db.active_jobs("backup")
    web.post("/api/setup", json={"name": "Ada", "password": PASSWORD})
    worker.schedule()
    assert len(db.active_jobs("backup")) == 1
