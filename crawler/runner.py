"""Runs Zimit for each request the worker leaves in the crawl folder.

It has no database, no Docker socket and no route to the other containers. Everything it is told
arrives in request.json, and everything it reports goes in status.json.
"""
import asyncio
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

import proxy

ROOT = Path(os.environ.get("CRAWL_DIR", "/crawl"))
WORKERS = os.environ.get("CRAWL_WORKERS", "2")
AGENT = "A-Vault (personal offline archive)"


def report(box: Path, state: str, progress: float = 0, detail: str = "", **more) -> None:
    temp = box / "status.tmp"
    temp.write_text(json.dumps({"state": state, "progress": round(progress, 4), "detail": detail, **more}))
    temp.chmod(0o644)
    temp.replace(box / "status.json")


def failed(error: str) -> dict:
    return {"state": "failed", "error": error}


def tree(pid: int) -> list[int]:
    """The process and everything under it."""
    children: dict[int, list[int]] = {}
    for p in Path("/proc").iterdir():
        if p.name.isdigit():
            try:
                parent = int((p / "stat").read_text().rsplit(")", 1)[1].split()[1])
                children.setdefault(parent, []).append(int(p.name))
            except (OSError, IndexError, ValueError):
                pass
    found, queue = [], [pid]
    while queue:
        now = queue.pop()
        found.append(now)
        queue += children.get(now, [])
    return found


def signal_tree(pid: int, sig: int) -> None:
    for p in tree(pid):
        try:
            os.kill(p, sig)
        except ProcessLookupError:
            pass


def read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def explain(log: str, url: str) -> str:
    if "X-AVault-Blocked" in log or "blocked private" in log:
        return "That address is on a private network. An admin can allow it under Settings."
    for pattern, message in (
            (r"ERR_NAME_NOT_RESOLVED|Name or service not known|\b502\b", "The site could not be reached. Check the address and the internet connection."),
            (r"\b(401|403)\b", "The site refused the crawler. It may need a login or block automated visits."),
            (r"\b404\b", "The site says that page does not exist."),
            (r"\b429\b", "The site is limiting visits. Try again later with fewer pages."),
            (r"No space left", "The disk is full.")):
        if re.search(pattern, log):
            return message
    return "The site could not be captured. The crawler log has the details: docker compose logs crawler"


def blocked(url: str) -> bool:
    host, port = urlsplit(url).hostname, urlsplit(url).port or 443
    if host.lower() in proxy.allowed_hosts:
        return False
    try:
        return not any(proxy.is_public(i[4][0]) for i in socket.getaddrinfo(host, port))
    except OSError:
        return False


def reset_display() -> None:
    """Zimit expects a fresh container each time. Clear what the last capture left running."""
    keep = {1, os.getpid()}
    for p in Path("/proc").iterdir():
        if p.name.isdigit() and int(p.name) not in keep:
            try:
                name = (p / "comm").read_text().strip().lower()
                if name.startswith(("xvfb", "chrome", "google-chrome", "redis-server", "zimit", "node", "crawl")):
                    os.kill(int(p.name), signal.SIGKILL)
            except (OSError, ProcessLookupError):
                pass
    for lock in [*Path("/tmp").glob(".X*-lock"), *Path("/tmp/.X11-unix").glob("X*")]:
        lock.unlink(missing_ok=True)


def run(box: Path) -> dict:
    """Capture one site. Returns the final status, for main() to publish once the files are handed over."""
    ask = read_json(box / "request.json")
    out = box / "out"
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir()
    proxy.allowed_hosts = set(ask.get("allow_hosts", []))
    report(box, "running", 0, "Starting the browser")
    if blocked(ask["url"]):
        return failed("That address is on a private network. An admin can allow it under Settings.")
    host = urlsplit(ask["url"]).hostname
    title = (ask.get("title") or host)[:30]
    command = ["zimit", "--seeds", ask["url"], "--name", re.sub(r"[^a-z0-9.-]", "_", host.lower()), "--title", title,
               "--description", f"Captured from {host}"[:80], "--zim-lang", "eng", "--output", str(out),
               "--scopeType", ask["scope"], "--pageLimit", str(ask["max_pages"]),
               "--sizeSoftLimit", str(ask["max_mb"] * 1_000_000), "--timeSoftLimit", str(ask["max_minutes"] * 60),
               "--workers", WORKERS, "--userAgentSuffix", AGENT, "--proxyServer", f"http://127.0.0.1:{proxy.PORT}",
               "--statsFilename", "crawl.json", "--warc2zim-progress-file", "zim.json", "--zimit-progress-file", "all.json"]
    if ask["scope"] == "page":
        command += ["--depth", "0"]
    log_file = box / "log.txt"
    env = {**os.environ, "HTTP_PROXY": f"http://127.0.0.1:{proxy.PORT}", "HTTPS_PROXY": f"http://127.0.0.1:{proxy.PORT}",
           "http_proxy": f"http://127.0.0.1:{proxy.PORT}", "https_proxy": f"http://127.0.0.1:{proxy.PORT}",
           "NO_PROXY": "localhost,127.0.0.1", "no_proxy": "localhost,127.0.0.1"}
    with log_file.open("wb") as log:
        process = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT, env=env, start_new_session=True)
    pages = 0
    while process.poll() is None:
        want = (box / "control").read_text().strip() if (box / "control").exists() else ("" if box.exists() else "cancel")
        if want == "cancel":
            signal_tree(process.pid, signal.SIGKILL)
            process.wait()
            return failed("Cancelled.")
        crawl, zim = read_json(out / "crawl.json"), read_json(out / "zim.json")
        pages = crawl.get("crawled", pages)
        known = min(crawl.get("total", 0) or 0, ask["max_pages"]) or 1
        if zim.get("written"):
            report(box, "running", 0.9 + 0.1 * zim["written"] / max(1, zim.get("total", 1)), f"{pages} pages captured, packing the archive", pages=pages)
        else:
            report(box, "running", 0.9 * min(1, pages / known), f"{pages} of {known} known pages captured" if pages else "Opening the site", pages=pages)
        time.sleep(1)
    log = log_file.read_text(errors="replace")
    print(log[-6000:], flush=True)
    made = sorted(out.glob("*.zim"))
    if process.returncode or not made:
        return failed(explain(log[-20000:], ask["url"]))
    made[0].chmod(0o644)
    made[0].replace(box / "site.zim")
    pages = read_json(out / "crawl.json").get("crawled", pages)
    shutil.rmtree(out, ignore_errors=True)
    log_file.unlink(missing_ok=True)
    return {"state": "done", "progress": 1, "detail": "Captured", "file": "site.zim", "pages": pages}


def main() -> None:
    threading.Thread(target=lambda: asyncio.run(proxy.serve()), daemon=True).start()
    print("crawler ready", flush=True)
    while True:
        Path("/tmp/alive").touch()
        for box in sorted(ROOT.glob("job-*"), key=lambda p: int(p.name.split("-")[1])):
            request = box / "request.json"
            if request.exists() and read_json(box / "status.json").get("state") not in ("done", "failed"):
                reset_display()
                try:
                    end = run(box)
                except FileNotFoundError:
                    end = failed("Cancelled.")  # the job was cancelled and its folder removed
                except Exception as e:
                    print(f"crawl failed: {e!r}", flush=True)
                    end = failed(f"The crawler hit a problem: {e}")
                if not box.exists():
                    continue
                # Files here belong to root. Hand them over before saying it is finished,
                # because the worker deletes the folder as soon as it hears.
                owner = box.stat()
                for p in box.rglob("*"):
                    os.chown(p, owner.st_uid, owner.st_gid, follow_symlinks=False)
                report(box, **end)
                os.chown(box / "status.json", owner.st_uid, owner.st_gid)
        time.sleep(2)


if __name__ == "__main__":
    main()
