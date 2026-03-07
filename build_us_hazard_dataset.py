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
import json
import re
import sys
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional
from urllib.parse import urljoin

import pandas as pd
import requests
from bs4 import BeautifulSoup


USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/145.0.0.0 Safari/537.36"
)
HEADERS = {"User-Agent": USER_AGENT}
TIMEOUT = 60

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
EPA_SUPERFUND_PAGE = "https://www.epa.gov/superfund/superfund-data-and-reports"
USMIN_PAGE = "https://www.usgs.gov/centers/gggsc/science/usmin-mineral-deposit-database"
USMIN_DATA_PAGE = "https://mrdata.usgs.gov/usmin/"

# ArcGIS item IDs surfaced from public item pages / search results.
REFINERY_ITEM_ID = "bca9cc67d6664282900d7d31014a2bfe"  # Petroleum Refineries (EIA)
LNG_ITEM_ID = "7be303aaed0f47e19ca71e177786cbe9"  # LNG Import/Export Terminals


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


def http_get(url: str, *, stream: bool = False) -> requests.Response:
    r = requests.get(url, headers=HEADERS, timeout=TIMEOUT, stream=stream)
    r.raise_for_status()
    return r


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


def read_excel_from_zip(zip_bytes: bytes, filename_pattern: str, sheet_name: Optional[str] = None) -> pd.DataFrame:
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        names = zf.namelist()
        match = next((n for n in names if re.search(filename_pattern, Path(n).name, re.I)), None)
        if match is None:
            raise DownloadError(f"Could not find file matching {filename_pattern!r} in zip: {names[:10]}")
        with zf.open(match) as f:
            return pd.read_excel(f, sheet_name=sheet_name, engine="openpyxl")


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


def build_eia_plants() -> pd.DataFrame:
    url = discover_latest_eia860_zip()
    zip_bytes = fetch_bytes(url)

    # The plant-level workbook usually has "Plant" in the filename.
    plants = read_excel_from_zip(zip_bytes, filename_pattern=r"plant.*\.(xls|xlsx)$")
    plants = normalize_columns(plants)

    name_col = pick_first_existing(plants, ["Plant Name", "Plant Name\n", "Plant Name *"])
    state_col = pick_first_existing(plants, ["State", "Plant State"])
    lat_col = pick_first_existing(plants, ["Latitude", "Plant Latitude"])
    lon_col = pick_first_existing(plants, ["Longitude", "Plant Longitude"])

    # Fuel code / predominant energy source names vary slightly by year.
    fuel_col = pick_first_existing(
        plants,
        [
            "Predominant Energy Source",
            "Primary Purpose",
            "Plant Primary Coal/Oil/Gas/Biomass/Solar/Geo/Wind/Hydro/Nuclear Code",
            "AER Fuel Type Code",
        ],
    )

    out = plants[[name_col, state_col, lat_col, lon_col, fuel_col]].copy()
    out.columns = ["name", "state", "lat", "lon", "fuel"]
    out["fuel"] = out["fuel"].astype(str).str.strip().str.upper()

    def _mk(df: pd.DataFrame, fuel_values: set[str], category: str) -> pd.DataFrame:
        x = df[df["fuel"].isin(fuel_values)].copy()
        x["unit"] = ""
        x["category"] = category
        x["source"] = "EIA-860"
        x["link"] = EIA_860_PAGE
        return x[["name", "unit", "category", "lat", "lon", "state", "source", "link"]]

    nuclear = _mk(out, {"NUC", "NUCLEAR"}, "nuclear")
    coal = _mk(out, {"COL", "WC", "BIT", "SUB", "LIG", "RC", "SGC", "COAL"}, "coal")
    return pd.concat([nuclear, coal], ignore_index=True)


def discover_frs_zip() -> str:
    links = find_links(EPA_FRS_PAGE, patterns=[r"frs", r"zip"], first=False)
    # Prefer the national combined zip if present.
    priority = [u for u in links if re.search(r"combined|national|all", u, re.I) and u.lower().endswith(".zip")]
    if priority:
        return priority[0]
    zips = [u for u in links if u.lower().endswith(".zip")]
    if zips:
        return zips[0]
    raise DownloadError("Could not identify FRS zip download.")


def read_csv_from_zip(zip_bytes: bytes, filename_pattern: str, **kwargs) -> pd.DataFrame:
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        names = zf.namelist()
        match = next((n for n in names if re.search(filename_pattern, Path(n).name, re.I)), None)
        if match is None:
            raise DownloadError(f"Could not find CSV matching {filename_pattern!r} in zip.")
        with zf.open(match) as f:
            return pd.read_csv(f, low_memory=False, **kwargs)


def build_frs_categories() -> pd.DataFrame:
    zip_bytes = fetch_bytes(discover_frs_zip())

    facilities = normalize_columns(read_csv_from_zip(zip_bytes, r"FRS_?FACILIT.*\.csv$"))
    naics = normalize_columns(read_csv_from_zip(zip_bytes, r"FRS_?NAICS.*\.csv$|NAICS.*\.csv$"))

    fac_reg = pick_first_existing(facilities, ["REGISTRY_ID", "Registry_ID"])
    fac_name = pick_first_existing(facilities, ["PRIMARY_NAME", "Primary_name", "PGM_SYS_ACRNM", "FACILITY_NAME"])
    fac_state = pick_first_existing(facilities, ["STATE_CODE", "State_Code", "STATE_ABBR"])
    fac_lat = pick_first_existing(facilities, ["LATITUDE83", "Latitude83", "LATITUDE"])
    fac_lon = pick_first_existing(facilities, ["LONGITUDE83", "Longitude83", "LONGITUDE"])

    naics_reg = pick_first_existing(naics, ["REGISTRY_ID", "Registry_ID"])
    naics_code = pick_first_existing(naics, ["NAICS_CODE", "Naics_Code"])
    naics_primary = None
    for c in ["PRIMARY_IND", "PRIMARY_INDICATOR_FLAG", "Primary_Ind"]:
        if c in naics.columns:
            naics_primary = c
            break

    fac = facilities[[fac_reg, fac_name, fac_state, fac_lat, fac_lon]].copy()
    fac.columns = ["registry_id", "name", "state", "lat", "lon"]

    n = naics[[naics_reg, naics_code] + ([naics_primary] if naics_primary else [])].copy()
    n.columns = ["registry_id", "naics_code"] + (["primary_ind"] if naics_primary else [])
    n["naics_code"] = n["naics_code"].astype(str).str.extract(r"(\d{2,6})", expand=False)
    if "primary_ind" in n.columns:
        n = n[(n["primary_ind"].astype(str).str.upper().isin(["Y", "YES", "1", "TRUE"])) | n["primary_ind"].isna()]

    merged = fac.merge(n, on="registry_id", how="left")
    merged = merged.dropna(subset=["lat", "lon", "name"])

    # NAICS filters
    # 325*** = Chemical manufacturing
    # 32411* = Petroleum refineries
    chemical = merged[merged["naics_code"].str.startswith("325", na=False)].copy()
    chemical["unit"] = ""
    chemical["category"] = "chemical"
    chemical["source"] = "EPA FRS"
    chemical["link"] = EPA_FRS_PAGE

    cols = ["name", "unit", "category", "lat", "lon", "state", "source", "link"]
    return chemical[cols]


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

    local = WORKDIR / Path(url).name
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


def arcgis_query_all(service_url: str) -> pd.DataFrame:
    query_url = f"{service_url}/query"

    # First get count.
    params = {
        "where": "1=1",
        "returnCountOnly": "true",
        "f": "json",
    }
    count = http_get(query_url + "?" + requests.compat.urlencode(params)).json()["count"]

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
            coords = geom.get("coordinates")
            if isinstance(coords, list) and len(coords) >= 2:
                p["lon"] = coords[0]
                p["lat"] = coords[1]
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
    local = WORKDIR / Path(url).name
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


def main(output_csv: str = OUTPUT_CSV) -> int:
    parts: list[pd.DataFrame] = []

    loaders = [
        ("EIA nuclear/coal", build_eia_plants),
        ("EPA FRS chemicals", build_frs_categories),
        (
            "ArcGIS refineries",
            lambda: build_arcgis_category(
                REFINERY_ITEM_ID,
                SourceInfo("refinery", "EIA Atlas / ArcGIS", "https://www.arcgis.com/home/item.html?id=bca9cc67d6664282900d7d31014a2bfe"),
            ),
        ),
        (
            "ArcGIS LNG terminals",
            lambda: build_arcgis_category(
                LNG_ITEM_ID,
                SourceInfo("lng_terminal", "HIFLD / ArcGIS", "https://www.arcgis.com/home/item.html?id=7be303aaed0f47e19ca71e177786cbe9"),
            ),
        ),
        ("EPA Superfund", build_superfund),
        ("USGS USMIN", build_usmin),
    ]

    for label, loader in loaders:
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


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1] if len(sys.argv) > 1 else OUTPUT_CSV))
