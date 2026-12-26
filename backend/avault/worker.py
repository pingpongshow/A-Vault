"""Background jobs: downloads, OCR, indexing, website capture, maps, exports and upkeep.

Jobs live in the database. Each handler can be stopped at any point and picks up where it left off.
"""
import json
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import time
import traceback
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import unquote, urlparse

import httpx

from . import catalog, config, db, export, library, text, zims

# Each lane runs one job at a time, so a long download never holds up a new PDF.
LANES = {"net-1": ("download", "map"), "net-2": ("download", "map"), "files": ("ingest", "export"),
         "read-1": ("pdf", "index"), "read-2": ("pdf",), "crawl": ("crawl",), "upkeep": ("scrub", "backup")}


class Stopped(Exception):
    pass


class Ctx:
    def __init__(self, job: dict):
        self.job, self.payload = job, job["payload"]
        self._last = 0.0

    def check(self) -> None:
        r = db.row("SELECT want FROM jobs WHERE id=?", (self.job["id"],))
        if not r or r["want"]:
            raise Stopped(r["want"] if r else "cancel")

    def progress(self, part: float, detail: str = "", force: bool = False) -> None:
        """Report, and stop here if someone asked for that. Rate-limited, so call it freely."""
        now = time.monotonic()
        if not force and now - self._last < 0.7:
            return
        self._last = now
        db.run("UPDATE jobs SET progress=?, detail=? WHERE id=?", (max(0, min(1, part)), detail, self.job["id"]))
        self.check()

    def save(self) -> None:
        db.run("UPDATE jobs SET payload=? WHERE id=?", (json.dumps(self.payload), self.job["id"]))


def gb(n: float) -> str:
    return f"{n / 1e9:.2f} GB" if n >= 1e9 else f"{n / 1e6:.1f} MB"


# --- files --------------------------------------------------------------------

def do_ingest(ctx: Ctx) -> str:
    p = ctx.payload
    path = Path(p["path"])
    if not path.exists():
        raise library.Rejected("The file is no longer there.")
    total = path.stat().st_size or 1
    _, message = library.ingest(path, p["name"], topic=p.get("topic", ""),
                                tick=lambda done: ctx.progress(done / total, "Checking the file"))
    return message


def do_pdf(ctx: Ctx) -> str:
    it = db.item(ctx.payload["item"])
    if not it:
        raise Stopped("cancel")
    path = library.item_file(it)
    pages = text.pdf_page_texts(path)
    pages += [""] * (it["pages"] - len(pages))
    done = {r["page"] for r in db.rows("SELECT page FROM docs WHERE item_id=?", (it["id"],))}
    todo = [(n, body) for n, body in enumerate(pages, 1) if n not in done]
    scans = [n for n, body in todo if text.needs_ocr(body)]
    db.add_docs(it["id"], [("", n, it["title"], body) for n, body in todo if not text.needs_ocr(body)])
    if scans:
        with ThreadPoolExecutor(config.OCR_WORKERS) as pool:
            size = config.OCR_WORKERS * 2
            for i in range(0, len(scans), size):
                ctx.progress(i / len(scans), f"Reading scanned page {i + 1} of {len(scans)}", force=True)
                batch = scans[i:i + size]
                read = list(pool.map(lambda n: text.ocr_page(path, n), batch))
                db.add_docs(it["id"], [("", n, it["title"], body) for n, body in zip(batch, read)])
    found = db.row("SELECT COUNT(*) n FROM docs d JOIN fts ON fts.rowid=d.id WHERE d.item_id=? AND length(trim(fts.body))>0",
                   (it["id"],))["n"]
    db.update_item(it["id"], status="ready", meta={**it["meta"], "ocr_pages": len(scans) or it["meta"].get("ocr_pages", 0)})
    return f"{found} of {len(pages)} pages searchable" + (f", {len(scans)} read by OCR" if scans else "")


def do_index(ctx: Ctx) -> str:
    """Build our own index for an archive that has none, including PDFs stored inside it."""
    it = db.item(ctx.payload["item"])
    if not it:
        raise Stopped("cancel")
    only_pdf, ocr = ctx.payload.get("only_pdf", False), ctx.payload.get("ocr", False)
    at = ctx.payload.get("at", 0)
    if not at:
        db.clear_docs(it["id"])
    arc, _ = zims.archive(it["filename"])
    total, batch = arc.all_entry_count, []
    titles = zims.pdf_titles(arc)
    seen, scanned = ctx.payload.get("seen", 0), ctx.payload.get("scanned", 0)

    def flush(next_at: int) -> None:
        nonlocal batch
        with db.tx():
            db.add_docs(it["id"], batch)
            ctx.payload.update(at=next_at, seen=seen, scanned=scanned)
            ctx.save()
        batch = []

    for n in range(at, total):
        entry = arc.get_entry_by_id(n)
        if entry.is_redirect:
            continue
        try:
            item = entry.get_item()
            kind = item.mimetype.split(";")[0]
            if kind == "text/html" and not only_pdf:
                title, body = text.html_text(bytes(item.content))
                if len(body) > 40:
                    batch.append((entry.path, 0, title or entry.title or library.pretty(entry.path), body))
                    seen += 1
            elif kind == "application/pdf" or entry.path.lower().endswith(".pdf"):
                with tempfile.NamedTemporaryFile(dir=config.TMP, suffix=".pdf") as f:
                    f.write(item.content)
                    f.flush()
                    name = unquote(entry.path.rsplit("/", 1)[-1])
                    given = entry.title if entry.title not in ("", entry.path, name) else ""
                    title = titles.get(name) or given or library.pretty(name)
                    for page, body in enumerate(text.pdf_page_texts(Path(f.name)), 1):
                        if text.needs_ocr(body):
                            if ocr:
                                ctx.progress(n / total, f"Reading {title}, page {page}")
                                body = text.ocr_page(Path(f.name), page) or body
                            else:
                                scanned += 1
                                if not body.strip():
                                    continue
                        batch.append((entry.path, page, title, body))
                        seen += 1
        except Stopped:
            raise
        except Exception as e:  # one bad file must not stop the archive
            print(f"index: skipped {entry.path}: {e}", flush=True)
        if len(batch) >= 200:
            flush(n + 1)
        ctx.progress(n / total, f"{seen} pages indexed")
    flush(total)
    db.update_item(it["id"], status="ready", meta={**it["meta"], "own_index": seen, "unread_scans": scanned,
                                                    "deep_index": True})
    return f"{seen} pages indexed" + (f"; {scanned} scanned or blank PDF pages have no text yet" if scanned else "")


# --- network ------------------------------------------------------------------

def do_download(ctx: Ctx) -> str:
    p = ctx.payload
    url = p["url"]
    name = unquote(urlparse(url).path.rsplit("/", 1)[-1]) or "download"
    part = config.TMP / f"job-{ctx.job['id']}.part"
    have = part.stat().st_size if part.exists() else 0
    library.need_space(max(0, p.get("size", 0) - have))
    tries = 0
    with httpx.Client(follow_redirects=True, timeout=httpx.Timeout(60, connect=20)) as http:
        while True:
            have = part.stat().st_size if part.exists() else 0
            try:
                headers = {"Range": f"bytes={have}-", "If-Range": p["etag"]} if have and p.get("etag") else {}
                with http.stream("GET", url, headers={**headers, "Accept-Encoding": "identity"}) as r:
                    if r.status_code == 416 and have:
                        break
                    r.raise_for_status()
                    if r.status_code != 206:
                        have = 0
                    etag = r.headers.get("etag", "")
                    p["etag"] = "" if etag.startswith("W/") else etag
                    ctx.save()
                    total = have + int(r.headers.get("content-length", 0))
                    library.need_space(total - have)
                    began, base, checked = time.monotonic(), have, 0.0
                    with part.open("ab" if have else "wb") as f:
                        for block in r.iter_raw():
                            f.write(block)
                            have += len(block)
                            tries = 0
                            now = time.monotonic()
                            if now - checked > 10:
                                checked = now
                                library.need_space(0)
                            speed = (have - base) / max(0.1, now - began)
                            ctx.progress(have / total if total else 0, f"{gb(have)} of {gb(total)}, {gb(speed)}/s")
                    if total and have < total:
                        raise httpx.ReadError("connection closed early")
                    break
            except httpx.HTTPStatusError as e:
                if e.response.status_code < 500:
                    raise library.Rejected(f"The server answered {e.response.status_code} for this file.") from None
                error = e
            except httpx.TransportError as e:
                error = e
            tries += 1
            if tries > 5:
                raise library.Rejected("The connection kept failing. Retry to continue from where it stopped.") from error
            for _ in range(min(60, 3 * 2 ** tries)):
                ctx.progress(p.get("size") and have / p["size"] or 0, "Connection lost, trying again")
                time.sleep(1)
        size = part.stat().st_size
        digest = library.sha256(part, lambda d: ctx.progress(d / size, "Verifying"))
        if p.get("verify"):
            r = http.get(url + ".sha256")
            r.raise_for_status()
            if r.text.split()[0].lower() != digest:
                part.unlink()
                raise library.Rejected("The download did not match its published checksum, so it was deleted. Try again.")
    ctx.progress(1, "Adding to the library", force=True)
    extra = {"catalog_key": p["key"]} if p.get("key") else {}
    _, message = library.ingest(part, name, topic=p.get("topic", ""), digest=digest, extra=extra,
                                source_url=p.get("source_url", ""), date=p.get("date", ""), replace=p.get("replace"))
    return message


def latest_map_build() -> dict:
    r = httpx.get("https://build-metadata.protomaps.dev/builds.json", timeout=30)
    r.raise_for_status()
    return max(r.json(), key=lambda b: b["key"])


def do_map(ctx: Ctx) -> str:
    p = ctx.payload
    library.need_space(p.get("size", 0))
    build = latest_map_build()
    out = config.TMP / f"job-{ctx.job['id']}.pmtiles"
    out.unlink(missing_ok=True)
    proc = subprocess.Popen(["pmtiles", "extract", f"https://build.protomaps.com/{build['key']}", str(out),
                             f"--bbox={','.join(str(x) for x in p['bbox'])}", f"--maxzoom={p['maxzoom']}"],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
    tail = []
    reader = threading.Thread(target=lambda: [tail.append(c) for c in iter(lambda: proc.stdout.read(80), "")], daemon=True)
    reader.start()
    try:
        while proc.poll() is None:
            size = out.stat().st_size if out.exists() else 0
            ctx.progress(size / p["size"] if p.get("size") else 0, f"{gb(size)} fetched")
            time.sleep(0.5)
    except BaseException:
        proc.kill()
        proc.wait()
        out.unlink(missing_ok=True)
        raise
    reader.join(5)
    if proc.returncode:
        print("".join(tail)[-2000:], flush=True)
        out.unlink(missing_ok=True)
        raise library.Rejected("The map could not be fetched. Check the internet connection and retry.")
    date = f"{build['key'][:4]}-{build['key'][4:6]}-{build['key'][6:8]}"
    _, message = library.ingest(out, f"{p['name']}.pmtiles", title=p["name"], date=date,
                                extra={"bbox": p["bbox"], "maxzoom": p["maxzoom"]})
    return message


# --- website capture ------------------------------------------------------------
# The crawler container sees only the crawl folder. We leave it a request file and read back its status file.

def do_crawl(ctx: Ctx) -> str:
    p = ctx.payload
    box = config.CRAWL / f"job-{ctx.job['id']}"
    status_file, control = box / "status.json", box / "control"
    if not box.exists():
        library.need_space(int(p["max_mb"] * 1e6 * 2))
        box.mkdir()
        temp = box / "request.tmp"
        temp.write_text(json.dumps({k: p[k] for k in ("url", "scope", "max_pages", "max_mb", "max_minutes", "title")}
                                   | {"allow_hosts": db.setting("crawl_allow_hosts")}))
        temp.replace(box / "request.json")
    quiet = time.monotonic()
    try:
        while True:
            status = {}
            try:
                status = json.loads(status_file.read_text())
            except (OSError, ValueError):
                pass
            state = status.get("state")
            if state == "done":
                break
            if state == "failed":
                raise library.Rejected(status.get("error") or "The capture failed.")
            if state or not quiet:
                quiet = 0
            elif time.monotonic() - quiet > 120:
                raise library.Rejected("The crawler is not running. Start it with: docker compose up -d crawler")
            ctx.progress(status.get("progress", 0), status.get("detail", "Waiting for the crawler"))
            library.need_space(0)
            time.sleep(1)
        ctx.progress(1, "Adding to the library", force=True)
        host = urlparse(p["url"]).hostname
        old = db.item(p["replace"]) if p.get("replace") else None
        settings = {k: p[k] for k in ("url", "scope", "max_pages", "max_mb", "max_minutes", "every_days")}
        if old:
            settings["every_days"] = old["meta"].get("crawl", {}).get("every_days", 0)
        extra = {"crawl": {**settings, "last": time.time(), "pages": status.get("pages", 0), "last_error": ""}}
        _, message = library.ingest(box / status["file"], f"{host}.zim", topic=p.get("topic", ""),
                                    title=p.get("title") or host, source_url=p["url"], kind="site", extra=extra,
                                    replace=old["id"] if old else None, date=time.strftime("%Y-%m-%d"))
    except Stopped:
        control.write_text("cancel")
        for _ in range(40):  # the crawler hands its files over before it reports back
            if not status_file.exists() or json.loads(status_file.read_text()).get("state") in ("failed", "done"):
                break
            time.sleep(0.5)
        shutil.rmtree(box, ignore_errors=True)
        raise
    except Exception as e:
        control.write_text("cancel")
        if p.get("replace") and (old := db.item(p["replace"])):
            crawl = {**old["meta"].get("crawl", {}), "last_error": str(e), "last_try": time.time()}
            db.update_item(old["id"], meta={**old["meta"], "crawl": crawl})
        shutil.rmtree(box, ignore_errors=True)
        raise
    shutil.rmtree(box, ignore_errors=True)
    return f"{status.get('pages', 0)} pages captured. {message}"


# --- upkeep -----------------------------------------------------------------------

def do_scrub(ctx: Ctx) -> str:
    items = db.rows("SELECT * FROM items WHERE filename<>'' ORDER BY id")
    total, done, bad = sum(i["size"] for i in items) or 1, 0, 0
    for it in items:
        path = library.item_file(it)
        health = "ok"
        if not path.exists():
            health = "missing" if db.item(it["id"]) else ""
        elif library.sha256(path, lambda d: ctx.progress((done + d) / total, f"Checking {it['title']}")) != it["sha256"]:
            health = "damaged"
        bad += health in ("missing", "damaged")
        db.run("UPDATE items SET health=?, checked=? WHERE id=? AND sha256=?", (health, time.time(), it["id"], it["sha256"]))
        done += it["size"]
    db.set_setting("last_scrub", time.time())
    return f"{len(items)} files checked, " + (f"{bad} need attention" if bad else "all intact")


def do_backup(ctx: Ctx) -> str:
    """Accounts, notes, supplies, pins and the index. Library files are not copied."""
    target = config.BACKUPS / f"avault-{time.strftime('%Y%m%d-%H%M%S')}.db"
    temp = target.with_suffix(".tmp")
    copy = sqlite3.connect(temp)
    with copy:
        db.connect().backup(copy)
    copy.close()
    temp.replace(target)
    for old in sorted(config.BACKUPS.glob("avault-*.db"))[:-7]:
        old.unlink()
    db.set_setting("last_backup", time.time())
    return f"Saved as {target.name}"


def do_export(ctx: Ctx) -> str:
    ids = ctx.payload["items"]
    items = [i for i in (db.item(x) for x in ids) if i and i["filename"]]
    library.need_space(int(sum(i["size"] for i in items) * 1.02))
    name = f"avault-{time.strftime('%Y%m%d-%H%M%S')}.zip"
    temp = config.EXPORTS / (name + ".part")
    total, done = sum(i["size"] for i in items) or 1, 0
    try:
        with zipfile.ZipFile(temp, "w", zipfile.ZIP_STORED, allowZip64=True) as z:
            page, entries = export.usb_pages(items)
            z.writestr("OPEN-ME.html", page)
            for it, inside in entries:
                with library.item_file(it).open("rb") as src, z.open(zipfile.ZipInfo(inside, time.localtime()[:6]), "w", force_zip64=True) as dst:
                    while block := src.read(4 << 20):
                        dst.write(block)
                        done += len(block)
                        ctx.progress(done / total, f"Copying {it['title']}")
        temp.replace(config.EXPORTS / name)
    finally:
        temp.unlink(missing_ok=True)
    return name


HANDLERS = {"ingest": do_ingest, "pdf": do_pdf, "index": do_index, "download": do_download, "map": do_map,
            "crawl": do_crawl, "scrub": do_scrub, "backup": do_backup, "export": do_export}


def clean_up(job: dict) -> None:
    """Remove the leftovers of a job that will not continue."""
    for suffix in (".part", ".pmtiles"):
        (config.TMP / f"job-{job['id']}{suffix}").unlink(missing_ok=True)
    if job["kind"] == "crawl":
        shutil.rmtree(config.CRAWL / f"job-{job['id']}", ignore_errors=True)


def take(kinds: tuple[str, ...]) -> dict | None:
    with db.tx() as con:
        r = con.execute(f"SELECT id FROM jobs WHERE state='queued' AND kind IN ({','.join('?' * len(kinds))}) "
                        "ORDER BY id LIMIT 1", kinds).fetchone()
        if not r:
            return None
        con.execute("UPDATE jobs SET state='running', want='', error='', started=? WHERE id=?", (time.time(), r["id"]))
    return db.job(r["id"])


def finish(job_id: int, state: str, detail: str = "", error: str = "") -> None:
    db.run("UPDATE jobs SET state=?, want='', detail=?, error=?, finished=?, progress=CASE WHEN ?='done' THEN 1 ELSE progress END "
           "WHERE id=?", (state, detail, error, time.time(), state, job_id))


def run_job(job: dict) -> None:
    def fail(message: str) -> None:
        finish(job["id"], "failed", "", message)
        item_id = job["payload"].get("item")
        if item_id and db.item(item_id):
            db.update_item(item_id, status="failed", error=message)

    try:
        finish(job["id"], "done", HANDLERS[job["kind"]](Ctx(job)))
    except Stopped as e:
        if str(e) == "pause":
            finish(job["id"], "paused", "Paused")
        else:
            finish(job["id"], "cancelled")
            clean_up(job)
    except (library.Rejected, text.BadPDF) as e:
        fail(str(e))
    except httpx.HTTPError:
        fail("Could not reach the internet. Check the connection and retry.")
    except Exception as e:
        traceback.print_exc()
        if job["payload"].get("item") and not db.item(job["payload"]["item"]):
            finish(job["id"], "cancelled")
        else:
            fail(f"Something went wrong: {e}")
    # A rejected import moves aside, so the watched folder does not offer it again.
    if job["kind"] == "ingest" and db.job(job["id"])["state"] in ("failed", "cancelled"):
        path = Path(job["payload"]["path"])
        if path.exists():
            if path.is_relative_to(config.IMPORT):
                aside = config.IMPORT / "rejected"
                aside.mkdir(exist_ok=True)
                path.replace(aside / path.name)
            else:
                path.unlink()


_sizes: dict[Path, tuple] = {}


def watch_folder() -> None:
    """Queue files dropped into the import folder once they have stopped growing."""
    waiting = {j["payload"]["path"] for j in db.active_jobs("ingest")}
    present = set()
    for path in config.IMPORT.rglob("*"):
        if path.suffix.lower() not in library.SUFFIXES or path.name.startswith(".") or not path.is_file() or path.is_symlink():
            continue
        if path.is_relative_to(config.IMPORT / "rejected") or str(path) in waiting:
            continue
        stat = path.stat()
        now = (stat.st_size, stat.st_mtime)
        present.add(path)
        if stat.st_size and _sizes.get(path) == now:
            _sizes.pop(path)
            db.add_job("ingest", f"Add {path.name}", {"path": str(path), "name": path.name, "topic": path.parent.name.lower()})
        else:
            _sizes[path] = now
    for gone in set(_sizes) - present:
        _sizes.pop(gone)


def crawl_payload(it: dict) -> dict:
    crawl = it["meta"]["crawl"]
    return {k: crawl[k] for k in ("url", "scope", "max_pages", "max_mb", "max_minutes", "every_days")} | \
        {"title": it["title"], "topic": it["topic"], "replace": it["id"]}


def schedule() -> None:
    now = time.time()
    busy = {j["payload"].get("replace") for j in db.active_jobs("crawl")}
    for r in db.rows("SELECT id FROM items WHERE kind='site'"):
        it = db.item(r["id"])
        crawl = it["meta"].get("crawl") or {}
        every = crawl.get("every_days", 0)
        # After a failure, wait a day before trying again.
        if every and it["id"] not in busy and now - crawl.get("last", 0) > every * 86400 and now - crawl.get("last_try", 0) > 86400:
            db.add_job("crawl", f"Refresh {it['title']}", crawl_payload(it))
    # Nothing is worth backing up until someone has set the vault up.
    if now - db.setting("last_backup") > 86400 and db.row("SELECT 1 FROM users") and not db.active_jobs("backup"):
        db.add_job("backup", "Daily backup")
    last = db.setting("last_scrub")
    if not last:
        db.set_setting("last_scrub", now)
    elif db.setting("scrub_days") and now - last > db.setting("scrub_days") * 86400 and not db.active_jobs("scrub"):
        db.add_job("scrub", "Check every file")
    db.run("DELETE FROM jobs WHERE state IN ('done','cancelled') AND finished<?", (now - 14 * 86400,))


def lane(kinds: tuple[str, ...]) -> None:
    while True:
        try:
            job = take(kinds)
            if job:
                run_job(job)
                continue
        except Exception:
            traceback.print_exc()
            time.sleep(5)
        time.sleep(1)


def recover() -> None:
    """After a restart, unfinished work goes back in the queue."""
    db.run("UPDATE jobs SET state='cancelled', want='' WHERE state='running' AND want='cancel'")
    db.run("UPDATE jobs SET state='paused', want='' WHERE state='running' AND want='pause'")
    db.run("UPDATE jobs SET state='queued', want='' WHERE state='running'")
    keep = {r["id"] for r in db.rows("SELECT id FROM jobs WHERE state IN ('queued','paused','failed')")}
    for path in [*config.TMP.glob("job-*"), *config.CRAWL.glob("job-*")]:
        number = re.match(r"job-(\d+)", path.name)
        if number and int(number[1]) not in keep:
            shutil.rmtree(path, ignore_errors=True) if path.is_dir() else path.unlink(missing_ok=True)
    zims.write_library()


def main() -> None:
    os.umask(0o022)
    recover()
    for kinds in LANES.values():
        threading.Thread(target=lane, args=(kinds,), daemon=True).start()
    print("worker ready", flush=True)
    tick = 0
    while True:
        try:
            watch_folder()
            if tick % 6 == 0:
                schedule()
            (config.TMP / "worker.alive").touch()
        except Exception:
            traceback.print_exc()
        tick += 1
        time.sleep(10)
