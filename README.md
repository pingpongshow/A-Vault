# A-Vault

A home archive that works without the internet. It holds PDFs, captured websites, ready-made datasets
and maps, and searches all of them from one box.

No datasets are included. An admin adds them when there is space.

## Start it

You need Docker with Compose. It runs on ARM and x86 machines.

```bash
cp .env.example .env
```

Edit `.env` if the library should live on a bigger disk (`DATA_DIR`), then:

```bash
docker compose up -d --build
```

Open `http://<server>:8480` and create the admin account. Do this straight away: whoever opens the page
first becomes the admin.

The images take about 5 GB, mostly the browser that captures websites. To leave that part out:

```bash
docker compose up -d --build app worker kiwix
```

## Add datasets later

**From the app.** Go to **Add content → Datasets**. Install a starter pack, or pick from the full Kiwix list.
Each shows its size before anything downloads. Downloads resume after an interruption, are checked against
their published checksum, and stop before the disk fills.

| Pack | Size on 2026-12-26 | Holds |
|---|---|---|
| Pocket | 3.6 GB | Water, food, first aid, knots, disaster guides, medical encyclopedia, practical Q&A |
| Household | 63 GB | Pocket, plus repair guides, MedlinePlus, gardening and Wikipedia as text |
| Everything | 358 GB | Household with illustrated Wikipedia, plus the Survivor Library |

**From a drive.** Copy `.zim`, `.pdf` or `.pmtiles` files into `import/` inside the data folder. They are moved
into the library within a minute. A folder named after a topic, such as `import/medical/`, sets the topic.
Files that can't be read go to `import/rejected/`.

**Make scanned books searchable.** Archives over 10 GB, such as the Survivor Library, don't have their PDFs
indexed automatically because it can take days. Start it with **Library → Manage → Index PDFs inside**, then
**Read scanned pages** if you want OCR as well.

Delete a dataset with **Library → Manage**. That frees its space and removes it from search.

## Other content

- **Websites:** Add content → Websites. Set how much to save and how often to refresh. A failed refresh keeps
  the old copy. The crawler refuses addresses on your home network unless you allow a host in Settings.
  A running capture can be cancelled but not paused.
- **Maps:** Map → Add a map. Choose a region and see its size before downloading.
- **Emergency cards:** nine cards quote US government pages. **Severe bleeding is empty** because no official
  step-by-step text was found to quote. Fill it from a manual you trust: open the page and choose *Make quick card*.
- **USB copy:** Library → Make a USB copy. The PDFs in it can be searched in any browser, without A-Vault.

## Look after it

| Task | How |
|---|---|
| Update | `docker compose up -d --build` |
| See problems | `docker compose logs app worker crawler kiwix` |
| Forgotten password | `docker compose exec app python -m avault reset-password NAME` |
| Backup | Daily, last 7 kept in `backups/`. Holds accounts, notes, supplies, pins and the search index. Copy the whole data folder to keep the library too |
| Damaged files | Every file is checked against its checksum every 30 days, or now from Settings |

To restore a backup, stop the app and copy the file over the database:

```bash
docker compose stop app worker
```
```bash
docker compose run --rm --no-deps --entrypoint sh app -c 'rm -f /db/avault.db*; cp "$(ls /data/backups/avault-*.db | tail -1)" /db/avault.db; chown "$PUID:$PGID" /db/avault.db'
```
```bash
docker compose up -d
```

## Security

- Built for a home network. Don't expose it to the internet directly. For access from outside, use a VPN or an
  HTTPS reverse proxy, and set `CONTENT_ORIGIN` and `SECURE_COOKIES` in `.env`.
- Archived pages keep their original scripts, so they are served from a second port (8481) that can't use your
  login, and they can't contact the internet. Both ports must be reachable from your devices.
- The app has no access to Docker.
- Guest reading is off by default. Guests never see notes, supplies or map pins.

## Develop

`backend/` is Python (FastAPI, SQLite), `frontend/` is React, `crawler/` wraps Zimit.

```bash
docker build -t avault-test - <<< $'FROM avault-app\nRUN pip install -q pytest'
```
```bash
docker run --rm -v "$PWD/backend:/t:ro" -w /t -e PYTHONPATH=/t:/t/tests --entrypoint python avault-test -m pytest -q -p no:cacheprovider tests
```
```bash
python3 crawler/test_crawler.py
```

## License

GPL-3.0, like python-libzim and Zimit, which it builds on. See `LICENSE`. Datasets, maps and captured websites keep
their own licenses.
