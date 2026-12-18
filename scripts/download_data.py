"""Download the UCI Online Retail II dataset into data/raw/.

Usage:
    python scripts/download_data.py

Source: https://archive.ics.uci.edu/dataset/502/online+retail+ii
The zip holds one Excel workbook with two sheets (2009-2010 and 2010-2011).
The raw file is git-ignored, so each person downloads their own copy.
"""
from __future__ import annotations

import sys
import urllib.request
import zipfile
from pathlib import Path

URL = "https://archive.ics.uci.edu/static/public/502/online+retail+ii.zip"
RAW_DIR = Path(__file__).resolve().parents[1] / "data" / "raw"


def main() -> int:
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    existing = sorted(RAW_DIR.glob("*.xlsx"))
    if existing:
        print(f"Already present: {existing[0].name} - nothing to do.")
        return 0

    zip_path = RAW_DIR / "online_retail_ii.zip"
    print(f"Downloading {URL}")
    try:
        urllib.request.urlretrieve(URL, zip_path)
    except OSError as exc:
        print(f"Download failed: {exc}", file=sys.stderr)
        print(
            "Download the zip manually from the dataset page above and "
            f"unzip the .xlsx into {RAW_DIR}",
            file=sys.stderr,
        )
        return 1

    with zipfile.ZipFile(zip_path) as zf:
        zf.extractall(RAW_DIR)
    zip_path.unlink()
    print("Done:", ", ".join(p.name for p in sorted(RAW_DIR.glob("*.xlsx"))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
