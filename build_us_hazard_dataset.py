#!/usr/bin/env python3
"""
Build a collated U.S. infrastructure / hazard dataset with these categories:
- nuclear plants
- coal plants
- refineries
- chemical plants
- LNG terminals
- Superfund sites
- major mining sites

Output columns:
    name, unit, category, lat, lon, state, source, link

Notes
-----
This script intentionally pulls from public, authoritative source pages and uses
small bits of scraping to discover the current download links, because several of
these agencies rotate file names over time.

It is written to be auditable rather than clever:
- each category has its own loader
- each row gets a source label and a link back to the source page / dataset
- the code preserves only the columns needed for the collated CSV

Dependencies:
    pip install pandas requests openpyxl beautifulsoup4 pyarrow

Optional:
    pip install geopandas pyogrio
If geopandas/pyogrio are unavailable, the script still works for tabular sources
and will skip shapefile/geojson sources that require them.
"""

from __future__ import annotations

import io
import re
import argparse
import subprocess
import shutil
import sys
import time
import tempfile
import zipfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Iterable, Optional
from urllib.parse import urljoin, urlparse

import pandas as pd
import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from requests.exceptions import RequestException
from urllib3.util.retry import Retry


USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/145.0.0.0 Safari/537.36"
)
HEADERS = {"User-Agent": USER_AGENT}
EIA_HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}
TIMEOUT = 60
RETRY_TOTAL = 5

OUTPUT_CSV = "us_hazard_sites.csv"
WORKDIR = Path("downloads")
WORKDIR.mkdir(exist_ok=True)

STATE_NAME_TO_ABBR = {
    "ALABAMA": "AL",
    "ALASKA": "AK",
    "ARIZONA": "AZ",
    "ARKANSAS": "AR",
    "CALIFORNIA": "CA",
    "COLORADO": "CO",
    "CONNECTICUT": "CT",
    "DELAWARE": "DE",
    "DISTRICT OF COLUMBIA": "DC",
    "FLORIDA": "FL",
    "GEORGIA": "GA",
    "HAWAII": "HI",
    "IDAHO": "ID",
    "ILLINOIS": "IL",
    "INDIANA": "IN",
    "IOWA": "IA",
    "KANSAS": "KS",
    "KENTUCKY": "KY",
    "LOUISIANA": "LA",
    "MAINE": "ME",
    "MARYLAND": "MD",
    "MASSACHUSETTS": "MA",
    "MICHIGAN": "MI",
    "MINNESOTA": "MN",
    "MISSISSIPPI": "MS",
    "MISSOURI": "MO",
    "MONTANA": "MT",
    "NEBRASKA": "NE",
    "NEVADA": "NV",
    "NEW HAMPSHIRE": "NH",
    "NEW JERSEY": "NJ",
    "NEW MEXICO": "NM",
    "NEW YORK": "NY",
    "NORTH CAROLINA": "NC",
    "NORTH DAKOTA": "ND",
    "OHIO": "OH",
    "OKLAHOMA": "OK",
    "OREGON": "OR",
    "PENNSYLVANIA": "PA",
    "RHODE ISLAND": "RI",
    "SOUTH CAROLINA": "SC",
    "SOUTH DAKOTA": "SD",
    "TENNESSEE": "TN",
    "TEXAS": "TX",
    "UTAH": "UT",
    "VERMONT": "VT",
    "VIRGINIA": "VA",
    "WASHINGTON": "WA",
    "WEST VIRGINIA": "WV",
    "WISCONSIN": "WI",
    "WYOMING": "WY",
    "PUERTO RICO": "PR",
}

# Source landing pages
EIA_860_PAGE = "https://www.eia.gov/electricity/data/eia860/"
EPA_FRS_PAGE = "https://www.epa.gov/frs/geospatial-data-download-service"
EPA_FRS_COMBINED_PAGE = "https://www.epa.gov/frs/epa-state-combined-csv-download-files"
EPA_SUPERFUND_PAGE = "https://www.epa.gov/superfund/superfund-data-and-reports"
USMIN_PAGE = "https://www.usgs.gov/centers/gggsc/science/usmin-mineral-deposit-database"
USMIN_DATA_PAGE = "https://mrdata.usgs.gov/usmin/"

# ArcGIS item IDs surfaced from public item pages / search results.
REFINERY_ITEM_ID = "bca9cc67d6664282900d7d31014a2bfe"  # Petroleum Refineries (EIA)
LNG_ITEM_ID = "7be303aaed0f47e19ca71e177786cbe9"  # LNG Import/Export Terminals
REFINERY_ARCGIS_LINK = "https://www.arcgis.com/home/item.html?id=bca9cc67d6664282900d7d31014a2bfe"


@dataclass
class SourceInfo:
    category: str
    source: str
    link: str


class DownloadError(RuntimeError):
    pass


def normalize_state_value(value: object) -> str:
    if value is None or pd.isna(value):
        return ""
    s = str(value).strip().upper()
    if not s:
        return ""
    if re.fullmatch(r"[A-Z]{2}", s):
        return s
    return STATE_NAME_TO_ABBR.get(s, "")


def build_http_session() -> requests.Session:
    retry = Retry(
        total=RETRY_TOTAL,
        connect=RETRY_TOTAL,
        read=RETRY_TOTAL,
        backoff_factor=1.0,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset({"GET"}),
        respect_retry_after_header=True,
    )
    adapter = HTTPAdapter(max_retries=retry)
    session = requests.Session()
    session.headers.update(HEADERS)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


SESSION = build_http_session()


def _is_eia_url(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return host.endswith("eia.gov")


def _curl_fallback_allowed(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return host.endswith("epa.gov") or host.endswith("ordsext.epa.gov") or host.endswith("eia.gov")


def _curl_get_response(url: str) -> requests.Response:
    with tempfile.NamedTemporaryFile(delete=False) as body_tmp, tempfile.NamedTemporaryFile(delete=False) as hdr_tmp:
        body_path = body_tmp.name
        hdr_path = hdr_tmp.name
    cmd = [
        "curl",
        "-L",
        "--max-time",
        str(TIMEOUT),
        "--retry",
        "4",
        "--retry-all-errors",
        "--retry-delay",
        "2",
        "-sS",
        "-D",
        hdr_path,
        "-o",
        body_path,
        "-H",
        f"User-Agent: {USER_AGENT}",
    ]
    if _is_eia_url(url):
        cmd.extend(["-H", f"Accept: {EIA_HEADERS['Accept']}", "-H", f"Accept-Language: {EIA_HEADERS['Accept-Language']}"])
    cmd.append(url)
    subprocess.run(cmd, check=True)
    with open(body_path, "rb") as f:
        body = f.read()
    with open(hdr_path, "r", encoding="utf-8", errors="ignore") as f:
        hdr_text = f.read()
    status_code = 200
    for line in reversed(hdr_text.splitlines()):
        m = re.match(r"^HTTP/\d+(?:\.\d+)?\s+(\d{3})\b", line.strip(), re.I)
        if m:
            status_code = int(m.group(1))
            break
    Path(body_path).unlink(missing_ok=True)
    Path(hdr_path).unlink(missing_ok=True)
    resp = requests.Response()
    resp.status_code = status_code
    resp.url = url
    resp._content = body
    resp.headers["Content-Type"] = ""
    resp.raise_for_status()
    return resp


def http_get(url: str, *, stream: bool = False) -> requests.Response:
    is_eia = _is_eia_url(url)
    req_headers = EIA_HEADERS if is_eia else None
    try:
        attempts = 5 if is_eia else 1
        for i in range(attempts):
            r = SESSION.get(url, timeout=TIMEOUT, stream=stream, headers=req_headers)
            if is_eia and r.status_code == 503 and i < attempts - 1:
                time.sleep(min(2**i, 12))
                continue
            r.raise_for_status()
            return r
    except RequestException:
        if not _curl_fallback_allowed(url):
            raise
        # Fallback for environments where DNS/network policy blocks requests
        # but allows shell curl to the same EPA endpoints.
        return _curl_get_response(url)


def fetch_text(url: str) -> str:
    return http_get(url).text


def fetch_bytes(url: str) -> bytes:
    return http_get(url).content


def save_url(url: str, dest: Path) -> Path:
    r = http_get(url, stream=True)
    with dest.open("wb") as f:
        for chunk in r.iter_content(chunk_size=1024 * 1024):
            if chunk:
                f.write(chunk)
    return dest


def local_name_from_url(url: str) -> str:
    parsed = urlparse(url)
    name = Path(parsed.path).name.strip()
    return name or "downloaded_file"


def find_links(page_url: str, patterns: Iterable[str], *, first: bool = True) -> str | list[str]:
    html = fetch_text(page_url)
    soup = BeautifulSoup(html, "html.parser")
    hrefs: list[str] = []
    compiled = [re.compile(p, re.I) for p in patterns]

    for a in soup.find_all("a", href=True):
        href = urljoin(page_url, a["href"])
        text = (a.get_text(" ", strip=True) or "") + " " + href
        if any(rx.search(text) for rx in compiled):
            hrefs.append(href)

    hrefs = list(dict.fromkeys(hrefs))
    if not hrefs:
        raise DownloadError(f"No matching link found on {page_url} for patterns={patterns!r}")
    return hrefs[0] if first else hrefs


def discover_latest_eia860_zip() -> str:
    # The page usually exposes a zip/xls bundle for the latest EIA-860 release.
    links = find_links(
        EIA_860_PAGE,
        patterns=[r"\.zip$", r"eia[-_ ]?860", r"xls"],
        first=False,
    )
    # Prefer zip files over single spreadsheets.
    zips = [u for u in links if u.lower().endswith(".zip")]
    if zips:
        return zips[0]
    return links[0]


def ensure_eia860_zip() -> Path:
    canonical = WORKDIR / "eia860_latest.zip"
    if canonical.exists() and zipfile.is_zipfile(canonical):
        return canonical

    cached_candidates = sorted(
        [p for p in WORKDIR.glob("*.zip") if re.search(r"eia[-_ ]?860", p.name, re.I)],
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    for candidate in cached_candidates:
        if zipfile.is_zipfile(candidate):
            if candidate != canonical:
                shutil.copy2(candidate, canonical)
            return canonical

    url = discover_latest_eia860_zip()
    tmp = canonical.with_suffix(".zip.tmp")
    save_url(url, tmp)
    tmp.replace(canonical)
    if not zipfile.is_zipfile(canonical):
        raise DownloadError(f"Downloaded EIA file is not a valid zip: {canonical}")
    stamp = datetime.utcnow().strftime("%Y%m%dT%H%M%SZ")
    backup = WORKDIR / f"eia860_{stamp}.zip"
    shutil.copy2(canonical, backup)
    return canonical


def read_excel_from_zip(
    zip_bytes: bytes,
    filename_pattern: str,
    sheet_name: int | str | None = 0,
    **kwargs,
) -> pd.DataFrame:
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        names = zf.namelist()
        match = next((n for n in names if re.search(filename_pattern, Path(n).name, re.I)), None)
        if match is None:
            raise DownloadError(f"Could not find file matching {filename_pattern!r} in zip: {names[:10]}")
        with zf.open(match) as f:
            data = pd.read_excel(f, sheet_name=sheet_name, engine="openpyxl", **kwargs)
            # pandas returns a dict when sheet_name=None; normalize to one DataFrame.
            if isinstance(data, dict):
                if not data:
                    raise DownloadError(f"No sheets found in workbook {Path(match).name}.")
                return next(iter(data.values()))
            return data


def normalize_columns(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df.columns = [str(c).strip() for c in df.columns]
    return df


def pick_first_existing(df: pd.DataFrame, candidates: list[str]) -> str:
    existing = {c.lower(): c for c in df.columns}
    for candidate in candidates:
        if candidate.lower() in existing:
            return existing[candidate.lower()]
    raise KeyError(f"None of the candidate columns exist: {candidates!r}\nAvailable: {list(df.columns)}")


def promote_header_row(raw: pd.DataFrame, *, max_scan_rows: int = 80) -> pd.DataFrame:
    def _norm(v: object) -> str:
        s = "" if v is None or pd.isna(v) else str(v)
        s = re.sub(r"\s+", " ", s).strip().lower()
        return s.replace("*", "")

    scan_rows = min(max_scan_rows, len(raw))
    header_idx: int | None = None
    for i in range(scan_rows):
        labels = [_norm(v) for v in raw.iloc[i].tolist()]
        has_plant_code = any(x == "plant code" for x in labels)
        has_name = any("plant name" in x for x in labels)
        has_state = any(x in {"state", "plant state"} for x in labels)
        has_lat = any("latitude" in x for x in labels)
        has_lon = any("longitude" in x for x in labels)
        has_generator_id = any("generator id" in x for x in labels)
        has_tech_or_energy = any(("technology" in x) or ("energy source" in x) for x in labels)

        plant_signature = has_name and has_state and has_lat and has_lon
        generator_signature = has_plant_code and has_name and (has_generator_id or has_tech_or_energy)
        if plant_signature or generator_signature:
            header_idx = i
            break

    if header_idx is None:
        raise DownloadError("Could not locate the header row in EIA plant workbook.")

    header_vals = []
    for j, v in enumerate(raw.iloc[header_idx].tolist()):
        if v is None or pd.isna(v):
            header_vals.append(f"Unnamed: {j}")
        else:
            header_vals.append(str(v).strip())

    out = raw.iloc[header_idx + 1 :].copy()
    out.columns = header_vals
    return out


def build_eia_plants() -> pd.DataFrame:
    local_zip = ensure_eia860_zip()
    zip_bytes = local_zip.read_bytes()

    # Plant workbook contains coordinates/state/name; fuel info now lives in generator workbook.
    raw_plants = read_excel_from_zip(zip_bytes, filename_pattern=r"plant.*\.(xls|xlsx)$", header=None)
    plants = normalize_columns(promote_header_row(raw_plants))

    plant_code_col = pick_first_existing(plants, ["Plant Code", "Plant ID", "Plant Id"])
    name_col = pick_first_existing(plants, ["Plant Name", "Plant Name\n", "Plant Name *"])
    state_col = pick_first_existing(plants, ["State", "Plant State"])
    lat_col = pick_first_existing(plants, ["Latitude", "Plant Latitude"])
    lon_col = pick_first_existing(plants, ["Longitude", "Plant Longitude"])

    raw_gens = read_excel_from_zip(zip_bytes, filename_pattern=r"generator.*\.(xls|xlsx)$", header=None)
    gens = normalize_columns(promote_header_row(raw_gens))
    gen_plant_code_col = pick_first_existing(gens, ["Plant Code", "Plant ID", "Plant Id"])
    energy_cols = [c for c in gens.columns if re.fullmatch(r"Energy Source \d+", c, flags=re.I)]
    if not energy_cols:
        energy_cols = [pick_first_existing(gens, ["AER Fuel Type Code", "Energy Source", "Energy Source 1"])]

    gen_fuels = gens[[gen_plant_code_col] + energy_cols].copy()
    gen_fuels[gen_plant_code_col] = pd.to_numeric(gen_fuels[gen_plant_code_col], errors="coerce")
    long = gen_fuels.melt(
        id_vars=[gen_plant_code_col],
        value_vars=energy_cols,
        value_name="fuel",
    )
    long["fuel"] = long["fuel"].astype(str).str.strip().str.upper()
    long = long[long["fuel"].notna() & (long["fuel"] != "") & (long["fuel"] != "NAN")]

    plants_min = plants[[plant_code_col, name_col, state_col, lat_col, lon_col]].copy()
    plants_min.columns = ["plant_code", "name", "state", "lat", "lon"]
    plants_min["plant_code"] = pd.to_numeric(plants_min["plant_code"], errors="coerce")
    plants_min = plants_min.dropna(subset=["plant_code", "lat", "lon", "name"])

    long = long.rename(columns={gen_plant_code_col: "plant_code"})
    merged = plants_min.merge(long[["plant_code", "fuel"]], on="plant_code", how="inner")

    def _mk(df: pd.DataFrame, fuel_values: set[str], category: str) -> pd.DataFrame:
        x = df[df["fuel"].isin(fuel_values)].copy()
        x = x.drop_duplicates(subset=["plant_code"])
        x["unit"] = ""
        x["category"] = category
        x["source"] = "EIA-860"
        x["link"] = EIA_860_PAGE
        return x[["name", "unit", "category", "lat", "lon", "state", "source", "link"]]

    nuclear = _mk(merged, {"NUC", "NUCLEAR"}, "nuclear")
    coal = _mk(merged, {"COL", "WC", "BIT", "SUB", "LIG", "ANT", "SC", "RC", "SGC", "COAL"}, "coal")
    return pd.concat([nuclear, coal], ignore_index=True)


def discover_frs_zip() -> str:
    # EPA now publishes the detailed CSV bundle on a dedicated "combined" page.
    links = find_links(
        EPA_FRS_COMBINED_PAGE,
        patterns=[r"national_combined\.zip", r"state_combined_.*\.zip", r"\.zip$"],
        first=False,
    )
    national = [u for u in links if re.search(r"national_combined\.zip$", u, re.I)]
    if national:
        return national[0]
    zips = [u for u in links if u.lower().endswith(".zip")]
    if zips:
        return zips[0]
    raise DownloadError("Could not identify FRS combined CSV zip download.")


def read_csv_from_zip(zip_source: bytes | str | Path, filename_pattern: str, **kwargs) -> pd.DataFrame:
    if isinstance(zip_source, (str, Path)):
        zf = zipfile.ZipFile(str(zip_source))
    else:
        zf = zipfile.ZipFile(io.BytesIO(zip_source))

    with zf:
        names = zf.namelist()
        match = next((n for n in names if re.search(filename_pattern, Path(n).name, re.I)), None)
        if match is None:
            raise DownloadError(f"Could not find CSV matching {filename_pattern!r} in zip.")
        with zf.open(match) as f:
            return pd.read_csv(f, low_memory=False, **kwargs)


def ensure_frs_zip() -> Path:
    local_zip = WORKDIR / "national_combined.zip"
    if not local_zip.exists():
        zip_url = discover_frs_zip()
        local_zip = WORKDIR / local_name_from_url(zip_url)
        if not local_zip.exists():
            save_url(zip_url, local_zip)
    return local_zip


def build_frs_naics_category(naics_prefix: str, category: str, *, source: str, link: str) -> pd.DataFrame:
    local_zip = ensure_frs_zip()
    with zipfile.ZipFile(local_zip) as zf:
        names = zf.namelist()
        fac_member = next(
            (n for n in names if re.search(r"(FRS_?FACILIT.*|.*_FACILITY_FILE)\.csv$", Path(n).name, re.I)),
            None,
        )
        naics_member = next(
            (n for n in names if re.search(r"(FRS_?NAICS.*|.*_NAICS_FILE)\.csv$", Path(n).name, re.I)),
            None,
        )
        if fac_member is None or naics_member is None:
            raise DownloadError("Could not find FRS facility/NAICS CSV members in combined zip.")

        with zf.open(naics_member) as f:
            naics_header = normalize_columns(pd.read_csv(f, nrows=0))

        naics_reg = pick_first_existing(naics_header, ["REGISTRY_ID", "Registry_ID"])
        naics_code = pick_first_existing(naics_header, ["NAICS_CODE", "Naics_Code"])
        naics_primary = None
        for c in ["PRIMARY_IND", "PRIMARY_INDICATOR_FLAG", "Primary_Ind"]:
            if c in naics_header.columns:
                naics_primary = c
                break

        matched_registry_ids: set[str] = set()
        naics_usecols = [naics_reg, naics_code] + ([naics_primary] if naics_primary else [])
        with zf.open(naics_member) as f:
            for chunk in pd.read_csv(
                f,
                usecols=naics_usecols,
                dtype=str,
                low_memory=True,
                chunksize=250_000,
            ):
                chunk = normalize_columns(chunk)
                chunk = chunk.rename(columns={naics_reg: "registry_id", naics_code: "naics_code"})
                chunk["registry_id"] = chunk["registry_id"].astype(str).str.strip()
                chunk["naics_code"] = chunk["naics_code"].astype(str).str.extract(r"(\d{2,6})", expand=False)
                if naics_primary and naics_primary in chunk.columns:
                    primary = chunk[naics_primary].astype(str).str.upper()
                    chunk = chunk[(primary.isin(["Y", "YES", "1", "TRUE"])) | chunk[naics_primary].isna()]
                matched_ids = chunk.loc[chunk["naics_code"].str.startswith(naics_prefix, na=False), "registry_id"]
                matched_registry_ids.update(x for x in matched_ids if x)

        if not matched_registry_ids:
            return pd.DataFrame(columns=["name", "unit", "category", "lat", "lon", "state", "source", "link"])

        with zf.open(fac_member) as f:
            fac_header = normalize_columns(pd.read_csv(f, nrows=0))

        fac_reg = pick_first_existing(fac_header, ["REGISTRY_ID", "Registry_ID"])
        fac_name = pick_first_existing(fac_header, ["PRIMARY_NAME", "Primary_name", "PGM_SYS_ACRNM", "FACILITY_NAME"])
        fac_state = pick_first_existing(fac_header, ["STATE_CODE", "State_Code", "STATE_ABBR"])
        fac_lat = pick_first_existing(fac_header, ["LATITUDE83", "Latitude83", "LATITUDE"])
        fac_lon = pick_first_existing(fac_header, ["LONGITUDE83", "Longitude83", "LONGITUDE"])

        fac_usecols = [fac_reg, fac_name, fac_state, fac_lat, fac_lon]
        facility_hits: list[pd.DataFrame] = []
        with zf.open(fac_member) as f:
            for chunk in pd.read_csv(
                f,
                usecols=fac_usecols,
                dtype=str,
                low_memory=True,
                chunksize=250_000,
            ):
                chunk = normalize_columns(chunk)
                chunk = chunk.rename(
                    columns={
                        fac_reg: "registry_id",
                        fac_name: "name",
                        fac_state: "state",
                        fac_lat: "lat",
                        fac_lon: "lon",
                    }
                )
                chunk["registry_id"] = chunk["registry_id"].astype(str).str.strip()
                chunk = chunk[chunk["registry_id"].isin(matched_registry_ids)]
                if chunk.empty:
                    continue
                chunk["lat"] = pd.to_numeric(chunk["lat"], errors="coerce")
                chunk["lon"] = pd.to_numeric(chunk["lon"], errors="coerce")
                chunk = chunk.dropna(subset=["lat", "lon", "name"])
                if not chunk.empty:
                    facility_hits.append(chunk[["name", "lat", "lon", "state"]].copy())

    if not facility_hits:
        return pd.DataFrame(columns=["name", "unit", "category", "lat", "lon", "state", "source", "link"])

    out = pd.concat(facility_hits, ignore_index=True)
    out = out.drop_duplicates(subset=["name", "lat", "lon", "state"])
    out["unit"] = ""
    out["category"] = category
    out["source"] = source
    out["link"] = link
    cols = ["name", "unit", "category", "lat", "lon", "state", "source", "link"]
    return out[cols]


def build_frs_categories() -> pd.DataFrame:
    return build_frs_naics_category("325", "chemical", source="EPA FRS", link=EPA_FRS_PAGE)


def discover_superfund_file() -> str:
    links = find_links(EPA_SUPERFUND_PAGE, patterns=[r"zip", r"kml", r"geo", r"npl", r"superfund"], first=False)
    # Prefer zip/geo files.
    preferred = [u for u in links if re.search(r"\.(zip|kmz|kml|geojson|json)$", u, re.I)]
    if preferred:
        return preferred[0]
    return links[0]


def maybe_import_geopandas():
    try:
        import geopandas as gpd
        return gpd
    except Exception:
        return None


def build_superfund() -> pd.DataFrame:
    url = discover_superfund_file()
    gpd = maybe_import_geopandas()
    if gpd is None:
        raise DownloadError(
            "Superfund loader needs geopandas/pyogrio because EPA commonly publishes this as a geospatial file."
        )

    local = WORKDIR / local_name_from_url(url)
    save_url(url, local)
    gdf = gpd.read_file(local)
    gdf.columns = [str(c).strip() for c in gdf.columns]

    # Try common field names; fall back to centroid if polygon geometry.
    name_col = next((c for c in gdf.columns if c.lower() in {"site_name", "name", "sitename", "npl_site_name"}), None)
    state_col = next((c for c in gdf.columns if c.lower() in {"state", "state_code", "stateabbr", "st"}), None)
    if name_col is None:
        raise DownloadError(f"Could not identify Superfund site name column. Columns: {list(gdf.columns)}")

    geom = gdf.geometry
    points = geom.centroid if not geom.geom_type.isin(["Point", "MultiPoint"]).all() else geom
    out = pd.DataFrame(
        {
            "name": gdf[name_col].astype(str),
            "unit": "",
            "category": "superfund",
            "lat": points.y,
            "lon": points.x,
            "state": gdf[state_col].astype(str) if state_col else "",
            "source": "EPA CERCLA",
            "link": EPA_SUPERFUND_PAGE,
        }
    )
    return out


def arcgis_item_url(item_id: str) -> str:
    return f"https://www.arcgis.com/sharing/rest/content/items/{item_id}?f=json"


def discover_arcgis_service_url(item_id: str) -> str:
    meta = http_get(arcgis_item_url(item_id)).json()
    url = meta.get("url")
    if url:
        return url.rstrip("/")
    raise DownloadError(f"ArcGIS item {item_id} does not expose a service URL.")


def first_numeric_pair(value: object) -> Optional[tuple[float, float]]:
    if isinstance(value, (list, tuple)):
        if len(value) >= 2 and all(isinstance(v, (int, float)) for v in value[:2]):
            return float(value[0]), float(value[1])
        for item in value:
            found = first_numeric_pair(item)
            if found is not None:
                return found
    return None


def arcgis_query_all(service_url: str) -> pd.DataFrame:
    query_url = f"{service_url}/query"

    # First get count.
    params = {
        "where": "1=1",
        "returnCountOnly": "true",
        "f": "json",
    }
    count_payload = http_get(query_url + "?" + requests.compat.urlencode(params)).json()
    count = int(count_payload.get("count", 0))
    if count <= 0:
        return pd.DataFrame()

    # Then page through features.
    batch_size = 2000
    rows: list[pd.DataFrame] = []
    offset = 0
    while offset < count:
        params = {
            "where": "1=1",
            "outFields": "*",
            "returnGeometry": "true",
            "f": "geojson",
            "outSR": "4326",
            "resultRecordCount": str(batch_size),
            "resultOffset": str(offset),
        }
        r = http_get(query_url + "?" + requests.compat.urlencode(params))
        data = r.json()
        feats = data.get("features", [])
        if not feats:
            break
        props = []
        for feat in feats:
            p = dict(feat.get("properties", {}))
            geom = feat.get("geometry") or {}
            pair = first_numeric_pair(geom.get("coordinates"))
            if pair is not None:
                p["lon"], p["lat"] = pair
            props.append(p)
        rows.append(pd.DataFrame(props))
        offset += batch_size

    if not rows:
        return pd.DataFrame()
    return normalize_columns(pd.concat(rows, ignore_index=True))


def pick_name_state(df: pd.DataFrame) -> tuple[str, Optional[str]]:
    name_candidates = [
        "NAME",
        "Name",
        "FACILITY_NAME",
        "Facility_Name",
        "TERMINAL_NAME",
        "REFINERY_NAME",
        "Operator",
        "COMPANY",
    ]
    state_candidates = ["STATE", "State", "STATE_ABBR", "ST", "STATECODE"]

    name_col = pick_first_existing(df, name_candidates)
    state_col = None
    for c in state_candidates:
        if c in df.columns:
            state_col = c
            break
    return name_col, state_col


def build_arcgis_category(item_id: str, source_info: SourceInfo) -> pd.DataFrame:
    service_url = discover_arcgis_service_url(item_id)
    df = arcgis_query_all(service_url)
    if df.empty:
        return df

    name_col, state_col = pick_name_state(df)
    out = pd.DataFrame(
        {
            "name": df[name_col].astype(str),
            "unit": "",
            "category": source_info.category,
            "lat": pd.to_numeric(df["lat"], errors="coerce"),
            "lon": pd.to_numeric(df["lon"], errors="coerce"),
            "state": df[state_col].astype(str) if state_col else "",
            "source": source_info.source,
            "link": source_info.link,
        }
    )
    return out.dropna(subset=["lat", "lon"])


def build_refineries() -> pd.DataFrame:
    try:
        return build_arcgis_category(
            REFINERY_ITEM_ID,
            SourceInfo("refinery", "EIA Atlas / ArcGIS", REFINERY_ARCGIS_LINK),
        )
    except Exception as exc:
        print(
            f"[WARN] ArcGIS refineries unavailable ({exc}); falling back to EPA FRS NAICS 32411*.",
            file=sys.stderr,
        )
        return build_frs_naics_category("32411", "refinery", source="EPA FRS", link=EPA_FRS_PAGE)


def build_usmin() -> pd.DataFrame:
    # USMIN distributes geospatial data from MRData. This loader tries to discover a current
    # downloadable geospatial file from the MRData landing page, then uses geopandas to read it.
    gpd = maybe_import_geopandas()
    if gpd is None:
        raise DownloadError(
            "USMIN loader needs geopandas/pyogrio because USGS commonly publishes this as a geospatial file."
        )

    links = find_links(
        USMIN_DATA_PAGE,
        patterns=[r"geojson", r"json$", r"zip$", r"shp", r"gpkg", r"geospatial", r"download"],
        first=False,
    )
    preferred = [u for u in links if re.search(r"\.(geojson|json|zip|gpkg)$", u, re.I)]
    if not preferred:
        raise DownloadError("Could not discover a downloadable USMIN geospatial file.")

    url = preferred[0]
    local = WORKDIR / local_name_from_url(url)
    save_url(url, local)
    gdf = gpd.read_file(local)
    gdf.columns = [str(c).strip() for c in gdf.columns]

    name_col = next(
        (c for c in gdf.columns if c.lower() in {"name", "site_name", "dep_name", "mrds_name", "feature_name"}),
        None,
    )
    state_col = next((c for c in gdf.columns if c.lower() in {"state", "state_abbr", "st"}), None)

    if name_col is None:
        raise DownloadError(f"Could not identify a mine/deposit name field in USMIN. Columns: {list(gdf.columns)}")

    # Try to keep only point-like / major named features. If the source includes polygons, use centroids.
    geom = gdf.geometry
    pts = geom.centroid if not geom.geom_type.isin(["Point", "MultiPoint"]).all() else geom

    out = pd.DataFrame(
        {
            "name": gdf[name_col].astype(str),
            "unit": "",
            "category": "mine",
            "lat": pts.y,
            "lon": pts.x,
            "state": gdf[state_col].astype(str) if state_col else "",
            "source": "USGS USMIN",
            "link": USMIN_PAGE,
        }
    )

    # "Major mining sites" is not a universally standardized federal flag. This script therefore
    # keeps named USMIN features and leaves any stricter thresholding to a downstream filter.
    return out.dropna(subset=["lat", "lon"])


def clean_final(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    out["name"] = out["name"].astype(str).str.strip()
    out["unit"] = out["unit"].fillna("").astype(str).str.strip()
    out["category"] = out["category"].astype(str).str.strip().str.lower()
    out["state"] = out["state"].apply(normalize_state_value)
    out["source"] = out["source"].astype(str).str.strip()
    out["link"] = out["link"].astype(str).str.strip()
    out["lat"] = pd.to_numeric(out["lat"], errors="coerce")
    out["lon"] = pd.to_numeric(out["lon"], errors="coerce")
    out = out.dropna(subset=["name", "lat", "lon"])
    out = out[(out["lat"].between(15, 75)) & (out["lon"].between(-180, -50))]
    out = out.drop_duplicates(subset=["name", "unit", "category", "lat", "lon", "state", "source"])
    out = out[["name", "unit", "category", "lat", "lon", "state", "source", "link"]]
    out = out.sort_values(["category", "state", "name", "unit"], kind="stable").reset_index(drop=True)
    return out


def _build_loaders():
    return [
        ("eia", "EIA nuclear/coal", build_eia_plants),
        ("chemical", "EPA FRS chemicals", build_frs_categories),
        ("refinery", "Refineries", build_refineries),
        (
            "lng",
            "ArcGIS LNG terminals",
            lambda: build_arcgis_category(
                LNG_ITEM_ID,
                SourceInfo("lng_terminal", "HIFLD / ArcGIS", "https://www.arcgis.com/home/item.html?id=7be303aaed0f47e19ca71e177786cbe9"),
            ),
        ),
        ("superfund", "EPA Superfund", build_superfund),
        ("usmin", "USGS USMIN", build_usmin),
    ]


def main(output_csv: str = OUTPUT_CSV, only: Optional[set[str]] = None) -> int:
    parts: list[pd.DataFrame] = []

    loaders = _build_loaders()
    if only:
        only = {x.strip().lower() for x in only if x.strip()}
        available = {k for k, _, _ in loaders}
        unknown = sorted(only - available)
        if unknown:
            raise SystemExit(f"Unknown --only key(s): {', '.join(unknown)}. Available: {', '.join(sorted(available))}")
        loaders = [x for x in loaders if x[0] in only]

    for _, label, loader in loaders:
        try:
            print(f"[INFO] Loading {label} ...", file=sys.stderr)
            df = loader()
            if df is None or df.empty:
                print(f"[WARN] {label}: no rows produced", file=sys.stderr)
                continue
            parts.append(df)
            print(f"[INFO] {label}: {len(df):,} rows", file=sys.stderr)
        except Exception as exc:
            print(f"[WARN] {label} failed: {exc}", file=sys.stderr)

    if not parts:
        raise SystemExit("No datasets were loaded successfully.")

    final = clean_final(pd.concat(parts, ignore_index=True))
    final.to_csv(output_csv, index=False)
    print(f"[INFO] Wrote {len(final):,} rows to {output_csv}", file=sys.stderr)
    return 0


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build U.S. hazard dataset from public sources.")
    parser.add_argument("output_csv", nargs="?", default=OUTPUT_CSV)
    parser.add_argument(
        "--only",
        help="Comma-separated loader keys to run (e.g., chemical or eia,chemical).",
    )
    return parser.parse_args(argv)


if __name__ == "__main__":
    args = parse_args(sys.argv[1:])
    only = set(args.only.split(",")) if args.only else None
    raise SystemExit(main(args.output_csv, only=only))
