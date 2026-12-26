"""The Kiwix catalog, cached so it can be browsed offline, and the starter packs."""
import json
import time
from pathlib import Path

import httpx
from defusedxml import ElementTree

from . import config, db

URL = "https://library.kiwix.org/catalog/v2/entries"
A = "{http://www.w3.org/2005/Atom}"
PACKS = json.loads((Path(__file__).parent / "data" / "packs.json").read_text())

TOPIC_WORDS = {
    "water": ["water"], "food": ["food", "cook", "recipe"], "farming": ["garden", "agri", "farm", "plant"],
    "medical": ["medic", "medlin", "mdwiki", "nhs", "cdc", "health", "nurs"], "power": ["energy", "solar", "electric"],
    "comms": ["ham.", "radio"], "repair": ["ifixit", "diy", "mechanic", "woodwork", "repair"],
    "navigation": ["maps_", "wikivoyage", "outdoors"], "shelter": ["knots", "disaster", "survivor", "appropedia"],
}


def guess_topic(name: str) -> str:
    name = name.lower()
    return next((t for t, words in TOPIC_WORDS.items() if any(w in name for w in words)), "reference")


def _file() -> Path:
    return config.CACHE / "catalog.json"


def refresh() -> dict:
    """Fetch the whole catalog for the chosen language. Raises httpx.HTTPError when offline."""
    lang = db.setting("catalog_lang")
    reply = httpx.get(URL, params={"count": -1, "lang": lang}, timeout=60, follow_redirects=True)
    reply.raise_for_status()
    entries = []
    for e in ElementTree.fromstring(reply.content).findall(A + "entry"):
        link = next((l for l in e.findall(A + "link") if "open-access" in l.get("rel", "")), None)
        if link is None:
            continue
        tags = (e.findtext(A + "tags") or "").split(";")
        name = e.findtext(A + "name") or ""
        entries.append({
            "name": name, "flavour": e.findtext(A + "flavour") or "", "title": e.findtext(A + "title") or name,
            "summary": e.findtext(A + "summary") or "", "category": e.findtext(A + "category") or "",
            "articles": int(e.findtext(A + "articleCount") or 0), "date": (e.findtext(A + "updated") or "")[:10],
            "size": int(link.get("length") or 0), "url": link.get("href", "").removesuffix(".meta4"),
            "indexed": "_ftindex:yes" in tags, "topic": guess_topic(name)})
    data = {"fetched": time.time(), "lang": lang, "entries": entries}
    temp = _file().with_suffix(".tmp")
    temp.write_text(json.dumps(data))
    temp.replace(_file())
    return data


def load() -> dict:
    try:
        return json.loads(_file().read_text())
    except (OSError, ValueError):
        return {"fetched": 0, "lang": "", "entries": []}


def key(entry: dict) -> str:
    return f"{entry['name']}|{entry['flavour']}"


def installed() -> dict[str, dict]:
    out = {}
    for it in db.rows("SELECT id, content_date, meta FROM items WHERE kind='dataset'"):
        meta = json.loads(it["meta"])
        if meta.get("catalog_key"):
            out[meta["catalog_key"]] = {"id": it["id"], "date": it["content_date"]}
    return out


def busy() -> set[str]:
    return {j["payload"].get("key") for j in db.active_jobs("download")}


def with_state(entries: list[dict]) -> list[dict]:
    have, coming = installed(), busy()
    out = []
    for e in entries:
        k = key(e)
        mine = have.get(k)
        state = "downloading" if k in coming else "available"
        if mine and state == "available":
            state = "update" if e["date"] > mine["date"] else "installed"
        out.append({**e, "key": k, "state": state})
    return out


def packs() -> list[dict]:
    by_key = {e["key"]: e for e in with_state(load()["entries"])}
    out = []
    for pack in PACKS:
        entries = [by_key[k] for k in pack["keys"] if k in by_key]
        out.append({"id": pack["id"], "title": pack["title"], "summary": pack["summary"], "entries": entries,
                    "missing": [k for k in pack["keys"] if k not in by_key],
                    "size": sum(e["size"] for e in entries),
                    "left": sum(e["size"] for e in entries if e["state"] == "available")})
    return out


def queue(entry: dict) -> int:
    """Start a download, or an update when an older edition is installed."""
    k = key(entry)
    mine = installed().get(k)
    return db.add_job("download", f"Download {entry['title']}", {
        "url": entry["url"], "verify": True, "key": k, "topic": entry["topic"], "size": entry["size"],
        "date": entry["date"], "replace": mine["id"] if mine else None})
