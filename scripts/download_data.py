#!/usr/bin/env python3
"""Download and extract the money_purse data archive from Google Drive.

Cross-platform: works on Windows, Linux, and macOS.
Reads file ID and SHA256 from config/data_archive.txt.

Usage:
    python3 scripts/download_data.py
    python3 scripts/download_data.py --force   # re-download even if data exists
"""

import argparse
import hashlib
import os
import shutil
import sys
import zipfile
from pathlib import Path

CONFIG_PATH = Path(__file__).resolve().parent.parent / "config" / "data_archive.txt"
PROJECT_ROOT = Path(__file__).resolve().parent.parent

REQUIRED_FILES = ["nse_stock_prices.sqlite3"]


def read_config():
    """Read FILE_ID, SHA256, ARCHIVE_NAME from config file."""
    config = {}
    if not CONFIG_PATH.exists():
        print(f"ERROR: config file not found: {CONFIG_PATH}")
        sys.exit(1)
    for line in CONFIG_PATH.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" in line:
            key, val = line.split("=", 1)
            config[key.strip()] = val.strip()
    return config


def check_disk_space(min_gb):
    """Check free disk space. Return True if enough."""
    total, used, free = shutil.disk_usage(PROJECT_ROOT)
    free_gb = free / (1024 ** 3)
    if free_gb < min_gb:
        print(f"ERROR: not enough disk space. Need {min_gb} GB, have {free_gb:.1f} GB.")
        return False
    print(f"Disk space OK: {free_gb:.1f} GB free (need {min_gb} GB).")
    return True


def data_exists():
    """Check if required data files already present."""
    return all((PROJECT_ROOT / f).exists() for f in REQUIRED_FILES)


def sha256_file(path):
    """Compute SHA256 of a file."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(8192 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def download_with_gdown(file_id, dest):
    """Download a Google Drive file using gdown with resume support."""
    try:
        import gdown
    except ImportError:
        print("ERROR: gdown is not installed. Run: pip install gdown")
        sys.exit(1)

    url = f"https://drive.google.com/uc?id={file_id}"
    print(f"Downloading from Google Drive (file ID: {file_id})...")
    print("This may take a while for large files. Progress will be shown.")
    try:
        gdown.download(url, str(dest), quiet=False, resume=True)
    except Exception as e:
        print(f"Download failed: {e}")
        return False
    return dest.exists()


def extract_zip(zip_path, dest_dir):
    """Extract zip into dest_dir."""
    print(f"Extracting {zip_path.name} into {dest_dir}...")
    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            members = zf.namelist()
            total = len(members)
            for i, member in enumerate(members, 1):
                zf.extract(member, dest_dir)
                if i % 100 == 0 or i == total:
                    print(f"  Extracted {i}/{total} files...", end="\r")
        print()
        print("Extraction complete.")
        return True
    except Exception as e:
        print(f"Extraction failed: {e}")
        return False


def main():
    parser = argparse.ArgumentParser(description="Download money_purse data archive")
    parser.add_argument("--force", action="store_true", help="Re-download even if data exists")
    args = parser.parse_args()

    config = read_config()
    file_id = config.get("FILE_ID", "")
    expected_sha = config.get("SHA256", "")
    archive_name = config.get("ARCHIVE_NAME", "money_purse_data.zip")
    min_free_gb = float(config.get("MIN_FREE_GB", "10"))

    if file_id == "PLACEHOLDER" or not file_id:
        print("ERROR: FILE_ID is not set in config/data_archive.txt.")
        print("Upload the archive to Google Drive first, then set the file ID.")
        sys.exit(1)

    if not args.force and data_exists():
        print("Data already present (nse_stock_prices.sqlite3 found). Skipping download.")
        print("Use --force to re-download.")
        return

    if not check_disk_space(min_free_gb):
        sys.exit(1)

    zip_path = PROJECT_ROOT / archive_name

    # Download
    if not download_with_gdown(file_id, zip_path):
        print("ERROR: download failed.")
        sys.exit(1)

    # Verify SHA256
    if expected_sha and expected_sha != "PLACEHOLDER":
        print("Verifying SHA256...")
        actual_sha = sha256_file(zip_path)
        if actual_sha != expected_sha:
            print(f"SHA256 mismatch! Expected: {expected_sha}")
            print(f"  Got:       {actual_sha}")
            print("Deleting bad file and retrying once...")
            zip_path.unlink(missing_ok=True)
            if not download_with_gdown(file_id, zip_path):
                print("ERROR: retry download failed.")
                sys.exit(1)
            actual_sha = sha256_file(zip_path)
            if actual_sha != expected_sha:
                print(f"SHA256 still mismatched after retry. Aborting.")
                sys.exit(1)
        print("SHA256 verified.")

    # Extract
    if not extract_zip(zip_path, PROJECT_ROOT):
        sys.exit(1)

    # Clean up zip (optional, keep for re-extract)
    print(f"Archive kept at: {zip_path}")

    print()
    print("Done! Data is ready.")
    print("Next step: python3 nse_search_app.py")


if __name__ == "__main__":
    main()
