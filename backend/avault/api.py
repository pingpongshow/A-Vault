"""The app's API and pages."""
import csv
import io
import json
import mimetypes
import re
import shutil
import time
from pathlib import Path
from typing import Literal
from urllib.parse import quote, urlparse
from xml.sax.saxutils import escape

import httpx
from defusedxml import ElementTree
from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from . import __version__, auth, catalog, config, db, export, library, search as finder, worker, zims

app = FastAPI(title="A-Vault", version=__version__, docs_url=None, redoc_url=None, openapi_url=None)
Viewer, Member, Admin = Depends(auth.viewer), Depends(auth.member), Depends(auth.admin)
Topic = Literal["water", "food", "medical", "shelter", "power", "comms", "repair", "security", "navigation", "farming", "reference"]

POLICY = ("default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; font-src 'self' data:; "
          "script-src 'self' 'wasm-unsafe-eval'; worker-src 'self' blob:; connect-src 'self' data: blob:; "
          "frame-src http: https:; frame-ancestors 'self'; base-uri 'self'; form-action 'self'; object-src 'none'")


@app.middleware("http")
async def guard(request: Request, call_next):
    # Another site cannot add this header without permission, which stops forged requests.
    if request.method not in ("GET", "HEAD") and request.headers.get("x-avault") != "1":
        return JSONResponse({"detail": "This request did not come from A-Vault."}, 403)
    response = await call_next(request)
    response.headers.setdefault("Content-Security-Policy", POLICY)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    if request.url.path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")
    return response


@app.exception_handler(library.Rejected)
def rejected(_, e):
    return JSONResponse({"detail": str(e)}, 400)


# --- accounts -----------------------------------------------------------------

class Login(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    password: str = Field(min_length=1, max_length=200)


class NewUser(BaseModel):
    name: str = Field(min_length=1, max_length=60, pattern=r"^\S(.*\S)?$")
    password: str = Field(min_length=10, max_length=200)
    role: Literal["admin", "reader"] = "reader"


def _signed_in(response: Response, token: str) -> dict:
    response.set_cookie(auth.COOKIE, token, max_age=auth.SESSION_DAYS * 86400, httponly=True, samesite="lax",
                        secure=config.SECURE_COOKIES)
    return {"ok": True}


@app.get("/api/me")
def me(request: Request):
    return {"user": auth.current(request), "setup": not db.row("SELECT 1 FROM users"), "version": __version__,
            "name": db.setting("vault_name"), "topics": config.TOPICS,
            "content_port": config.CONTENT_PORT, "content_origin": config.CONTENT_ORIGIN}


@app.post("/api/setup")
def setup(body: NewUser, response: Response):
    with db.tx() as con:
        if con.execute("SELECT 1 FROM users").fetchone():
            raise HTTPException(409, "A-Vault is already set up. Sign in instead.")
        user_id = db.run("INSERT INTO users(name,password,role,created) VALUES(?,?,'admin',?)",
                         (body.name, auth.hash_password(body.password), time.time()))
    return _signed_in(response, auth.new_session(user_id))


@app.post("/api/login")
def login(body: Login, request: Request, response: Response):
    return _signed_in(response, auth.login(body.name, body.password, request.client.host))


@app.post("/api/logout")
def logout(request: Request, response: Response):
    auth.end_session(request.cookies.get(auth.COOKIE, ""))
    response.delete_cookie(auth.COOKIE)
    return {"ok": True}


@app.get("/api/users")
def users(_=Admin):
    return db.rows("SELECT id, name, role, created FROM users ORDER BY name")


@app.post("/api/users")
def add_user(body: NewUser, _=Admin):
    if db.row("SELECT 1 FROM users WHERE name=?", (body.name,)):
        raise HTTPException(409, "Someone already has that name.")
    return {"id": db.run("INSERT INTO users(name,password,role,created) VALUES(?,?,?,?)",
                         (body.name, auth.hash_password(body.password), body.role, time.time()))}


@app.delete("/api/users/{user_id}")
def delete_user(user_id: int, user=Admin):
    if user_id == user["id"]:
        raise HTTPException(400, "You can't delete your own account.")
    db.run("DELETE FROM users WHERE id=?", (user_id,))
    return {"ok": True}


class Password(BaseModel):
    password: str = Field(min_length=10, max_length=200)


@app.put("/api/users/{user_id}/password")
def set_password(user_id: int, body: Password, user=Member):
    if user["role"] != "admin" and user_id != user["id"]:
        raise HTTPException(403, "Only an admin can change someone else's password.")
    db.run("UPDATE users SET password=? WHERE id=?", (auth.hash_password(body.password), user_id))
    if user_id != user["id"]:
        db.run("DELETE FROM sessions WHERE user_id=?", (user_id,))
    return {"ok": True}


# --- finding and reading --------------------------------------------------------

def visible(item_id: int, user: dict) -> dict:
    it = db.item(item_id)
    if not it or it["kind"] == "note" and user["role"] == "guest":
        raise HTTPException(404, "That item is no longer in the library.")
    return it


@app.get("/api/search")
def search(q: str = Query(max_length=300), kind: list[str] = Query([]), topic: list[str] = Query([]),
           item: int | None = None, limit: int = Query(30, ge=1, le=100), user=Viewer):
    return finder.search(q, kind, topic, item, limit, private=user["role"] != "guest")


@app.get("/api/items")
def items(kind: str = "", topic: str = "", q: str = "", sort: Literal["title", "new", "size"] = "new", user=Viewer):
    where, args = ["kind NOT IN ('note','card')"], []
    for name, value in (("kind", kind), ("topic", topic)):
        if value:
            where.append(f"{name}=?"); args.append(value)
    if q:
        where.append("title LIKE ? ESCAPE '\\'"); args.append("%" + re.sub(r"([%_\\])", r"\\\1", q) + "%")
    order = {"title": "title COLLATE NOCASE", "new": "created DESC", "size": "size DESC"}[sort]
    found = db.rows(f"SELECT * FROM items WHERE {' AND '.join(where)} ORDER BY {order}", args)
    for f in found:
        f["meta"] = json.loads(f["meta"])
    return found


@app.get("/api/overview")
def overview(user=Viewer):
    kinds = {r["kind"]: r["n"] for r in db.rows("SELECT kind, COUNT(*) n FROM items GROUP BY kind")}
    topics = {r["topic"]: r["n"] for r in db.rows(
        "SELECT topic, COUNT(*) n FROM items WHERE kind NOT IN ('note','card') GROUP BY topic")}
    return {"kinds": kinds, "topics": topics, "pages": db.row("SELECT COUNT(*) n FROM docs")["n"]}


@app.get("/api/items/{item_id}")
def item(item_id: int, user=Viewer):
    it = visible(item_id, user)
    it.pop("sha256")
    it["book"] = zims.book(it["filename"]) if it["kind"] in ("dataset", "site") else ""
    return it


class ItemEdit(BaseModel):
    title: str | None = Field(None, min_length=1, max_length=300)
    topic: Topic | None = None
    every_days: int | None = Field(None, ge=0, le=365)


@app.patch("/api/items/{item_id}")
def edit_item(item_id: int, body: ItemEdit, user=Admin):
    it = visible(item_id, user)
    changes = body.model_dump(exclude_none=True)
    every = changes.pop("every_days", None)
    if every is not None and it["meta"].get("crawl"):
        changes["meta"] = {**it["meta"], "crawl": {**it["meta"]["crawl"], "every_days": every}}
    if changes:
        db.update_item(item_id, **changes)
        if "title" in changes and it["kind"] in ("dataset", "site"):
            zims.write_library()
    return {"ok": True}


@app.delete("/api/items/{item_id}")
def delete_item(item_id: int, user=Admin):
    it = visible(item_id, user)
    library.remove(it)
    return {"ok": True}


@app.post("/api/items/{item_id}/reindex")
def reindex(item_id: int, ocr: bool = False, user=Admin):
    it = visible(item_id, user)
    if any(j["payload"].get("item") == item_id for k in ("pdf", "index") for j in db.active_jobs(k)):
        raise HTTPException(409, "This item is already being read.")
    if it["kind"] == "pdf":
        db.clear_docs(item_id)
        job = db.add_job("pdf", f"Read {it['title']}", {"item": item_id})
    elif it["kind"] in ("dataset", "site"):
        job = db.add_job("index", f"Index {it['title']}", {"item": item_id, "only_pdf": bool(it["has_index"]), "ocr": ocr})
    else:
        raise HTTPException(400, "This item has nothing to index.")
    db.update_item(item_id, status="indexing", error="")
    return {"job": job}


@app.get("/api/items/{item_id}/file")
def item_file(item_id: int, path: str = "", user=Viewer):
    """A PDF, map or PDF stored inside an archive. Never HTML: that belongs on the content address."""
    it = visible(item_id, user)
    if it["kind"] in ("dataset", "site"):
        try:
            _, body = zims.read(it["filename"], path)
        except KeyError:
            raise HTTPException(404, "That file is not in the archive.") from None
        if not body.startswith(b"%PDF-"):
            raise HTTPException(400, "Only PDFs open here.")
        return Response(body, media_type="application/pdf", headers={"Cache-Control": "private, max-age=600"})
    if not it["filename"]:
        raise HTTPException(404, "This item has no file.")
    file = library.item_file(it)
    if not file.exists():
        raise HTTPException(404, "The file is missing from the disk.")
    kind = "application/pdf" if it["kind"] == "pdf" else "application/octet-stream"
    return FileResponse(file, media_type=kind, filename=zims.safe_stem(it["title"]) + file.suffix,
                        content_disposition_type="inline", headers={"Cache-Control": "private, max-age=600"})


@app.get("/api/items/{item_id}/image")
def image(item_id: int, user=Viewer):
    it = visible(item_id, user)
    headers = {"Cache-Control": "private, max-age=86400"}
    thumb = config.THUMBS / f"{item_id}.jpg"
    if thumb.exists():
        return FileResponse(thumb, media_type="image/jpeg", headers=headers)
    if it["kind"] in ("dataset", "site"):
        icon = zims.icon(it["filename"])
        if icon:
            return Response(icon, media_type="image/png", headers=headers)
    raise HTTPException(404, "No image.")


@app.get("/api/items/{item_id}/open")
def open_item(item_id: int, path: str = "", user=Viewer):
    """A one-minute link to an archived page on the content address."""
    it = visible(item_id, user)
    if it["kind"] not in ("dataset", "site"):
        raise HTTPException(400, "This item opens in the app.")
    target = f"/content/{quote(zims.book(it['filename']))}/{quote(path, safe='/')}"
    return {"path": f"/_open?t={auth.sign('ticket', 60)}&next={quote(target, safe='')}"}


# --- adding things ----------------------------------------------------------------

@app.put("/api/uploads")
async def upload(request: Request, name: str = Query(min_length=1, max_length=300), topic: str = "", user=Admin):
    name = Path(name.replace("\\", "/")).name
    if Path(name).suffix.lower() not in library.SUFFIXES:
        raise HTTPException(400, "Only PDF, ZIM and PMTiles files can be added.")
    size = int(request.headers.get("content-length") or 0)
    library.need_space(size)
    target = config.TMP / f"upload-{time.time_ns()}{Path(name).suffix.lower()}"
    try:
        with target.open("wb") as f:
            async for block in request.stream():
                await run_in_threadpool(f.write, block)
        if size and target.stat().st_size != size:
            raise HTTPException(400, "The upload was cut short. Try again.")
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    return {"job": db.add_job("ingest", f"Add {name}", {"path": str(target), "name": name, "topic": topic})}


class Crawl(BaseModel):
    url: str = Field(max_length=2000)
    title: str = Field("", max_length=200)
    topic: Topic = "reference"
    scope: Literal["page", "prefix", "host", "domain"] = "prefix"
    max_pages: int = Field(500, ge=1, le=100_000)
    max_mb: int = Field(1000, ge=10, le=200_000)
    max_minutes: int = Field(240, ge=1, le=10_080)
    every_days: int = Field(0, ge=0, le=365)


@app.post("/api/crawls")
def crawl(body: Crawl, _=Admin):
    parts = urlparse(body.url.strip())
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username:
        raise HTTPException(400, "Enter a full web address, such as https://example.com/guides/")
    payload = body.model_dump() | {"url": body.url.strip()}
    return {"job": db.add_job("crawl", f"Capture {body.title or parts.hostname}", payload)}


@app.post("/api/items/{item_id}/recrawl")
def recrawl(item_id: int, user=Admin):
    it = visible(item_id, user)
    if not it["meta"].get("crawl"):
        raise HTTPException(400, "This item was not captured from a website.")
    if any(j["payload"].get("replace") == item_id for j in db.active_jobs("crawl")):
        raise HTTPException(409, "A refresh is already under way.")
    return {"job": db.add_job("crawl", f"Refresh {it['title']}", worker.crawl_payload(it))}


@app.get("/api/catalog")
def catalog_list(q: str = "", topic: str = "", state: str = "", _=Admin):
    data = catalog.load()
    words = q.lower().split()
    found = [e for e in catalog.with_state(data["entries"])
             if all(w in f"{e['title']} {e['summary']} {e['name']} {e['category']}".lower() for w in words)
             and (not topic or e["topic"] == topic) and (not state or e["state"] == state)]
    found.sort(key=lambda e: (e["title"].lower(), e["size"]))
    return {"fetched": data["fetched"], "total": len(data["entries"]), "matches": len(found), "entries": found[:150],
            "packs": catalog.packs(), "free": library.free_bytes(), "reserve": db.setting("min_free_gb") * 1e9}


@app.post("/api/catalog/refresh")
def catalog_refresh(_=Admin):
    try:
        return {"total": len(catalog.refresh()["entries"])}
    except httpx.HTTPError:
        raise HTTPException(503, "The Kiwix catalog can't be reached. Check the internet connection.") from None


class Keys(BaseModel):
    keys: list[str] = Field(min_length=1, max_length=200)


@app.post("/api/catalog/install")
def catalog_install(body: Keys, _=Admin):
    wanted = [e for e in catalog.with_state(catalog.load()["entries"])
              if e["key"] in body.keys and e["state"] in ("available", "update")]
    if not wanted:
        raise HTTPException(400, "Those datasets are already installed or downloading.")
    waiting = sum(j["payload"].get("size", 0) * (1 - j["progress"]) for j in db.active_jobs("download"))
    library.need_space(int(sum(e["size"] for e in wanted) + waiting))
    return {"jobs": [catalog.queue(e) for e in wanted]}


class FromLink(BaseModel):
    url: str = Field(max_length=2000, pattern=r"^https?://")
    topic: Topic = "reference"


@app.post("/api/downloads")
def download(body: FromLink, _=Admin):
    name = urlparse(body.url).path.rsplit("/", 1)[-1]
    if Path(name).suffix.lower() not in library.SUFFIXES:
        raise HTTPException(400, "The link must end in .pdf, .zim or .pmtiles.")
    return {"job": db.add_job("download", f"Download {name}", {"url": body.url, "topic": body.topic, "source_url": body.url})}


# --- jobs --------------------------------------------------------------------------

@app.get("/api/jobs")
def jobs(_=Admin):
    found = db.rows("SELECT id, kind, title, state, want, progress, detail, error, created, started, finished FROM jobs "
                    "ORDER BY CASE WHEN state IN ('running','queued','paused') THEN 0 ELSE 1 END, "
                    "CASE WHEN state IN ('running','queued','paused') THEN id ELSE -id END LIMIT 200")
    alive = config.TMP / "worker.alive"
    return {"jobs": found, "worker": alive.exists() and time.time() - alive.stat().st_mtime < 60}


@app.post("/api/jobs/{job_id}/{action}")
def job_action(job_id: int, action: Literal["pause", "resume", "cancel", "retry", "clear"], _=Admin):
    job = db.job(job_id)
    if not job:
        raise HTTPException(404, "That job is gone.")
    if action == "pause":
        if job["kind"] == "crawl" and job["state"] == "running":
            raise HTTPException(400, "A capture can't be paused once it is running. Cancel it and start again later.")
        db.run("UPDATE jobs SET want='pause' WHERE id=? AND state='running'", (job_id,))
        db.run("UPDATE jobs SET state='paused' WHERE id=? AND state='queued'", (job_id,))
    elif action == "cancel":
        db.run("UPDATE jobs SET want='cancel' WHERE id=? AND state='running'", (job_id,))
        if db.run("UPDATE jobs SET state='cancelled', finished=? WHERE id=? AND state IN ('queued','paused','failed')", (time.time(), job_id)):
            if job["kind"] == "crawl" and (box := config.CRAWL / f"job-{job_id}").exists():
                (box / "control").write_text("cancel")
            worker.clean_up(job)
        item_id = job["payload"].get("item")
        if item_id and db.item(item_id):
            db.update_item(item_id, status="failed", error="Reading was cancelled, so not every page is searchable.")
    elif action in ("resume", "retry"):
        if job["kind"] == "ingest" and not Path(job["payload"]["path"]).exists():
            raise HTTPException(400, "The original file is gone. Add it again.")
        db.run("UPDATE jobs SET state='queued', want='', error='' WHERE id=? AND state IN ('paused','failed')", (job_id,))
    elif job["state"] in ("done", "failed", "cancelled"):
        worker.clean_up(job)
        db.run("DELETE FROM jobs WHERE id=?", (job_id,))
    return {"ok": True}


# --- cards, notes and bookmarks ------------------------------------------------------

class Card(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    topic: Topic = "medical"
    steps: list[str] = Field(max_length=30)
    source: str = Field("", max_length=300)
    source_url: str = Field("", max_length=2000, pattern=r"^(https?://.*)?$")
    content_date: str = Field("", max_length=10)
    from_item: int | None = None
    from_path: str = ""
    from_page: int = 0


@app.get("/api/cards")
def cards(user=Viewer):
    found = [db.item(r["id"]) for r in db.rows("SELECT id FROM items WHERE kind='card'")]
    return sorted(found, key=lambda c: (c["meta"].get("order", 999), c["id"]))


def _card_fields(body: Card) -> dict:
    steps = [s.strip() for s in body.steps if s.strip()]
    if steps and not (body.source.strip() or body.from_item):
        raise HTTPException(400, "Say where these steps come from. Every card needs a source.")
    source = body.source.strip() or (db.item(body.from_item) or {}).get("title", "")
    return {"title": body.title, "topic": body.topic, "source": source, "source_url": body.source_url,
            "content_date": body.content_date,
            "meta": {"steps": steps, "from_item": body.from_item, "from_path": body.from_path, "from_page": body.from_page}}


@app.post("/api/cards")
def add_card(body: Card, user=Admin):
    fields = _card_fields(body)
    title = fields.pop("title")
    card_id = db.add_item("card", title, user["id"], **fields)
    library.index_text(card_id, title, " ".join(fields["meta"]["steps"]))
    return {"id": card_id}


@app.put("/api/cards/{card_id}")
def edit_card(card_id: int, body: Card, _=Admin):
    card = db.item(card_id)
    if not card or card["kind"] != "card":
        raise HTTPException(404, "That card is gone.")
    fields = _card_fields(body)
    if "order" in card["meta"]:
        fields["meta"]["order"] = card["meta"]["order"]
    db.update_item(card_id, **fields)
    library.index_text(card_id, fields["title"], " ".join(fields["meta"]["steps"]))
    return {"ok": True}


class Note(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    body: str = Field("", max_length=200_000)
    topic: Topic = "reference"
    about_item: int | None = None
    about_path: str = ""
    about_page: int = 0


@app.get("/api/notes")
def notes(item: int | None = None, _=Member):
    found = db.rows("SELECT i.*, u.name author FROM items i LEFT JOIN users u ON u.id=i.created_by "
                    "WHERE i.kind='note' ORDER BY i.updated DESC")
    for f in found:
        f["meta"] = json.loads(f["meta"])
    return [f for f in found if item is None or f["meta"].get("about_item") == item]


def _note_meta(body: Note) -> dict:
    about = db.item(body.about_item) if body.about_item else None
    return {"body": body.body, "about_item": about["id"] if about else None, "about_title": about["title"] if about else "",
            "about_path": body.about_path, "about_page": body.about_page}


@app.post("/api/notes")
def add_note(body: Note, user=Member):
    note_id = db.add_item("note", body.title, user["id"], topic=body.topic, meta=_note_meta(body))
    library.index_text(note_id, body.title, body.body)
    return {"id": note_id}


def own_note(note_id: int, user: dict) -> dict:
    note = db.item(note_id)
    if not note or note["kind"] != "note":
        raise HTTPException(404, "That note is gone.")
    if user["role"] != "admin" and note["created_by"] != user["id"]:
        raise HTTPException(403, "Only its author or an admin can change this note.")
    return note


@app.put("/api/notes/{note_id}")
def edit_note(note_id: int, body: Note, user=Member):
    own_note(note_id, user)
    db.update_item(note_id, title=body.title, topic=body.topic, meta=_note_meta(body))
    library.index_text(note_id, body.title, body.body)
    return {"ok": True}


@app.delete("/api/notes/{note_id}")
def delete_note(note_id: int, user=Member):
    library.remove(own_note(note_id, user))
    return {"ok": True}


class Mark(BaseModel):
    item_id: int
    path: str = ""
    page: int = 0
    title: str = Field(min_length=1, max_length=300)


@app.get("/api/bookmarks")
def bookmarks(user=Member):
    return db.rows("SELECT b.*, i.title item_title, i.kind FROM bookmarks b JOIN items i ON i.id=b.item_id "
                   "WHERE b.user_id=? ORDER BY b.created DESC", (user["id"],))


@app.post("/api/bookmarks")
def add_bookmark(body: Mark, user=Member):
    visible(body.item_id, user)
    db.run("INSERT OR IGNORE INTO bookmarks(user_id,item_id,path,page,title,created) VALUES(?,?,?,?,?,?)",
           (user["id"], body.item_id, body.path, body.page, body.title, time.time()))
    return {"ok": True}


@app.delete("/api/bookmarks/{mark_id}")
def delete_bookmark(mark_id: int, user=Member):
    db.run("DELETE FROM bookmarks WHERE id=? AND user_id=?", (mark_id, user["id"]))
    return {"ok": True}


class Part(BaseModel):
    item_id: int
    path: str = ""
    page: int = Field(0, ge=0)
    to: int = Field(0, ge=0)
    title: str = ""


class Binder(BaseModel):
    title: str = Field("Field binder", min_length=1, max_length=120)
    parts: list[Part] = Field(min_length=1, max_length=200)


@app.post("/api/binder")
def binder(body: Binder, user=Viewer):
    pdf = export.binder(body.title, [p.model_dump() for p in body.parts], user["role"] != "guest")
    return Response(pdf, media_type="application/pdf", headers={"Content-Disposition": 'attachment; filename="binder.pdf"'})


class Export(BaseModel):
    items: list[int] = Field(min_length=1, max_length=5000)


@app.post("/api/exports")
def start_export(body: Export, _=Admin):
    return {"job": db.add_job("export", f"USB copy of {len(body.items)} items", {"items": body.items})}


@app.get("/api/exports")
def exports(_=Admin):
    return [{"name": p.name, "size": p.stat().st_size} for p in sorted(config.EXPORTS.glob("avault-*.zip"), reverse=True)]


def _export_file(name: str) -> Path:
    file = config.EXPORTS / name
    if not re.fullmatch(r"avault-[\d-]+\.zip", name) or not file.exists():
        raise HTTPException(404, "That copy is gone.")
    return file


@app.get("/api/exports/{name}")
def get_export(name: str, _=Admin):
    return FileResponse(_export_file(name), filename=name, media_type="application/zip")


@app.delete("/api/exports/{name}")
def delete_export(name: str, _=Admin):
    _export_file(name).unlink()
    return {"ok": True}


# --- maps ------------------------------------------------------------------------------

class Region(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    bbox: tuple[float, float, float, float]
    maxzoom: int = Field(14, ge=4, le=15)
    size: int = Field(0, ge=0)

    def check(self):
        west, south, east, north = self.bbox
        if not (-180 <= west < east <= 180 and -85.06 <= south < north <= 85.06):
            raise HTTPException(400, "Those map edges are not valid. West must be less than east, and south less than north.")


@app.post("/api/maps/estimate")
def estimate_map(body: Region, _=Admin):
    import subprocess
    body.check()
    try:
        build = worker.latest_map_build()
        out = subprocess.run(["pmtiles", "extract", f"https://build.protomaps.com/{build['key']}", str(config.TMP / "estimate.pmtiles"),
                              f"--bbox={','.join(map(str, body.bbox))}", f"--maxzoom={body.maxzoom}", "--dry-run"],
                             capture_output=True, text=True, timeout=170)
    except (httpx.HTTPError, subprocess.TimeoutExpired):
        raise HTTPException(503, "The map server can't be reached. Check the internet connection.") from None
    found = re.search(r"archive size of ([\d.]+)\s*([kMGT]?)i?B", out.stdout + out.stderr)
    if not found:
        print(out.stdout, out.stderr, flush=True)
        raise HTTPException(502, "The map server gave no size for that area.")
    return {"size": int(float(found[1]) * {"": 1, "k": 1e3, "M": 1e6, "G": 1e9, "T": 1e12}[found[2]]), "date": build["key"][:8]}


@app.post("/api/maps")
def add_map(body: Region, _=Admin):
    body.check()
    library.need_space(body.size)
    return {"job": db.add_job("map", f"Map of {body.name}", {"name": body.name, "bbox": body.bbox, "maxzoom": body.maxzoom, "size": body.size})}


class Pin(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    kind: Literal["water", "cache", "rally", "shelter", "medical", "danger", "other"] = "other"
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    notes: str = Field("", max_length=2000)


@app.get("/api/pins")
def pins(_=Member):
    return db.rows("SELECT * FROM pins ORDER BY name COLLATE NOCASE")


@app.post("/api/pins")
def add_pin(body: Pin, _=Member):
    return {"id": db.run("INSERT INTO pins(name,kind,lat,lon,notes,created) VALUES(?,?,?,?,?,?)",
                         (body.name, body.kind, body.lat, body.lon, body.notes, time.time()))}


@app.put("/api/pins/{pin_id}")
def edit_pin(pin_id: int, body: Pin, _=Member):
    db.run("UPDATE pins SET name=?,kind=?,lat=?,lon=?,notes=? WHERE id=?",
           (body.name, body.kind, body.lat, body.lon, body.notes, pin_id))
    return {"ok": True}


@app.delete("/api/pins/{pin_id}")
def delete_pin(pin_id: int, _=Member):
    db.run("DELETE FROM pins WHERE id=?", (pin_id,))
    return {"ok": True}


@app.get("/api/pins.gpx")
def pins_gpx(_=Member):
    points = "".join(f'<wpt lat="{p["lat"]}" lon="{p["lon"]}"><name>{escape(p["name"])}</name>'
                     f'<desc>{escape(p["notes"])}</desc><type>{p["kind"]}</type></wpt>' for p in pins(None))
    return Response('<?xml version="1.0" encoding="UTF-8"?><gpx version="1.1" creator="A-Vault" '
                    f'xmlns="http://www.topografix.com/GPX/1/1">{points}</gpx>', media_type="application/gpx+xml",
                    headers={"Content-Disposition": 'attachment; filename="avault-pins.gpx"'})


async def small_body(request: Request, limit: int = 5_000_000) -> bytes:
    data = b""
    async for block in request.stream():
        data += block
        if len(data) > limit:
            raise HTTPException(413, "That file is too large.")
    return data


@app.post("/api/pins.gpx")
async def import_gpx(request: Request, _=Member):
    try:
        root = ElementTree.fromstring(await small_body(request))
        points = [e for e in root.iter() if e.tag.rsplit("}", 1)[-1] == "wpt"]
        made = []
        for e in points:
            part = {c.tag.rsplit("}", 1)[-1]: (c.text or "").strip() for c in e}
            kind = part.get("type") if part.get("type") in Pin.model_fields["kind"].annotation.__args__ else "other"
            made.append(Pin(name=(part.get("name") or "Waypoint")[:120], kind=kind, lat=float(e.get("lat")),
                            lon=float(e.get("lon")), notes=(part.get("desc") or part.get("cmt") or "")[:2000]))
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(400, "That is not a valid GPX file.") from None
    with db.tx():
        for p in made:
            db.run("INSERT INTO pins(name,kind,lat,lon,notes,created) VALUES(?,?,?,?,?,?)",
                   (p.name, p.kind, p.lat, p.lon, p.notes, time.time()))
    return {"added": len(made)}


# --- supplies --------------------------------------------------------------------------

class Supply(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    category: Literal["water", "food", "medicine", "fuel", "gear"] = "gear"
    quantity: float = Field(1, ge=0, le=1e9)
    unit: str = Field("", max_length=30)
    per_unit: float = Field(0, ge=0, le=1e9, description="Litres for water, kcal for food")
    daily_use: float = Field(0, ge=0, le=1e9)
    minimum: float = Field(0, ge=0, le=1e9)
    expires: str = Field("", pattern=r"^(\d{4}-\d\d-\d\d)?$")
    location: str = Field("", max_length=120)
    notes: str = Field("", max_length=2000)


@app.get("/api/supplies")
def supplies(_=Member):
    found = db.rows("SELECT * FROM supplies ORDER BY category, name COLLATE NOCASE")
    today, people = time.strftime("%Y-%m-%d"), max(1, db.setting("household"))
    good = [s for s in found if not s["expires"] or s["expires"] >= today]

    def days(category: str, need: float):
        amount = sum(s["quantity"] * s["per_unit"] for s in good if s["category"] == category)
        return round(amount / (need * people), 1) if need else None

    for s in found:
        s["days"] = round(s["quantity"] / s["daily_use"], 1) if s["daily_use"] else None
    return {"supplies": found, "household": people, "water_l_per_day": db.setting("water_l_per_day"),
            "kcal_per_day": db.setting("kcal_per_day"), "water_days": days("water", db.setting("water_l_per_day")),
            "food_days": days("food", db.setting("kcal_per_day"))}


@app.post("/api/supplies")
def add_supply(body: Supply, _=Member):
    v = body.model_dump()
    return {"id": db.run(f"INSERT INTO supplies({','.join(v)},updated) VALUES({','.join('?' * len(v))},?)", (*v.values(), time.time()))}


@app.put("/api/supplies/{supply_id}")
def edit_supply(supply_id: int, body: Supply, _=Member):
    v = body.model_dump()
    db.run(f"UPDATE supplies SET {','.join(k + '=?' for k in v)}, updated=? WHERE id=?", (*v.values(), time.time(), supply_id))
    return {"ok": True}


@app.delete("/api/supplies/{supply_id}")
def delete_supply(supply_id: int, _=Member):
    db.run("DELETE FROM supplies WHERE id=?", (supply_id,))
    return {"ok": True}


# --- radio -------------------------------------------------------------------------------

class Frequency(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    mhz: float = Field(gt=0, le=300_000)
    offset_mhz: float = Field(0, ge=-1000, le=1000)
    tone: str = Field("", max_length=30)
    mode: str = Field("FM", max_length=20)
    location: str = Field("", max_length=120)
    notes: str = Field("", max_length=1000)


@app.get("/api/frequencies")
def frequencies(_=Viewer):
    return db.rows("SELECT * FROM frequencies ORDER BY mhz")


def _save_frequency(f: Frequency) -> int:
    v = f.model_dump()
    return db.run(f"INSERT INTO frequencies({','.join(v)}) VALUES({','.join('?' * len(v))})", tuple(v.values()))


@app.post("/api/frequencies")
def add_frequency(body: Frequency, _=Member):
    return {"id": _save_frequency(body)}


@app.delete("/api/frequencies/{frequency_id}")
def delete_frequency(frequency_id: int, _=Member):
    db.run("DELETE FROM frequencies WHERE id=?", (frequency_id,))
    return {"ok": True}


def read_radio_csv(raw: str) -> list[Frequency]:
    """CHIRP exports, or any CSV with a frequency column in MHz."""
    out = []
    for record in csv.DictReader(io.StringIO(raw.lstrip("\ufeff"))):
        r = {(k or "").strip().lower(): (v or "").strip() for k, v in record.items() if isinstance(v, str)}

        def pick(*names):
            return next((r[n] for n in names if r.get(n)), "")

        mhz = pick("frequency", "mhz", "freq", "output freq", "rx", "receive frequency")
        try:
            value = float(mhz)
        except ValueError:
            continue
        shift = 0.0
        try:
            shift = abs(float(pick("offset", "offset_mhz") or 0)) * {"-": -1, "": 0 if "duplex" in r else 1, "+": 1}.get(r.get("duplex", ""), 0)
            if "duplex" not in r:
                shift = float(pick("offset", "offset_mhz") or 0)
        except ValueError:
            pass
        tone = pick("tone", "tone_type")
        tone = r.get("rtonefreq", "") if tone.lower() in ("tone", "tsql") else ("" if "rtonefreq" in r else tone)
        out.append(Frequency(name=(pick("name", "callsign", "call", "description") or mhz)[:120], mhz=value, offset_mhz=shift,
                             tone=tone[:30], mode=(pick("mode") or "FM")[:20], location=pick("location name", "city", "place", "county")[:120],
                             notes=pick("comment", "notes")[:1000]))
    return out


@app.post("/api/frequencies.csv")
async def import_frequencies(request: Request, _=Member):
    try:
        found = read_radio_csv((await small_body(request)).decode("utf-8", "replace"))
    except (csv.Error, ValueError):
        found = []
    if not found:
        raise HTTPException(400, "No frequencies found. The CSV needs a header row with a Frequency column in MHz.")
    with db.tx():
        for f in found:
            _save_frequency(f)
    return {"added": len(found)}


# --- settings and health -------------------------------------------------------------------

class Settings(BaseModel):
    vault_name: str = Field(min_length=1, max_length=60)
    guest_access: bool
    min_free_gb: float = Field(ge=1, le=100_000)
    household: int = Field(ge=1, le=1000)
    water_l_per_day: float = Field(gt=0, le=100)
    kcal_per_day: int = Field(gt=0, le=20_000)
    crawl_allow_hosts: list[str] = Field(max_length=50)
    catalog_lang: str = Field(pattern=r"^[a-z]{3}$")
    scrub_days: int = Field(ge=0, le=365)


@app.get("/api/settings")
def get_settings(_=Admin):
    return {k: db.setting(k) for k in Settings.model_fields}


@app.put("/api/settings")
def put_settings(body: Settings, _=Admin):
    for k, v in body.model_dump().items():
        db.set_setting(k, [h.strip().lower() for h in v if h.strip()] if k == "crawl_allow_hosts" else v)
    return {"ok": True}


@app.get("/api/health")
def health(_=Admin):
    disk = shutil.disk_usage(config.DATA)
    return {"disk": {"total": disk.total, "free": disk.free},
            "kinds": db.rows("SELECT kind, COUNT(*) n, SUM(size) size FROM items WHERE filename<>'' GROUP BY kind"),
            "database": sum(p.stat().st_size for p in config.DB_DIR.glob("avault.db*")),
            "problems": db.rows("SELECT id, kind, title, status, error, health FROM items WHERE health IN ('missing','damaged') OR status='failed'"),
            "last_scrub": db.setting("last_scrub"), "last_backup": db.setting("last_backup"),
            "backups": sorted((p.name for p in config.BACKUPS.glob("avault-*.db")), reverse=True)}


@app.post("/api/health/{task}")
def start_task(task: Literal["scrub", "backup"], _=Admin):
    if db.active_jobs(task):
        raise HTTPException(409, "That is already running.")
    return {"job": db.add_job(task, "Check every file" if task == "scrub" else "Backup")}


@app.get("/api/ping")
def ping():
    db.row("SELECT 1")
    return {"ok": True}


@app.api_route("/api/{rest:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
def unknown(rest: str):
    raise HTTPException(404, "No such address.")


@app.get("/{path:path}")
def page(path: str):
    """The web app. Unknown paths get the app itself, which does its own routing."""
    root = config.STATIC.resolve()
    file = (root / path).resolve()
    if path and file.is_relative_to(root) and file.is_file():
        cache = "public, max-age=31536000, immutable" if path.startswith("assets/") else "no-cache"
        kind = {".mjs": "text/javascript", ".pbf": "application/x-protobuf", ".wasm": "application/wasm"}.get(file.suffix) or mimetypes.guess_type(file.name)[0]
        return FileResponse(file, media_type=kind, headers={"Cache-Control": cache})
    if Path(path).suffix and not path.startswith("read/"):
        raise HTTPException(404, "Not found.")
    return FileResponse(root / "index.html", headers={"Cache-Control": "no-cache"})
