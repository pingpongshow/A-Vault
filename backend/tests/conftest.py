import io
import os
import tempfile
from pathlib import Path

_root = Path(tempfile.mkdtemp())
os.environ.update(AVAULT_DATA=str(_root / "data"), AVAULT_DB=str(_root / "db"), AVAULT_STATIC=str(_root / "static"))

import pytest
from fastapi.testclient import TestClient
from libzim.writer import Creator, Hint, Item, StringProvider
from PIL import Image, ImageDraw, ImageFont
from reportlab.pdfgen import canvas

from avault import api, auth, config, db, library, worker

PASSWORD = "correct horse battery"
X = {"X-AVault": "1"}


def text_pdf(*pages: str) -> bytes:
    out = io.BytesIO()
    c = canvas.Canvas(out)
    for page in pages:
        for n, line in enumerate(page.split("\n")):
            c.drawString(60, 760 - n * 16, line)
        c.showPage()
    c.save()
    return out.getvalue()


def scanned_pdf(words: str) -> bytes:
    image = Image.new("L", (1700, 2200), 255)
    ImageDraw.Draw(image).text((150, 200), words, fill=0, font=ImageFont.load_default(60))
    out = io.BytesIO()
    image.save(out, "PDF", resolution=200)
    return out.getvalue()


class Entry(Item):
    def __init__(self, path, title, body, mime="text/html"):
        super().__init__()
        self.p, self.t, self.b, self.m = path, title, body, mime

    def get_path(self): return self.p
    def get_title(self): return self.t
    def get_mimetype(self): return self.m
    def get_contentprovider(self): return StringProvider(self.b)
    def get_hints(self): return {Hint.FRONT_ARTICLE: self.m == "text/html"}


def make_zim(path: Path, entries, indexed: bool, name="test_en_all"):
    with Creator(path).config_indexing(indexed, "eng") as z:
        z.set_mainpath(entries[0][0])
        for e in entries:
            z.add_item(Entry(*e))
        for k, v in {"Title": f"Title of {name}", "Name": name, "Language": "eng", "Date": "2026-01-01",
                     "Creator": "Tests", "Description": "d", "Publisher": "p"}.items():
            z.add_metadata(k, v)
    return path


def drain():
    """Run queued jobs here instead of in worker threads."""
    done = []
    while job := worker.take(tuple(worker.HANDLERS)):
        worker.run_job(job)
        done.append(db.job(job["id"]))
    return done


@pytest.fixture(autouse=True)
def vault():
    db.init()
    for t in ("jobs", "docs", "items", "sessions", "users", "pins", "supplies", "frequencies"):
        db.run(f"DELETE FROM {t}")
    db.run("DELETE FROM settings WHERE key<>'secret'")
    db.set_setting("min_free_gb", 0.001)
    auth._fails.clear()
    for folder in (config.IMPORT, config.CRAWL, config.TMP):
        for p in sorted(folder.rglob("*"), reverse=True):
            p.rmdir() if p.is_dir() else p.unlink()
    yield


@pytest.fixture
def web():
    return TestClient(api.app, headers=X)


@pytest.fixture
def admin(web):
    assert web.post("/api/setup", json={"name": "Ada", "password": PASSWORD, "role": "admin"}).status_code == 200
    return web


@pytest.fixture
def reader(admin):
    admin.post("/api/users", json={"name": "Rae", "password": PASSWORD, "role": "reader"})
    c = TestClient(api.app, headers=X)
    assert c.post("/api/login", json={"name": "rae", "password": PASSWORD}).status_code == 200
    return c


def add_pdf(client, name, body):
    assert client.put(f"/api/uploads?name={name}", content=body).status_code == 200
    return drain()
