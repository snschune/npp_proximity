from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from evaluate_hazard_proximity import build_per_nuclear


SYNTHETIC_FILE = Path("tests/gold/synthetic_facilities.csv")


EXPECTED = {
    "NPP_NY": {
        "coal_within_5mi": 0,
        "coal_within_25mi": 0,
        "coal_within_50mi": 0,
        "chemical_within_5mi": 0,
        "chemical_within_25mi": 0,
        "chemical_within_50mi": 0,
    },
    "NPP_IDFalls": {
        "coal_within_5mi": 2,
        "coal_within_25mi": 3,
        "coal_within_50mi": 4,
        "chemical_within_5mi": 0,
        "chemical_within_25mi": 0,
        "chemical_within_50mi": 1,
    },
}


def test_synthetic_counts_for_two_nuclear_plants() -> None:
    if not SYNTHETIC_FILE.exists():
        pytest.skip(f"Missing synthetic file: {SYNTHETIC_FILE}")

    df = pd.read_csv(SYNTHETIC_FILE)
    required = {"category", "name", "lat", "lon"}
    missing = required - set(df.columns)
    if missing:
        pytest.fail(f"synthetic_facilities.csv missing columns: {sorted(missing)}")

    # Adapt to evaluate_hazard_proximity input contract.
    df = df.copy()
    df["unit"] = ""
    df["state"] = ""
    df["source"] = "synthetic"
    df["link"] = ""
    df = df[["name", "unit", "category", "lat", "lon", "state", "source", "link"]]

    out = build_per_nuclear(df, [5.0, 25.0, 50.0])
    out = out.set_index("nuclear_name")

    for plant, expected in EXPECTED.items():
        assert plant in out.index, f"Missing nuclear plant in synthetic output: {plant}"
        row = out.loc[plant]
        for col, val in expected.items():
            assert int(row[col]) == val, f"{plant} {col}: got {row[col]} expected {val}"
