#!/usr/bin/env python3
"""
Download U.S. county centroid coordinates from Census Gazetteer files.

Default output:
    us_county_coordinates_2025.csv
"""

from __future__ import annotations

import argparse
import io
import re
import subprocess
from pathlib import Path

import pandas as pd
import requests
from requests.adapters import HTTPAdapter
from requests.exceptions import RequestException
from urllib3.util.retry import Retry


USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/145.0.0.0 Safari/537.36"
)
TIMEOUT = 120


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Download U.S. county coordinates from Census Gazetteer.")
    parser.add_argument("--year", type=int, default=2025, help="Gazetteer release year (default: 2025).")
    parser.add_argument(
        "--output",
        default=None,
        help="Output CSV path. Default: us_county_coordinates_<year>.csv",
    )
    return parser.parse_args()


def build_session() -> requests.Session:
    retry = Retry(
        total=5,
        connect=5,
        read=5,
        backoff_factor=1.0,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset({"GET"}),
        respect_retry_after_header=True,
    )
    adapter = HTTPAdapter(max_retries=retry)
    s = requests.Session()
    s.headers.update({"User-Agent": USER_AGENT})
    s.mount("https://", adapter)
    s.mount("http://", adapter)
    return s


SESSION = build_session()


def http_text(url: str) -> str:
    try:
        r = SESSION.get(url, timeout=TIMEOUT)
        r.raise_for_status()
        return r.text
    except RequestException:
        proc = subprocess.run(
            ["curl", "-L", "--max-time", str(TIMEOUT), "-sS", url],
            check=True,
            capture_output=True,
            text=True,
        )
        return proc.stdout


def discover_county_files(base_url: str, year: int) -> list[str]:
    html = http_text(base_url)
    files = sorted(set(re.findall(rf"{year}_gaz_counties_\d{{2}}\.txt", html, flags=re.I)))
    if not files:
        raise SystemExit(f"Could not find county file links for year {year} at {base_url}")
    return files


def read_county_file(url: str) -> pd.DataFrame:
    text = http_text(url)
    return pd.read_csv(io.StringIO(text), sep="|", dtype=str)


def main() -> int:
    args = parse_args()
    year = args.year
    base = f"https://www2.census.gov/geo/docs/maps-data/data/gazetteer/{year}_Gazetteer/"
    out = Path(args.output or f"us_county_coordinates_{year}.csv")

    files = discover_county_files(base, year)
    parts: list[pd.DataFrame] = []
    for name in files:
        parts.append(read_county_file(base + name))

    df = pd.concat(parts, ignore_index=True)
    df["latitude"] = pd.to_numeric(df["INTPTLAT"], errors="coerce")
    df["longitude"] = pd.to_numeric(df["INTPTLONG"], errors="coerce")

    out_df = df[["USPS", "GEOID", "NAME", "latitude", "longitude"]].copy()
    out_df.columns = ["state", "county_fips", "county_name", "latitude", "longitude"]
    out_df = out_df.dropna(subset=["latitude", "longitude"])
    out_df = out_df.drop_duplicates(subset=["county_fips"]).sort_values(["state", "county_name"], kind="stable")

    out_df.to_csv(out, index=False)
    print(f"[INFO] Files downloaded: {len(files)}")
    print(f"[INFO] County rows written: {len(out_df)}")
    print(f"[INFO] Output: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
