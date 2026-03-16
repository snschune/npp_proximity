from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest


SITES_FILE = Path("us_hazard_sites.csv")
GOLD_COORD_FILE = Path("tests/gold/plant_coordinate_gold.csv")


def _norm_name(s: str) -> str:
    return " ".join(str(s).strip().lower().split())


def test_gold_coordinate_matches() -> None:
    if not SITES_FILE.exists():
        pytest.skip(f"Missing dataset file: {SITES_FILE}")
    if not GOLD_COORD_FILE.exists():
        pytest.skip(f"Missing gold file: {GOLD_COORD_FILE}")

    sites = pd.read_csv(SITES_FILE)
    gold = pd.read_csv(GOLD_COORD_FILE)

    required_gold = {"category", "name", "latitude", "longitude", "tolerance_degrees"}
    missing = required_gold - set(gold.columns)
    if missing:
        pytest.fail(f"plant_coordinate_gold.csv missing columns: {sorted(missing)}")
    if gold["name"].astype(str).str.startswith("Sample ").all():
        pytest.skip("Gold coordinate file still contains placeholder sample rows.")

    for _, row in gold.iterrows():
        cat = str(row["category"]).strip().lower()
        if cat not in {"nuclear", "coal", "chemical"}:
            pytest.fail(f"Unsupported category in gold file: {cat}")

        name = _norm_name(str(row["name"]))
        tol = float(row["tolerance_degrees"])
        g_lat = float(row["latitude"])
        g_lon = float(row["longitude"])

        subset = sites[sites["category"].astype(str).str.lower() == cat].copy()
        subset["_nname"] = subset["name"].map(_norm_name)
        match = subset[subset["_nname"] == name]

        assert not match.empty, f"No matching row found for category={cat}, name={row['name']}"

        lat_ok = (match["lat"].astype(float) - g_lat).abs() <= tol
        lon_ok = (match["lon"].astype(float) - g_lon).abs() <= tol
        assert bool((lat_ok & lon_ok).any()), (
            f"Coordinate mismatch for category={cat}, name={row['name']}, "
            f"expected=({g_lat},{g_lon}), tol={tol}"
        )
