"""Paths and environment settings."""
import os
from pathlib import Path

DATA = Path(os.environ.get("AVAULT_DATA", "/data"))
DB_DIR = Path(os.environ.get("AVAULT_DB", "/db"))
STATIC = Path(os.environ.get("AVAULT_STATIC", "/app/static"))
KIWIX_URL = os.environ.get("KIWIX_URL", "http://kiwix:8080").rstrip("/")
CONTENT_PORT = int(os.environ.get("CONTENT_PORT", "8481"))
# Set when a reverse proxy gives archived content its own address.
CONTENT_ORIGIN = os.environ.get("CONTENT_ORIGIN", "").rstrip("/")
OCR_LANG = os.environ.get("OCR_LANG", "eng")
OCR_WORKERS = int(os.environ.get("OCR_WORKERS", "0")) or max(1, (os.cpu_count() or 2) // 2)
SECURE_COOKIES = os.environ.get("SECURE_COOKIES", "").lower() in ("1", "true", "yes")

DB_FILE = DB_DIR / "avault.db"
LIBRARY = DATA / "library"      # ZIM files, plus the library.xml Kiwix reads
PDFS = DATA / "pdfs"
MAPS = DATA / "maps"
THUMBS = DATA / "thumbs"
TMP = DATA / "tmp"
IMPORT = DATA / "import"        # watched folder
CRAWL = DATA / "crawl"          # shared with the crawler container
EXPORTS = DATA / "exports"
BACKUPS = DATA / "backups"
CACHE = DATA / "cache"

FOLDERS = [LIBRARY, PDFS, MAPS, THUMBS, TMP, IMPORT, CRAWL, EXPORTS, BACKUPS, CACHE]

TOPICS = ["water", "food", "medical", "shelter", "power", "comms", "repair",
          "security", "navigation", "farming", "reference"]


def make_folders() -> None:
    DB_DIR.mkdir(parents=True, exist_ok=True)
    for folder in FOLDERS:
        folder.mkdir(parents=True, exist_ok=True)
