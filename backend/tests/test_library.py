import http.server
import json
import threading
import time

import pytest

from conftest import add_pdf, drain, make_zim, scanned_pdf, text_pdf
from avault import catalog, config, db, library, search, text, worker, zims


def hits(q, **k): return search.search(q, **k)["results"]


def test_pdf_opens_at_the_matching_page(admin):
    add_pdf(admin, "camp.pdf", text_pdf("Cover page about camping trips", "Purify stream water by boiling it first", "Knots and rope work"))
    top = hits("how to purify water")[0]
    assert (top["page"], top["kind"]) == (2, "pdf")
    assert ["Purify", True] in top["snippet"]


def test_scanned_pdf_is_read_by_ocr(admin):
    jobs = add_pdf(admin, "scan.pdf", scanned_pdf("Apply a tourniquet above the wound"))
    assert "read by OCR" in jobs[-1]["detail"]
    assert hits("tourniquet")[0]["page"] == 1


def test_duplicate_and_broken_files(admin):
    body = text_pdf("Same file twice in a row")
    add_pdf(admin, "a.pdf", body)
    assert "Already in the library" in add_pdf(admin, "b.pdf", body)[0]["detail"]
    assert add_pdf(admin, "bad.pdf", b"<html>not a pdf</html>")[0]["state"] == "failed"
    assert add_pdf(admin, "cut.pdf", b"%PDF-1.4 junk")[0]["state"] == "failed"
    assert db.row("SELECT COUNT(*) n FROM items WHERE kind='pdf'")["n"] == 1
    assert not list(config.TMP.glob("upload-*"))
    assert admin.put("/api/uploads?name=x.exe", content=b"MZ").status_code == 400


def test_search_merges_indexed_unindexed_and_pdf(admin, tmp_path):
    a = make_zim(tmp_path / "a.zim", [("home", "Wells", "<h1>Wells</h1><p>" + "Digging a hand pumped water well needs care. " * 5)], True, "wells")
    b = make_zim(tmp_path / "b.zim", [("home", "Home", "<p>Index of files about nothing much in particular here</p>"),
                                      ("files/rain.pdf", "", text_pdf("Contents", "Collect rain water from a clean roof into a covered barrel"), "application/pdf")], False, "rain")
    library.ingest(a, "a.zim"); library.ingest(b, "b.zim")
    add_pdf(admin, "c.pdf", text_pdf("Store drinking water in food grade jugs for two weeks"))
    drain()
    found = hits("water")
    assert {(h["kind"], h["page"]) for h in found} == {("dataset", 0), ("dataset", 2), ("pdf", 1)}
    inner = next(h for h in found if h["page"] == 2)
    r = admin.get(f"/api/items/{inner['item_id']}/file", params={"path": inner["path"]})
    assert r.content.startswith(b"%PDF-") and r.headers["content-type"] == "application/pdf"
    assert admin.get(f"/api/items/{inner['item_id']}/file", params={"path": "home"}).status_code == 400
    xml = (config.LIBRARY / "library.xml").read_text()
    assert xml.count("<entry") == 2


def test_pdfs_missing_from_an_archives_own_index(admin, tmp_path):
    """Seen in the real Water Treatment Library: it has an index, but only of its home page."""
    listing = "var DATABASE = [\n{'_id': '0', 'ti': 'Distilling: a guide', 'dsc': 'd', 'aut': 'a', 'fp': ['Water (1).pdf']},\n];"
    z = make_zim(tmp_path / "w.zim", [("home", "home", "<p>Library home page listing</p>"), ("database.js", "", listing, "text/javascript"),
                                      ("files/Water (1).pdf", "files/Water (1).pdf", text_pdf("intro", "Condense steam to distill brackish supplies"), "application/pdf")], True, "w")
    item, _ = library.ingest(z, "w.zim")
    assert db.item(item)["meta"]["pdfs"] == 1
    drain()
    top = hits("distill brackish")[0]
    assert (top["title"], top["page"]) == ("Distilling: a guide", 2)
    assert db.item(item)["status"] == "ready"


def test_huge_archives_wait_for_permission(admin, tmp_path, monkeypatch):
    monkeypatch.setattr(library, "AUTO_PDF_BYTES", 10)
    z = make_zim(tmp_path / "w.zim", [("home", "home", "<p>x</p>"), ("a.pdf", "", text_pdf("tallow candle"), "application/pdf")], True, "w")
    item, _ = library.ingest(z, "w.zim")
    assert not drain() and not hits("tallow")
    admin.post(f"/api/items/{item}/reindex"); drain()
    assert hits("tallow")


def test_ranking_prefers_the_page_that_is_about_it(admin, tmp_path):
    filler = "General notes on travel and weather with one mention of a splint. " + "Unrelated words about hills and rivers. " * 60
    library.ingest(make_zim(tmp_path / "r.zim", [("x", "Travel", f"<p>{filler}</p>")], True, "travel"), "r.zim")
    add_pdf(admin, "splint.pdf", text_pdf("Making a splint for a broken arm\nPad the splint and tie the splint above and below"))
    assert [h["kind"] for h in hits("splint broken arm")][0] == "pdf"


def test_query_syntax(admin):
    add_pdf(admin, "q.pdf", text_pdf("solar panel wiring guide", "panel of experts discuss solar storms", "wiring only"))
    assert [h["page"] for h in hits('"solar panel"')] == [1]
    assert {h["page"] for h in hits("solar -storms")} == {1}
    for odd in ('"', "AND OR NOT", "a*b(", "NEAR(x y)", "col:value", "'; DROP TABLE items; --", "-", "🙂"):
        hits(odd)
    assert text.Query("the who").words == ["the", "who"]


def test_excluded_words_and_phrases_apply_to_archives(admin, tmp_path):
    library.ingest(make_zim(tmp_path / "p.zim", [("a", "A", "<p>red clay oven bricks and mortar mixing</p>"), ("b", "B", "<p>clay that is red but no oven phrase, bricks</p>")], True, "p"), "p.zim")
    assert [h["path"] for h in hits('"red clay"')] == ["a"]
    assert [h["path"] for h in hits("bricks -mortar")] == ["b"]


def test_filters_and_private_notes(admin):
    add_pdf(admin, "f.pdf", text_pdf("lantern fuel storage"))
    admin.post("/api/notes", json={"title": "Where", "body": "lantern is in the shed"})
    assert len(hits("lantern")) == 2
    assert [h["kind"] for h in hits("lantern", private=False)] == ["pdf"]
    assert [h["kind"] for h in hits("lantern", kinds=["note"])] == ["note"]
    assert hits("lantern", topics=["water"]) == []


def test_delete_removes_text_file_and_library_entry(admin, tmp_path):
    item, _ = library.ingest(make_zim(tmp_path / "d.zim", [("a", "A", "<p>" + "quicklime mortar " * 9 + "</p>")], False, "d"), "d.zim")
    drain()
    assert hits("quicklime")
    file = library.item_file(db.item(item))
    assert admin.delete(f"/api/items/{item}").status_code == 200
    assert not hits("quicklime") and not file.exists() and "<entry" not in (config.LIBRARY / "library.xml").read_text()
    assert db.row("SELECT COUNT(*) n FROM fts")["n"] == 0


def test_replacing_keeps_one_copy_and_new_text(admin, tmp_path):
    old, _ = library.ingest(make_zim(tmp_path / "1.zim", [("a", "A", "<p>" + "oldword text here " * 5 + "</p>")], False, "s"), "1.zim")
    drain()
    before = db.item(old)["filename"]
    time.sleep(1.1)
    same, _ = library.ingest(make_zim(tmp_path / "2.zim", [("a", "A", "<p>" + "newword text here " * 5 + "</p>")], False, "s"), "2.zim", replace=old)
    drain()
    assert same == old and not (config.LIBRARY / before).exists()
    assert hits("newword") and not hits("oldword")


def test_watched_folder(admin):
    box = config.IMPORT / "medical"
    box.mkdir()
    (box / "aid.pdf").write_bytes(text_pdf("pressure bandage instructions"))
    (config.IMPORT / "junk.pdf").write_bytes(b"nope")
    worker.watch_folder()
    assert not db.rows("SELECT * FROM jobs")  # still settling
    worker.watch_folder(); drain()
    assert hits("bandage")[0]["topic"] == "medical"
    assert not (box / "aid.pdf").exists() and (config.IMPORT / "rejected" / "junk.pdf").exists()
    worker.watch_folder(); worker.watch_folder()
    assert not drain()


def test_pause_resume_and_cancel(admin, tmp_path):
    item, _ = library.ingest(make_zim(tmp_path / "z.zim", [(f"p{n}", f"P{n}", f"<p>entry number {n} mentions kerosene lamps and wicks</p>") for n in range(500)], False, "z"), "z.zim")
    job = worker.take(("index",))
    db.run("UPDATE jobs SET want='pause' WHERE id=?", (job["id"],))
    worker.run_job(job)
    assert db.job(job["id"])["state"] == "paused"
    admin.post(f"/api/jobs/{job['id']}/resume"); drain()
    assert db.row("SELECT COUNT(*) n FROM docs WHERE item_id=?", (item,))["n"] == 500
    admin.post(f"/api/items/{item}/reindex")
    j = db.active_jobs("index")[0]["id"]
    admin.post(f"/api/jobs/{j}/cancel")
    assert db.job(j)["state"] == "cancelled" and not drain()


def test_health_check_finds_damage(admin):
    add_pdf(admin, "h.pdf", text_pdf("health check sample")); add_pdf(admin, "i.pdf", text_pdf("another sample"))
    a, b = db.rows("SELECT * FROM items WHERE kind='pdf'")
    f = library.item_file(a); data = bytearray(f.read_bytes()); data[50] ^= 1; f.write_bytes(data)
    library.item_file(b).unlink()
    admin.post("/api/health/scrub")
    assert "2 need attention" in drain()[-1]["detail"]
    assert {p["health"] for p in admin.get("/api/health").json()["problems"]} == {"damaged", "missing"}


@pytest.fixture
def files(tmp_path):
    """A server with ranges, published checksums and one dropped connection."""
    state = {"drop": True, "ranges": [], "files": {}}

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a): pass

        def do_GET(self):
            body = state["files"].get(self.path.lstrip("/"))
            if body is None:
                self.send_error(404); return
            start = 0
            if r := self.headers.get("Range"):
                start = int(r[6:-1]); state["ranges"].append(start)
            self.send_response(206 if start else 200)
            self.send_header("ETag", '"v1"'); self.send_header("Content-Length", str(len(body) - start)); self.end_headers()
            part = body[start:]
            if state["drop"] and not self.path.endswith(".sha256"):
                state["drop"] = False
                self.wfile.write(part[: len(part) // 2 + 1]); self.wfile.flush(); self.connection.close(); return
            self.wfile.write(part)

    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    state["url"] = f"http://127.0.0.1:{s.server_port}"
    yield state
    s.shutdown()


def _entry(files, name, **k):
    return {"name": "wells", "flavour": "", "title": "Wells", "summary": "", "category": "", "articles": 1, "date": "2026-02-02",
            "size": len(files["files"][name]), "url": f"{files['url']}/{name}", "indexed": True, "topic": "water", **k}


def test_catalog_install_resumes_verifies_and_updates(admin, tmp_path, files, monkeypatch):
    import hashlib
    monkeypatch.setattr(worker.time, "sleep", lambda s: None)
    zim = make_zim(tmp_path / "w.zim", [("a", "Wells", "<p>" + "bucket well digging. " * 5 + "</p>")], True, "wells").read_bytes()
    files["files"] = {"w.zim": zim, "w.zim.sha256": hashlib.sha256(zim).hexdigest().encode() + b"  w.zim"}
    config.CACHE.joinpath("catalog.json").write_text(json.dumps({"fetched": 1, "lang": "eng", "entries": [_entry(files, "w.zim")]}))
    assert admin.post("/api/catalog/install", json={"keys": ["wells|"]}).status_code == 200
    assert admin.get("/api/catalog").json()["entries"][0]["state"] == "downloading"
    assert drain()[0]["state"] == "done"
    assert files["ranges"] and files["ranges"][0] > 0
    assert admin.get("/api/catalog").json()["entries"][0]["state"] == "installed"
    assert hits("bucket")[0]["topic"] == "water"
    config.CACHE.joinpath("catalog.json").write_text(json.dumps({"fetched": 1, "lang": "eng", "entries": [_entry(files, "w.zim", date="2026-09-09")]}))
    assert admin.get("/api/catalog").json()["entries"][0]["state"] == "update"


def test_bad_checksum_is_thrown_away(admin, tmp_path, files):
    files["drop"] = False
    zim = make_zim(tmp_path / "w.zim", [("a", "W", "<p>text</p>")], True, "wells").read_bytes()
    files["files"] = {"w.zim": zim, "w.zim.sha256": b"0" * 64}
    catalog.queue(_entry(files, "w.zim"))
    job = drain()[0]
    assert job["state"] == "failed" and "checksum" in job["error"]
    assert not list(config.TMP.glob("job-*")) and not db.rows("SELECT * FROM items")


def test_no_download_without_space(admin, files):
    db.set_setting("min_free_gb", 90_000)
    files["files"] = {"x.pdf": text_pdf("x")}
    admin.post("/api/downloads", json={"url": files["url"] + "/x.pdf"})
    assert "Not enough disk space" in drain()[0]["error"]


def _crawl(admin, reply, tmp_path, **extra):
    """Stand in for the crawler container."""
    def crawler():
        for _ in range(100):
            for box in config.CRAWL.glob("job-*"):
                if (box / "request.json").exists():
                    if reply["state"] == "done":
                        make_zim(box / "site.zim", [("ex.com/", "Site", "<p>" + reply["words"] * 5 + "</p>")], True, "ex.com")
                    (box / "status.tmp").write_text(json.dumps(reply)); (box / "status.tmp").replace(box / "status.json")
                    return
            time.sleep(0.05)
    t = threading.Thread(target=crawler); t.start()
    jobs = drain(); t.join()
    return jobs


def test_capture_then_failed_refresh_keeps_the_old_copy(admin, tmp_path):
    admin.post("/api/crawls", json={"url": "https://ex.com/", "every_days": 7})
    assert _crawl(admin, {"state": "done", "file": "site.zim", "pages": 4, "words": "compost heap "}, tmp_path)[0]["state"] == "done"
    site = db.item(hits("compost")[0]["item_id"])
    assert site["kind"] == "site" and site["meta"]["crawl"]["pages"] == 4
    worker.schedule(); assert not db.active_jobs("crawl")
    crawl = {**site["meta"]["crawl"], "last": 0}
    db.update_item(site["id"], meta={**site["meta"], "crawl": crawl})
    worker.schedule(); assert len(db.active_jobs("crawl")) == 1
    assert [j["state"] for j in _crawl(admin, {"state": "failed", "error": "Offline."}, tmp_path) if j["kind"] == "crawl"] == ["failed"]
    assert hits("compost") and db.item(site["id"])["meta"]["crawl"]["last_error"] == "Offline."
    worker.schedule(); assert not db.active_jobs("crawl")  # waits a day after a failure
    assert not list(config.CRAWL.glob("job-*"))


def test_restart_continues_work(admin, tmp_path):
    item, _ = library.ingest(make_zim(tmp_path / "r.zim", [(f"p{n}", f"P{n}", f"<p>entry {n} explains rendering lard for soap making</p>") for n in range(450)], False, "r"), "r.zim")
    job = worker.take(("index",))
    ctx, saves = worker.Ctx(job), []
    save = ctx.save
    def crash():
        save(); saves.append(1)
        if len(saves) == 2:
            raise KeyboardInterrupt  # the container stops partway, after two saved batches
    ctx.save = crash
    with pytest.raises(KeyboardInterrupt):
        worker.do_index(ctx)
    db.run("INSERT INTO jobs(kind,title,state,want,created) VALUES('scrub','x','running','cancel',0)")
    worker.recover()
    assert {j["state"] for j in db.rows("SELECT state FROM jobs")} == {"queued", "cancelled"}
    drain()
    assert db.row("SELECT COUNT(*) n, COUNT(DISTINCT path) d FROM docs WHERE item_id=?", (item,)) == {"n": 450, "d": 450}
