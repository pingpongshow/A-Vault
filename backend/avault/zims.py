"""Everything that opens ZIM files."""
import ast
import re
import time
import threading
import uuid
from collections import OrderedDict
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from libzim.reader import Archive
from libzim.search import Query as ZimQuery, Searcher

from . import config, db, text

_open: OrderedDict = OrderedDict()
_guard = threading.Lock()
MAX_OPEN = 64


def archive(filename: str) -> tuple[Archive, threading.Lock]:
    """An open archive and the lock its searches must hold."""
    path = config.LIBRARY / filename
    with _guard:
        hit = _open.get(filename)
        if hit:
            _open.move_to_end(filename)
            return hit
        hit = _open[filename] = (Archive(path), threading.Lock())
        while len(_open) > MAX_OPEN:
            _open.popitem(last=False)
        return hit


def forget(filename: str) -> None:
    with _guard:
        _open.pop(filename, None)


def metadata(path: Path) -> dict:
    arc = Archive(path)
    keys = set(arc.metadata_keys)

    def get(key):
        return bytes(arc.get_metadata(key)).decode("utf-8", "replace").strip() if key in keys else ""

    return {"title": get("Title") or path.stem, "description": get("Description"), "name": get("Name"),
            "flavour": get("Flavour"), "date": get("Date"), "source": get("Source"), "creator": get("Creator"),
            "license": get("License"), "language": get("Language"), "articles": arc.article_count,
            "has_index": arc.has_fulltext_index, "pdfs": _pdf_count(arc, get("Counter"))}


def _pdf_count(arc: Archive, counter: str) -> int:
    """How many PDFs are inside. An archive's own index usually leaves their text out."""
    if counter:
        found = re.search(r"application/pdf[^=]*=(\d+)", counter)
        return int(found[1]) if found else 0
    if arc.all_entry_count > 50_000:
        return 0
    entries = (arc.get_entry_by_id(n) for n in range(arc.all_entry_count))
    return sum(1 for e in entries if not e.is_redirect and e.get_item().mimetype.startswith("application/pdf"))


def pdf_titles(arc: Archive) -> dict[str, str]:
    """Proper titles for PDFs in openZIM's prepper libraries, which list them in a script file."""
    try:
        raw = bytes(arc.get_entry_by_path("database.js").get_item().content).decode("utf-8", "replace")
        listed = ast.literal_eval(raw[raw.index("["):raw.rindex("]") + 1])  # reads data only, never runs it
        return {name: d["ti"].strip() for d in listed for name in d["fp"] if d.get("ti")}
    except (KeyError, ValueError, SyntaxError, TypeError, AttributeError):
        return {}


def icon(filename: str) -> bytes | None:
    arc, _ = archive(filename)
    try:
        return bytes(arc.get_illustration_item(48).content)
    except Exception:
        return None


def book(filename: str) -> str:
    """The name Kiwix gives a file in its URLs."""
    return Path(filename).stem


def safe_stem(value: str) -> str:
    return re.sub(r"[^a-z0-9.-]+", "_", value.lower()).strip("_.-")[:90] or "archive"


def read(filename: str, path: str) -> tuple[str, bytes]:
    """(mimetype, bytes). Raises KeyError when the path is not in the archive."""
    item = archive(filename)[0].get_entry_by_path(path).get_item()
    return item.mimetype, bytes(item.content)


def article(filename: str, path: str) -> tuple[str, str]:
    entry = archive(filename)[0].get_entry_by_path(path)
    item = entry.get_item()
    if "html" not in item.mimetype:
        return entry.title, ""
    title, body = text.html_text(bytes(item.content))
    return title or entry.title, body


def search(filename: str, words: str, limit: int) -> list[str]:
    arc, lock = archive(filename)
    with lock:
        found = Searcher(arc).search(ZimQuery().set_query(words))
        return [r.path for r in found.get_results(0, limit)]


def write_library() -> None:
    """The OPDS list Kiwix watches. Written beside the ZIM files, then swapped in whole."""
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    lines = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<feed xmlns="http://www.w3.org/2005/Atom" xmlns:opds="https://specs.opds.io/opds-1.2">',
             f"  <id>urn:uuid:{uuid.uuid5(uuid.NAMESPACE_URL, 'avault')}</id><title>A-Vault</title><updated>{stamp}</updated>"]
    for it in db.rows("SELECT * FROM items WHERE kind IN ('dataset','site') AND filename<>'' ORDER BY id"):
        if (config.LIBRARY / it["filename"]).exists():
            uid = uuid.uuid5(uuid.NAMESPACE_URL, it["filename"])
            lines.append(f'  <entry><id>urn:uuid:{uid}</id><title>{escape(it["title"])}</title><updated>{stamp}</updated>'
                         f'<link rel="http://opds-spec.org/acquisition/open-access" href={quoteattr(it["filename"])} '
                         f'type="application/x-zim" length="{it["size"]}"/></entry>')
    lines.append("</feed>")
    target = config.LIBRARY / "library.xml"
    temp = target.with_suffix(".tmp")
    temp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    temp.chmod(0o644)
    temp.replace(target)
