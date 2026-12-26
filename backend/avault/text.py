"""Words, stems, snippets and text extraction."""
import re
import subprocess
from functools import lru_cache
from pathlib import Path

import snowballstemmer
from selectolax.lexbor import LexborHTMLParser

from . import config

WORD = re.compile(r"\w+", re.UNICODE)
STOP = set("a an and are as at be by can do does for from how i in is it of on or should that the this to "
           "was what when where which who why will with you your my me we".split())


@lru_cache(maxsize=100_000)
def stem(word: str) -> str:
    # 'porter' matches the stemmer SQLite's FTS5 uses. A stemmer object is not thread-safe, so make one per miss.
    return snowballstemmer.stemmer("porter").stemWord(word.lower())


class Query:
    """Parses:  plain words, "exact phrases" and -excluded words."""

    def __init__(self, raw: str):
        raw = raw.replace("“", '"').replace("”", '"')
        self.phrases = [WORD.findall(p) for p in re.findall(r'"([^"]+)"', raw)]
        self.phrases = [p for p in self.phrases if p]
        rest = re.sub(r'"[^"]*"?', " ", raw)
        self.excluded = [w for part in re.findall(r"(?:^|\s)-(\w\S*)", rest) for w in WORD.findall(part)]
        rest = re.sub(r"(?:^|\s)-\w\S*", " ", rest)
        words = WORD.findall(rest)
        self.words = [w for w in words if w.lower() not in STOP] or ([] if self.phrases else words)
        every = self.words + [w for p in self.phrases for w in p if w.lower() not in STOP]
        self.stems = list(dict.fromkeys(stem(w) for w in every))
        self.plain = " ".join(self.words + [w for p in self.phrases for w in p])

    def fts(self, any_word: bool = False) -> str:
        """An FTS5 expression. Every term is quoted, so user text can never be syntax."""
        words = [f'"{w}"' for w in self.words]
        phrases = ['"' + " ".join(p) + '"' for p in self.phrases]
        if any_word and words:
            expr = " AND ".join(phrases + ["(" + " OR ".join(words) + ")"])
        else:
            expr = " AND ".join(phrases + words)
        if expr and self.excluded:
            expr = f"({expr}) NOT ({' OR '.join(chr(34) + w + chr(34) for w in self.excluded)})"
        return expr

    def allows(self, body: str) -> bool:
        """Phrase and exclusion check for sources whose own index does not apply them."""
        if not self.phrases and not self.excluded:
            return True
        stems = [stem(w) for w in WORD.findall(body)]
        if set(stems) & {stem(w) for w in self.excluded}:
            return False
        joined = " " + " ".join(stems) + " "
        return all(" " + " ".join(stem(w) for w in p) + " " in joined for p in self.phrases)


def snippet(body: str, stems: list[str], width: int = 260) -> list[list]:
    """The densest passage, as [text, is_match] parts. The browser renders these as text, never HTML."""
    body = re.sub(r"\s+", " ", body).strip()
    wanted = set(stems)
    hits = [(m.start(), m.end(), s) for m in WORD.finditer(body) if (s := stem(m.group())) in wanted]
    if not hits:
        return [[body[:width] + ("…" if len(body) > width else ""), False]]
    best, best_score = 0, -1.0
    for i, (start, _, _) in enumerate(hits[:400]):
        inside = [h for h in hits[i:i + 40] if h[1] <= start + width - 40]
        score = len({h[2] for h in inside}) * 10 + len(inside)
        if score > best_score:
            best, best_score = start, score
    left = max(0, best - 50)
    if left:
        left = body.find(" ", left) + 1
    right = min(len(body), left + width)
    if right < len(body):
        right = max(body.rfind(" ", left, right), left + 1)
    parts, at = [], left
    for start, end, _ in hits:
        if start < left or end > right:
            continue
        if start > at:
            parts.append([body[at:start], False])
        parts.append([body[start:end], True])
        at = end
    if at < right:
        parts.append([body[at:right], False])
    if left:
        parts.insert(0, ["… ", False])
    if right < len(body):
        parts.append([" …", False])
    return parts


def html_text(raw: bytes) -> tuple[str, str]:
    """(title, readable text) of an HTML page."""
    tree = LexborHTMLParser(raw)
    title = tree.css_first("title")
    title_text = title.text(strip=True) if title else ""
    for node in tree.css("script,style,noscript,template,nav,header,footer,svg,title"):
        node.decompose()
    root = tree.css_first("main") or tree.body
    text = root.text(separator=" ") if root else ""
    return title_text, re.sub(r"\s+", " ", text).strip()


# --- PDF ----------------------------------------------------------------------

class BadPDF(Exception):
    pass


def pdf_info(path: Path) -> dict:
    out = subprocess.run(["pdfinfo", "-isodates", str(path)], capture_output=True, text=True,
                         errors="replace", timeout=120)
    if out.returncode:
        message = "It needs a password to open." if "password" in out.stderr.lower() else "The file is damaged or is not a PDF."
        raise BadPDF(message)
    info = dict(line.split(":", 1) for line in out.stdout.splitlines() if ":" in line)
    info = {k.strip(): v.strip() for k, v in info.items()}
    return {"pages": int(info.get("Pages", 0)), "title": info.get("Title", ""),
            "date": info.get("CreationDate", "")[:10], "author": info.get("Author", "")}


def pdf_page_texts(path: Path) -> list[str]:
    out = subprocess.run(["pdftotext", "-enc", "UTF-8", str(path), "-"], capture_output=True, timeout=1800)
    pages = out.stdout.decode("utf-8", "replace").split("\f")
    return pages[:-1] if pages and not pages[-1].strip() else pages


def needs_ocr(text: str) -> bool:
    return len(re.sub(r"\W+", "", text)) < 20


def ocr_page(path: Path, page: int) -> str:
    image = subprocess.run(["pdftoppm", "-r", "200", "-gray", "-f", str(page), "-l", str(page), "-png", str(path)],
                           capture_output=True, timeout=300)
    if image.returncode or not image.stdout:
        return ""
    out = subprocess.run(["tesseract", "stdin", "stdout", "-l", config.OCR_LANG], input=image.stdout,
                         capture_output=True, timeout=300, env={"OMP_THREAD_LIMIT": "1", "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin"})
    return out.stdout.decode("utf-8", "replace")


def pdf_thumb(path: Path, target: Path) -> None:
    subprocess.run(["pdftoppm", "-f", "1", "-l", "1", "-scale-to", "420", "-jpeg", "-singlefile",
                    str(path), str(target.with_suffix(""))], capture_output=True, timeout=120)
