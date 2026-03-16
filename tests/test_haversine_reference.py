from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from evaluate_hazard_proximity import haversine_miles


GOLD_DISTANCE_FILE = Path("tests/gold/distance_reference.csv")


def _load_cases() -> pd.DataFrame:
    if not GOLD_DISTANCE_FILE.exists():
        pytest.skip(f"Missing gold file: {GOLD_DISTANCE_FILE}")
    df = pd.read_csv(GOLD_DISTANCE_FILE)
    required = {"id", "lat1", "lon1", "lat2", "lon2", "expected_miles", "tolerance_miles"}
    missing = required - set(df.columns)
    if missing:
        pytest.fail(f"distance_reference.csv missing columns: {sorted(missing)}")
    return df


def test_distance_identity_zero() -> None:
    d = haversine_miles(40.0, -75.0, pd.Series([40.0]).to_numpy(), pd.Series([-75.0]).to_numpy())[0]
    assert abs(float(d)) < 1e-9


@pytest.mark.parametrize("row", _load_cases().to_dict("records") if GOLD_DISTANCE_FILE.exists() else [])
def test_haversine_against_gold(row: dict[str, object]) -> None:
    d = haversine_miles(
        float(row["lat1"]),
        float(row["lon1"]),
        pd.Series([float(row["lat2"])]).to_numpy(),
        pd.Series([float(row["lon2"])]).to_numpy(),
    )[0]
    expected = float(row["expected_miles"])
    tol = float(row["tolerance_miles"])
    assert abs(float(d) - expected) <= tol, f"id={row['id']} got={d} expected={expected} tol={tol}"
