# Data distribution plan (Google Drive + Docker)

Date: 2027-01-01

## Goal

Let a new user run the app with ready data after `git clone`. The data is too large for Git (about 8 GB). Host it on Google Drive. Provide one command to download, extract, and run on Windows, Linux, and macOS. Also provide a Docker option.

## Archive contents

Zip these paths, keeping paths relative to the project root:

- `nse_stock_prices.sqlite3` (about 6.5 GB)
- `data/rag/chroma/` (about 1.1 GB)
- `data/raw/concalls/` (about 891 MB)
- `reports/nifty500_concalls_progress.json`

Expected zipped size: 7 to 8 GB. Compute SHA256 of the zip and save it in a small text file next to the archive.

## Google Drive hosting

1. Upload the zip to Google Drive.
2. Set sharing to "Anyone with the link".
3. Copy the file ID from the share link.
4. Store the file ID and SHA256 in `config/data_archive.txt` (committed to Git, not the data itself).

## Download script: scripts/download_data.py

Cross-platform (Python only). Steps:

1. Read file ID and SHA256 from `config/data_archive.txt`.
2. Check free disk space (need about 10 GB). Stop if not enough.
3. If `nse_stock_prices.sqlite3` exists, skip download and print "data already present".
4. Download with `gdown` (handles Google Drive virus-scan warning for large files). Use resume support.
5. Verify SHA256. If mismatch, delete the bad file and retry once.
6. Extract the zip into the project root.
7. Print "done" and the next command: `python3 nse_search_app.py`.

Add `gdown` and `tqdm` to `requirements.txt`.

## One-command wrappers

- Linux/macOS: `scripts/get_data.sh` runs `python3 scripts/download_data.py`.
- Windows: `scripts/get_data.bat` runs `python scripts\download_data.py`.

## Docker option

Files to add:

- `Dockerfile`: Python 3.12 base, install requirements, install tesseract for OCR.
- `docker-compose.yml`: two services, `app` and `ollama`. Volumes for data and models.
- `scripts/docker_entrypoint.sh`: if `nse_stock_prices.sqlite3` is missing, run `download_data.py`. Then start news pollers and the web app.

Caveats:

- On macOS, Ollama in Docker runs on CPU only. For speed, run Ollama on the host and set `OLLAMA_HOST=http://host.docker.internal:11434`.
- News pollers use launchd on macOS. In Docker (Linux) use cron or a process manager.
- Data download on first run takes time. Show progress.

## README update

Add a section "Get the data archive" with the one command and the size note. Update `scripts/setup_all.sh` to call `download_data.py` if data is missing (optional, gated by a flag).

## Open items

- Google Drive file ID not yet created.
- SHA256 checksum not yet computed.
- Docker not yet implemented.
- News poller conversion from launchd to Linux process manager not yet done.

## Next step

1. Build the zip and upload to Google Drive.
2. Create `scripts/download_data.py`.
3. Add Docker files.
4. Update README.
