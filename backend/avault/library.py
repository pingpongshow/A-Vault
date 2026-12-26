"""Putting files into the library, and taking them out."""
import hashlib
import json
import shutil
import time
from pathlib import Path

from . import catalog, config, db, text, zims

SUFFIXES = {".pdf", ".zim", ".pmtiles"}
# Archives up to this size have their PDFs indexed without asking. Larger ones can take days.
AUTO_PDF_BYTES = 10e9
MAGIC = {".zim": b"ZIM\x04", ".pmtiles": b"PMTiles"}


class Rejected(Exception):
    """A problem to show the admin as is."""


def folder(kind: str) -> Path:
    return {"pdf": config.PDFS, "map": config.MAPS}.get(kind, config.LIBRARY)


def item_file(it: dict) -> Path:
    return folder(it["kind"]) / it["filename"]


def free_bytes() -> int:
    return shutil.disk_usage(config.DATA).free


def need_space(extra: int = 0) -> None:
    keep = float(db.setting("min_free_gb")) * 1e9
    if free_bytes() - extra < keep:
        raise Rejected(f"Not enough disk space. This needs {extra / 1e9:.1f} GB, {free_bytes() / 1e9:.1f} GB is free, "
                       f"and {keep / 1e9:.0f} GB is kept in reserve.")


def sha256(path: Path, tick=None) -> str:
    digest, done = hashlib.sha256(), 0
    with path.open("rb") as f:
        while block := f.read(4 << 20):
            digest.update(block)
            done += len(block)
            if tick:
                tick(done)
    return digest.hexdigest()


def pretty(name: str) -> str:
    words = Path(name).stem.replace("_", " ").replace("-", " ").strip()
    return words[:1].upper() + words[1:] or "Untitled"


def ingest(path: Path, name: str, topic: str = "", title: str = "", source_url: str = "", digest: str = "",
           kind: str = "", extra: dict | None = None, replace: int | None = None, date: str = "", tick=None) -> tuple[int, str]:
    """Move one finished file into the library. Returns (item id, message)."""
    suffix = Path(name).suffix.lower()
    if suffix not in SUFFIXES:
        raise Rejected("Only PDF, ZIM and PMTiles files can be added.")
    with path.open("rb") as f:
        head = f.read(1024)
    if suffix in MAGIC and not head.startswith(MAGIC[suffix]) or suffix == ".pdf" and b"%PDF-" not in head:
        raise Rejected(f"This is not a valid {suffix[1:].upper()} file.")
    digest = digest or sha256(path, tick)
    twin = db.row("SELECT id, title FROM items WHERE sha256=? AND id IS NOT ?", (digest, replace))
    if twin:
        path.unlink()
        return twin["id"], f"Already in the library as “{twin['title']}”."
    size = path.stat().st_size
    topic = topic if topic in config.TOPICS else ""

    if suffix == ".pdf":
        try:
            info = text.pdf_info(path)
        except text.BadPDF as e:
            raise Rejected(str(e)) from None
        meta_title = info["title"] if len(info["title"]) > 5 and "." not in info["title"][-5:] else ""
        item_id = db.add_item("pdf", title or meta_title or pretty(name), topic=topic or "reference",
                              source=info["author"], source_url=source_url, content_date=info["date"],
                              size=size, sha256=digest, pages=info["pages"], status="indexing",
                              meta={"original_name": name})
        target = config.PDFS / f"{item_id}.pdf"
        path.replace(target)
        db.update_item(item_id, filename=target.name)
        text.pdf_thumb(target, config.THUMBS / f"{item_id}.jpg")
        db.add_job("pdf", f"Read {title or meta_title or pretty(name)}", {"item": item_id})
        return item_id, "Added."

    if suffix == ".pmtiles":
        item_id = db.add_item("map", title or pretty(name), topic="navigation", source="OpenStreetMap via Protomaps",
                              license="ODbL, © OpenStreetMap contributors", size=size, sha256=digest,
                              content_date=date, meta=extra or {})
        target = config.MAPS / f"{item_id}.pmtiles"
        path.replace(target)
        db.update_item(item_id, filename=target.name)
        return item_id, "Added."

    try:
        info = zims.metadata(path)
    except Exception:
        raise Rejected("This ZIM file is damaged or incomplete.") from None
    base = zims.safe_stem(info["name"] + ("_" + info["flavour"] if info["flavour"] else "") if info["name"] else Path(name).stem)
    stamp = int(time.time())
    while (config.LIBRARY / f"{base}_{stamp}.zim").exists():
        stamp += 1
    filename = f"{base}_{stamp}.zim"
    read_now = not info["has_index"] or 0 < info["pdfs"] and size <= AUTO_PDF_BYTES
    fields = dict(source=info["creator"].strip("-"), source_url=source_url or info["source"], license=info["license"],
                  content_date=date or info["date"], size=size, sha256=digest, pages=info["articles"],
                  has_index=int(info["has_index"]), status="indexing" if read_now else "ready",
                  health="", error="")
    meta = {"description": info["description"], "language": info["language"], "original_name": name,
            "pdfs": info["pdfs"], "deep_index": False, "unread_scans": 0, **(extra or {})}
    if info["name"]:
        meta.setdefault("catalog_key", f"{info['name']}|{info['flavour']}")
    path.replace(config.LIBRARY / filename)
    old = db.item(replace) if replace else None
    if old:
        # The previous copy stays in place until this point.
        db.update_item(replace, filename=filename, meta={**old["meta"], **meta}, **fields)
        db.clear_docs(replace)
        zims.write_library()
        (config.LIBRARY / old["filename"]).unlink(missing_ok=True)
        zims.forget(old["filename"])
        item_id = replace
    else:
        item_id = db.add_item(kind or "dataset", title or info["title"], filename=filename,
                              topic=topic or catalog.guess_topic(info["name"] or name), meta=meta, **fields)
        zims.write_library()
    if read_now:
        db.add_job("index", f"Index {title or info['title']}", {"item": item_id, "only_pdf": info["has_index"]})
    return item_id, "Added."


def remove(it: dict) -> None:
    # Stop work on the item first, so a job cannot write to it afterwards.
    for j in db.rows("SELECT id, payload FROM jobs WHERE state IN ('queued','running','paused')"):
        payload = json.loads(j["payload"])
        if it["id"] in (payload.get("item"), payload.get("replace")):
            db.run("UPDATE jobs SET want='cancel' WHERE id=? AND state='running'", (j["id"],))
            db.run("UPDATE jobs SET state='cancelled' WHERE id=? AND state<>'running'", (j["id"],))
    filename = it["filename"]
    with db.tx() as con:
        con.execute("DELETE FROM docs WHERE item_id=?", (it["id"],))
        con.execute("DELETE FROM items WHERE id=?", (it["id"],))
    if it["kind"] in ("dataset", "site"):
        zims.write_library()
        zims.forget(filename)
    if filename:
        item_file(it).unlink(missing_ok=True)
    (config.THUMBS / f"{it['id']}.jpg").unlink(missing_ok=True)


def index_text(item_id: int, title: str, body: str) -> None:
    """Notes and cards: one searchable entry each."""
    with db.tx():
        db.clear_docs(item_id)
        db.add_docs(item_id, [("", 0, title, body)])


def seed_cards() -> None:
    if db.setting("cards_seeded"):
        return
    for n, c in enumerate(json.loads((Path(__file__).parent / "data" / "cards.json").read_text())):
        item_id = db.add_item("card", c["title"], topic=c["topic"], source=c["source"], source_url=c["source_url"],
                              content_date=c["date"], meta={"steps": c["steps"], "order": n})
        if c["steps"]:
            index_text(item_id, c["title"], " ".join(c["steps"]))
    db.set_setting("cards_seeded", True)
