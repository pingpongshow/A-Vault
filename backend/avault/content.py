"""The archived-content address.

Archived pages carry their original scripts. Serving them from a separate origin keeps those
scripts away from the app's pages and API, and the policy below stops them calling out.
"""
import asyncio
import re
import time

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import PlainTextResponse, RedirectResponse, StreamingResponse
from starlette.background import BackgroundTask

from . import auth, config

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
client = httpx.AsyncClient(base_url=config.KIWIX_URL, timeout=httpx.Timeout(60, connect=5))
POLICY = ("default-src 'self' data: blob: 'unsafe-inline' 'unsafe-eval' 'wasm-unsafe-eval'; "
          "form-action 'self'; object-src 'self'")
HOURS = 12
# Tells the reader page which archived page is on screen, so bookmarks and notes point at it.
WHERE = b"<script>try{parent!==window&&parent.postMessage({avault:location.pathname,title:document.title},'*')}catch(e){}</script>"
PASS_ON = {"content-type", "content-length", "content-range", "accept-ranges", "etag", "content-encoding", "location"}


def just_added(path: str) -> bool:
    """Kiwix needs a moment to notice a new archive, so a 404 may only mean "not yet"."""
    listing = config.LIBRARY / "library.xml"
    book = config.LIBRARY / (path.split("/", 1)[0] + ".zim")
    return book.is_file() and listing.exists() and time.time() - listing.stat().st_mtime < 15


@app.get("/_open")
def open_ticket(t: str, next: str):
    if not auth.verify("ticket", t):
        return PlainTextResponse("This link has expired. Go back to A-Vault and open the page again.", 403)
    if not re.match(r"^/content/[^/\\]", next):
        return PlainTextResponse("Not an archive page.", 400)
    response = RedirectResponse(next, 303)
    response.set_cookie(auth.CONTENT_COOKIE, auth.sign("content", HOURS * 3600), max_age=HOURS * 3600,
                        httponly=True, samesite="lax", secure=config.SECURE_COOKIES)
    return response


@app.get("/content/{path:path}")
@app.head("/content/{path:path}")
async def page(path: str, request: Request):
    if not auth.verify("content", request.cookies.get(auth.CONTENT_COOKIE, "")):
        return PlainTextResponse("Open this page from A-Vault.", 403)
    # The raw path keeps the exact escaping archived URLs depend on.
    url = httpx.URL(config.KIWIX_URL).copy_with(
        raw_path=request.scope["raw_path"] + (b"?" + request.scope["query_string"] if request.scope["query_string"] else b""))
    headers = {"accept-encoding": "identity"} | {k: v for k, v in request.headers.items() if k in ("range", "if-none-match", "accept", "accept-language")}
    try:
        for _ in range(8):
            upstream = await client.send(client.build_request(request.method, url, headers=headers), stream=True)
            if upstream.status_code != 404 or not just_added(path):
                break
            await upstream.aclose()
            await asyncio.sleep(1)
    except httpx.HTTPError:
        return PlainTextResponse("The archive reader is starting or has stopped. Try again in a moment.", 502)
    out = {k: v for k, v in upstream.headers.items() if k.lower() in PASS_ON}
    out |= {"Content-Security-Policy": POLICY, "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
            "Cache-Control": "private, max-age=600"}
    if request.method == "GET" and upstream.status_code == 200 and upstream.headers.get("content-type", "").startswith("text/html"):
        out = {k: v for k, v in out.items() if k.lower() not in ("content-length", "content-encoding", "accept-ranges", "etag")}

        async def with_script():
            async for block in upstream.aiter_bytes():
                yield block
            yield WHERE

        return StreamingResponse(with_script(), 200, out, background=BackgroundTask(upstream.aclose))
    return StreamingResponse(upstream.aiter_raw(), upstream.status_code, out,
                             background=BackgroundTask(upstream.aclose))
