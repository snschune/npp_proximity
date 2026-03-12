#!/usr/bin/env python3
"""
Evaluate proximity of hazard categories around U.S. nuclear plants.

Input defaults to `us_hazard_sites.csv` and must follow the dataset contract:
name, unit, category, lat, lon, state, source, link
"""

from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd


EARTH_RADIUS_MILES = 3958.7613
DEFAULT_RADII_MILES = [5, 10, 20, 50, 100, 200]
EXPECTED_COLUMNS = ["name", "unit", "category", "lat", "lon", "state", "source", "link"]
TARGETS = {
    "coal": "coal",
    "chemical": "chemical",
    "petro": "refinery",
}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Evaluate facilities near nuclear plants.")
    parser.add_argument("input_csv", nargs="?", default="us_hazard_sites.csv")
    parser.add_argument("--county-csv", default="us_county_coordinates_2025.csv")
    parser.add_argument("--per-nuclear-output", default="nuclear_proximity_counts.csv")
    parser.add_argument(
        "--detailed-output",
        default="nuclear_coal_chemical_detail.csv",
        help="CSV with per-nuclear coal/chemical counts by radius.",
    )
    parser.add_argument("--summary-output", default="nuclear_proximity_summary.csv")
    parser.add_argument("--county-output", default="county_coal_chemical_counts.csv")
    parser.add_argument("--county-summary-output", default="county_coal_chemical_summary.csv")
    parser.add_argument(
        "--radii-miles",
        default=",".join(str(x) for x in DEFAULT_RADII_MILES),
        help="Comma-separated distance thresholds in miles (e.g. 5,10,20,50).",
    )
    return parser.parse_args()


def parse_radii_miles(value: str) -> list[float]:
    parts = [x.strip() for x in value.split(",") if x.strip()]
    if not parts:
        raise SystemExit("`--radii-miles` cannot be empty.")
    out: list[float] = []
    for p in parts:
        try:
            v = float(p)
        except ValueError as exc:
            raise SystemExit(f"Invalid radius `{p}` in --radii-miles.") from exc
        if v <= 0:
            raise SystemExit(f"Radius must be > 0; got {v}.")
        out.append(v)
    return sorted(set(out))


def validate_input(df: pd.DataFrame) -> None:
    missing = [c for c in EXPECTED_COLUMNS if c not in df.columns]
    if missing:
        raise SystemExit(f"Input missing required column(s): {missing}")
    if list(df.columns[: len(EXPECTED_COLUMNS)]) != EXPECTED_COLUMNS:
        raise SystemExit(
            "Input column order does not match expected contract prefix "
            f"{EXPECTED_COLUMNS}. Found {list(df.columns[:len(EXPECTED_COLUMNS)])}"
        )
    for col in ["lat", "lon"]:
        bad = pd.to_numeric(df[col], errors="coerce").isna().sum()
        if bad:
            raise SystemExit(f"Input has {bad} non-numeric values in `{col}`.")


def validate_counties(df: pd.DataFrame) -> None:
    expected = ["state", "county_fips", "county_name", "latitude", "longitude"]
    missing = [c for c in expected if c not in df.columns]
    if missing:
        raise SystemExit(f"County CSV missing required column(s): {missing}")
    for col in ["latitude", "longitude"]:
        bad = pd.to_numeric(df[col], errors="coerce").isna().sum()
        if bad:
            raise SystemExit(f"County CSV has {bad} non-numeric values in `{col}`.")


def haversine_miles(lat1: float, lon1: float, lat2: np.ndarray, lon2: np.ndarray) -> np.ndarray:
    lat1_rad = np.radians(lat1)
    lon1_rad = np.radians(lon1)
    lat2_rad = np.radians(lat2)
    lon2_rad = np.radians(lon2)

    dlat = lat2_rad - lat1_rad
    dlon = lon2_rad - lon1_rad
    a = np.sin(dlat / 2.0) ** 2 + np.cos(lat1_rad) * np.cos(lat2_rad) * np.sin(dlon / 2.0) ** 2
    return 2.0 * EARTH_RADIUS_MILES * np.arcsin(np.sqrt(a))


def build_per_nuclear(df: pd.DataFrame, radii_miles: list[float]) -> pd.DataFrame:
    x = df.copy()
    x["lat"] = pd.to_numeric(x["lat"], errors="coerce")
    x["lon"] = pd.to_numeric(x["lon"], errors="coerce")
    x = x.dropna(subset=["lat", "lon"])

    nuclear = x[x["category"] == "nuclear"].copy().reset_index(drop=True)
    if nuclear.empty:
        raise SystemExit("No nuclear rows found in input.")

    target_arrays: dict[str, tuple[np.ndarray, np.ndarray]] = {}
    for label, category in TARGETS.items():
        t = x[x["category"] == category]
        target_arrays[label] = (t["lat"].to_numpy(), t["lon"].to_numpy())

    rows: list[dict[str, object]] = []
    for _, n in nuclear.iterrows():
        row: dict[str, object] = {
            "nuclear_name": n["name"],
            "nuclear_state": n["state"],
            "nuclear_lat": float(n["lat"]),
            "nuclear_lon": float(n["lon"]),
        }
        for target_label, (t_lat, t_lon) in target_arrays.items():
            if len(t_lat) == 0:
                d = np.array([])
            else:
                d = haversine_miles(float(n["lat"]), float(n["lon"]), t_lat, t_lon)
            for radius in radii_miles:
                row[f"{target_label}_within_{radius:g}mi"] = int(np.count_nonzero(d <= radius))
        rows.append(row)
    return pd.DataFrame(rows)


def build_summary(per_nuclear: pd.DataFrame, radii_miles: list[float]) -> pd.DataFrame:
    out_rows: list[dict[str, object]] = []
    for target_label in TARGETS:
        for radius in radii_miles:
            col = f"{target_label}_within_{radius:g}mi"
            s = per_nuclear[col]
            out_rows.append(
                {
                    "target": target_label,
                    "radius_miles": radius,
                    "n_nuclear": int(len(s)),
                    "min": float(s.min()),
                    "p25": float(s.quantile(0.25)),
                    "median": float(s.median()),
                    "mean": float(s.mean()),
                    "p75": float(s.quantile(0.75)),
                    "max": float(s.max()),
                }
            )
    return pd.DataFrame(out_rows).sort_values(["target", "radius_miles"]).reset_index(drop=True)


def build_detailed_coal_chemical(per_nuclear: pd.DataFrame, radii_miles: list[float]) -> pd.DataFrame:
    cols = ["nuclear_name", "nuclear_state", "nuclear_lat", "nuclear_lon"]
    for radius in radii_miles:
        cols.append(f"coal_within_{radius:g}mi")
        cols.append(f"chemical_within_{radius:g}mi")
    return per_nuclear[cols].copy()


def build_county_counts(hazards_df: pd.DataFrame, counties_df: pd.DataFrame, radii_miles: list[float]) -> pd.DataFrame:
    x = hazards_df.copy()
    x["lat"] = pd.to_numeric(x["lat"], errors="coerce")
    x["lon"] = pd.to_numeric(x["lon"], errors="coerce")
    x = x.dropna(subset=["lat", "lon"])

    counties = counties_df.copy()
    counties["latitude"] = pd.to_numeric(counties["latitude"], errors="coerce")
    counties["longitude"] = pd.to_numeric(counties["longitude"], errors="coerce")
    counties = counties.dropna(subset=["latitude", "longitude"]).reset_index(drop=True)

    target_arrays: dict[str, tuple[np.ndarray, np.ndarray]] = {}
    for label in ["coal", "chemical"]:
        t = x[x["category"] == label]
        target_arrays[label] = (t["lat"].to_numpy(), t["lon"].to_numpy())

    rows: list[dict[str, object]] = []
    for _, c in counties.iterrows():
        row: dict[str, object] = {
            "state": c["state"],
            "county_fips": c["county_fips"],
            "county_name": c["county_name"],
            "county_lat": float(c["latitude"]),
            "county_lon": float(c["longitude"]),
        }
        for label, (t_lat, t_lon) in target_arrays.items():
            if len(t_lat) == 0:
                d = np.array([])
            else:
                d = haversine_miles(float(c["latitude"]), float(c["longitude"]), t_lat, t_lon)
            for radius in radii_miles:
                row[f"{label}_within_{radius:g}mi"] = int(np.count_nonzero(d <= radius))
        rows.append(row)

    return pd.DataFrame(rows)


def build_county_summary(county_counts: pd.DataFrame, radii_miles: list[float]) -> pd.DataFrame:
    out_rows: list[dict[str, object]] = []
    for target in ["coal", "chemical"]:
        for radius in radii_miles:
            col = f"{target}_within_{radius:g}mi"
            s = county_counts[col]
            out_rows.append(
                {
                    "target": target,
                    "radius_miles": radius,
                    "n_counties": int(len(s)),
                    "min": float(s.min()),
                    "p25": float(s.quantile(0.25)),
                    "median": float(s.median()),
                    "mean": float(s.mean()),
                    "p75": float(s.quantile(0.75)),
                    "max": float(s.max()),
                }
            )
    return pd.DataFrame(out_rows).sort_values(["target", "radius_miles"]).reset_index(drop=True)


def main() -> int:
    args = parse_args()
    radii_miles = parse_radii_miles(args.radii_miles)
    input_path = Path(args.input_csv)
    if not input_path.exists():
        raise SystemExit(f"Input CSV not found: {input_path}")

    df = pd.read_csv(input_path)
    validate_input(df)
    county_path = Path(args.county_csv)
    if not county_path.exists():
        raise SystemExit(f"County CSV not found: {county_path}")
    counties_df = pd.read_csv(county_path)
    validate_counties(counties_df)

    per_nuclear = build_per_nuclear(df, radii_miles)
    summary = build_summary(per_nuclear, radii_miles)
    detailed = build_detailed_coal_chemical(per_nuclear, radii_miles)
    county_counts = build_county_counts(df, counties_df, radii_miles)
    county_summary = build_county_summary(county_counts, radii_miles)

    per_nuclear.to_csv(args.per_nuclear_output, index=False)
    detailed.to_csv(args.detailed_output, index=False)
    summary.to_csv(args.summary_output, index=False)
    county_counts.to_csv(args.county_output, index=False)
    county_summary.to_csv(args.county_summary_output, index=False)

    print(f"[INFO] Input: {input_path}")
    print(f"[INFO] Nuclear plants evaluated: {len(per_nuclear)}")
    print(f"[INFO] Radii (miles): {', '.join(f'{x:g}' for x in radii_miles)}")
    print(f"[INFO] Wrote per-nuclear counts: {args.per_nuclear_output}")
    print(f"[INFO] Wrote detailed coal/chemical list: {args.detailed_output}")
    print(f"[INFO] Wrote summary stats: {args.summary_output}")
    print(f"[INFO] Counties evaluated: {len(county_counts)}")
    print(f"[INFO] Wrote county coal/chemical counts: {args.county_output}")
    print(f"[INFO] Wrote county summary stats: {args.county_summary_output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
