"""One ranked list from two kinds of index.

Our own FTS index holds PDFs, notes, cards and anything without an index of its own.
Archives that ship with an index are asked directly. Scores from different indexes cannot
be compared, so each only nominates candidates; every candidate is then scored the same way.
"""
import math
import time
from concurrent.futures import ThreadPoolExecutor, wait

from . import db, text, zims

_pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="zimsearch")
FROM_FTS = 60
PER_ZIM = 8
ZIM_SECONDS = 6
READ_CHARS = 30_000


def _weights(stems: list[str]) -> dict[str, float]:
    total = db.row("SELECT COUNT(*) n FROM docs")["n"]
    if total < 50 or not stems:
        return {s: 1.0 for s in stems}
    marks = ",".join("?" * len(stems))
    seen = {r["term"]: r["doc"] for r in db.rows(f"SELECT term, doc FROM fts_vocab WHERE term IN ({marks})", stems)}
    return {s: max(0.3, math.log(1 + (total - seen.get(s, 0) + 0.5) / (seen.get(s, 0) + 0.5))) for s in stems}


def score(title: str, body: str, stems: list[str], weights: dict[str, float]) -> float:
    if not stems:
        return 0.0
    words = [text.stem(w) for w in text.WORD.findall(body[:READ_CHARS])]
    heading = [text.stem(w) for w in text.WORD.findall(title)]
    counts = {s: 0 for s in stems}
    for w in words:
        if w in counts:
            counts[w] += 1
    length = 0.5 + 0.5 * len(words) / 600
    top = sum(weights.values())
    total = sum(weights[s] * (n * 2.2) / (n + 1.2 * length) for s, n in counts.items() if n)
    in_title = sum(weights[s] for s in stems if s in heading)
    total += 1.6 * in_title * (0.5 + 0.5 * min(1, len(stems) / max(1, len(heading))))
    if len(stems) > 1:
        pairs = set(zip(words, words[1:])) | set(zip(heading, heading[1:]))
        near = sum(1 for pair in zip(stems, stems[1:]) if pair in pairs)
        total += 0.8 * near * top / len(stems)
    covered = sum(weights[s] for s in stems if counts[s] or s in heading) / top
    return total / top * covered ** 1.5


def _from_zim(it: dict, query: text.Query) -> list[dict]:
    out = []
    for path in zims.search(it["filename"], query.plain, PER_ZIM):
        try:
            title, body = zims.article(it["filename"], path)
        except Exception as e:  # one unreadable page must not lose the rest
            print(f"search: {it['title']}: {path}: {e!r}", flush=True)
            continue
        if query.allows(title + " " + body):
            out.append({"item": it, "path": path, "page": 0, "title": title, "body": body})
    return out


def search(raw: str, kinds=None, topics=None, item_id=None, limit: int = 30, private: bool = True) -> dict:
    started = time.monotonic()
    query = text.Query(raw)
    if not query.fts():
        return {"results": [], "ms": 0, "incomplete": []}
    where, args = ["i.status IN ('ready','indexing')"], []
    if kinds:
        where.append(f"i.kind IN ({','.join('?' * len(kinds))})"); args += kinds
    if topics:
        where.append(f"i.topic IN ({','.join('?' * len(topics))})"); args += topics
    if item_id:
        where.append("i.id=?"); args.append(item_id)
    if not private:
        where.append("i.kind<>'note'")
    scope = " AND ".join(where)
    items = {r["id"]: r for r in db.rows(f"SELECT i.* FROM items i WHERE {scope}", args)}

    slow = {}
    for it in items.values():
        if it["has_index"] and it["kind"] in ("dataset", "site"):
            slow[_pool.submit(_from_zim, it, query)] = it["title"]

    found: dict[tuple, dict] = {}
    for any_word in (False, True):
        sql = (f"SELECT d.id, d.item_id, d.path, d.page, d.title, fts.body FROM fts JOIN docs d ON d.id=fts.rowid "
               f"JOIN items i ON i.id=d.item_id WHERE fts MATCH ? AND {scope} ORDER BY bm25(fts, 4.0, 1.0) LIMIT ?")
        for r in db.rows(sql, (query.fts(any_word), *args, FROM_FTS)):
            if r["item_id"] in items:
                found.setdefault((r["item_id"], r["path"], r["page"]),
                                 {"item": items[r["item_id"]], "path": r["path"], "page": r["page"],
                                  "title": r["title"], "body": r["body"]})
        if len(found) >= 15 or len(query.words) < 2:
            break

    done, late = wait(slow, timeout=ZIM_SECONDS)
    incomplete = [slow[f] for f in late]
    for future in done:
        if future.exception():
            print(f"search: {slow[future]}: {future.exception()!r}", flush=True)
            incomplete.append(slow[future])
            continue
        for hit in future.result():
            found.setdefault((hit["item"]["id"], hit["path"], hit["page"]), hit)

    weights = _weights(query.stems)
    for hit in found.values():
        hit["score"] = score(hit["title"] or hit["item"]["title"], hit["body"], query.stems, weights)
    ranked = sorted((h for h in found.values() if h["score"] > 0), key=lambda h: -h["score"])

    results, per_file = [], {}
    for hit in ranked:
        it = hit["item"]
        # At most three pages from one PDF, so a single book cannot fill the list.
        key = (it["id"], hit["path"])
        if hit["page"] and not item_id:
            per_file[key] = per_file.get(key, 0) + 1
            if per_file[key] > 3:
                continue
        results.append({
            "item_id": it["id"], "kind": it["kind"], "topic": it["topic"], "item_title": it["title"],
            "source": it["source"], "date": it["content_date"], "title": hit["title"] or it["title"],
            "path": hit["path"], "page": hit["page"], "score": round(hit["score"], 3),
            "snippet": text.snippet(hit["body"][:200_000], query.stems)})
        if len(results) >= limit:
            break
    return {"results": results, "ms": round((time.monotonic() - started) * 1000), "incomplete": sorted(incomplete)}
