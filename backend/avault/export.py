"""Printable binders and the USB copy."""
import html
import io
import json
from urllib.parse import quote

from pypdf import PdfReader, PdfWriter
from reportlab.lib.pagesizes import LETTER
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

from . import db, library, zims

MAX_PAGES = 500


def _fonts() -> tuple[str, str]:
    base = "/usr/share/fonts/truetype/dejavu/DejaVuSans"
    try:
        pdfmetrics.registerFont(TTFont("Body", base + ".ttf"))
        pdfmetrics.registerFont(TTFont("Head", base + "-Bold.ttf"))
        return "Body", "Head"
    except Exception:
        return "Helvetica", "Helvetica-Bold"


def _text_pages(title: str, body: str, source: str) -> PdfReader:
    font, bold = _fonts()
    head = ParagraphStyle("h", fontName=bold, fontSize=17, leading=22, spaceAfter=4)
    small = ParagraphStyle("s", fontName=font, fontSize=8, leading=11, textColor="#555555", spaceAfter=12)
    para = ParagraphStyle("p", fontName=font, fontSize=10.5, leading=15.5, spaceAfter=8)
    flow = [Paragraph(html.escape(title), head), Paragraph(html.escape(source), small)]
    for block in body.split("\n"):
        # Long unbroken text is split so each paragraph can cross a page.
        for i in range(0, len(block), 3000):
            flow.append(Paragraph(html.escape(block[i:i + 3000]), para))
    flow.append(Spacer(1, 1))
    out = io.BytesIO()
    SimpleDocTemplate(out, pagesize=LETTER, leftMargin=54, rightMargin=54, topMargin=54, bottomMargin=54, title=title).build(flow)
    out.seek(0)
    return PdfReader(out)


def binder(title: str, parts: list[dict], allow_notes: bool) -> bytes:
    """parts: {item_id, path, page, to}. PDF pages are copied exactly; web pages become plain text."""
    writer = PdfWriter()
    contents, sections = [], []
    for part in parts:
        it = db.item(part["item_id"])
        if not it or it["kind"] == "map" or it["kind"] == "note" and not allow_notes:
            continue
        page, path = part.get("page") or 0, part.get("path") or ""
        source = " · ".join(x for x in (it["title"], it["source"], it["source_url"], it["content_date"]) if x)
        if it["kind"] == "note":
            name, reader = it["title"], _text_pages(it["title"], it["meta"].get("body", ""), "Note")
        elif it["kind"] == "card":
            name, reader = it["title"], _text_pages(it["title"], "\n".join(it["meta"].get("steps", [])), source)
        elif page:
            if it["kind"] == "pdf":
                reader = PdfReader(library.item_file(it))
            else:
                reader = PdfReader(io.BytesIO(zims.read(it["filename"], path)[1]))
            last = min(max(part.get("to") or page, page), len(reader.pages))
            name = f"{part.get('title') or it['title']}, page {page}" + (f"–{last}" if last > page else "")
            sections.append((name, [reader.pages[n - 1] for n in range(page, last + 1)]))
            contents.append(name)
            continue
        elif path:
            name, body = zims.article(it["filename"], path)
            reader = _text_pages(name, body, source + " · text only")
        else:
            continue
        sections.append((name, list(reader.pages)))
        contents.append(name)
    if not sections:
        raise library.Rejected("Nothing in this binder can be printed. Choose specific pages.")
    if sum(len(p) for _, p in sections) > MAX_PAGES:
        raise library.Rejected(f"A binder can hold up to {MAX_PAGES} pages.")
    cover = _text_pages(title, "\n".join(f"{n}. {c}" for n, c in enumerate(contents, 1)), "Printed from A-Vault")
    for page in cover.pages:
        writer.add_page(page)
    for name, pages in sections:
        start = len(writer.pages)
        for page in pages:
            writer.add_page(page)
        writer.add_outline_item(name, start)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def usb_pages(items: list[dict]) -> tuple[str, list[tuple[dict, str]]]:
    """A single page that lists and searches the copied PDFs in any browser, with no server."""
    entries, listing, index = [], [], []
    for it in items:
        ext = it["filename"].rsplit(".", 1)[-1]
        inside = f"files/{zims.safe_stem(it['title'])[:60]}-{it['id']}.{ext}"
        entries.append((it, inside))
        listing.append({"t": it["title"], "f": quote(inside), "k": ext, "s": it["source"], "z": it["size"]})
        if ext == "pdf":
            for r in db.rows("SELECT d.page, fts.body FROM docs d JOIN fts ON fts.rowid=d.id WHERE d.item_id=? ORDER BY d.page", (it["id"],)):
                index.append([len(listing) - 1, r["page"], r["body"]])
    data = json.dumps({"files": listing, "pages": index}, ensure_ascii=False).replace("<", "\\u003c")
    return USB_PAGE.replace("/*DATA*/", data), entries


USB_PAGE = """<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>A-Vault copy</title><style>body{font:16px/1.5 system-ui,sans-serif;max-width:46rem;margin:2rem auto;padding:0 1rem;color:#1d211c;background:#f6f6f2}
input{font:inherit;width:100%;padding:.7rem;box-sizing:border-box;border:1px solid #888;border-radius:6px}li{margin:.7rem 0}small{color:#565c53}a{color:#1f5a3a}</style>
<h1>A-Vault copy</h1><p>PDFs open in any browser. ZIM files need the free Kiwix reader, and PMTiles files need A-Vault.</p>
<input id="q" type="search" aria-label="Search the PDFs" placeholder="Search the PDFs"><ol id="hits"></ol><h2>Files</h2><ul id="files"></ul>
<script>const D=/*DATA*/;const $=i=>document.getElementById(i);
const link=(f,page)=>{const a=document.createElement('a');a.href=f.f+(page?'#page='+page:'');a.textContent=f.t+(page?', page '+page:'');return a};
D.files.forEach(f=>{const li=document.createElement('li'),s=document.createElement('small');s.textContent=' '+f.k.toUpperCase()+', '+(f.z/1e6).toFixed(1)+' MB';li.append(link(f),s);$('files').append(li)});
$('q').oninput=()=>{const w=$('q').value.toLowerCase().split(/\\s+/).filter(Boolean);$('hits').replaceChildren();if(!w.length)return;let n=0;
for(const[i,p,b]of D.pages){const l=b.toLowerCase();if(!w.every(x=>l.includes(x)))continue;const li=document.createElement('li'),s=document.createElement('div'),at=Math.max(0,l.indexOf(w[0])-60);
s.textContent=b.slice(at,at+220);li.append(link(D.files[i],p),s);$('hits').append(li);if(++n>=50)break}
if(!n){const li=document.createElement('li');li.textContent='No pages contain all of those words.';$('hits').append(li)}}</script></html>"""
