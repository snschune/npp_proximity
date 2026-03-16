from __future__ import annotations

import pandas as pd

from evaluate_hazard_proximity import (
    build_county_counts,
    build_county_summary,
    build_per_nuclear,
    build_summary,
)


def _synthetic_hazards() -> pd.DataFrame:
    # Center nuclear plant at (0,0). 1 degree latitude ~= 69 miles.
    return pd.DataFrame(
        [
            # center
            {"name": "N1", "unit": "", "category": "nuclear", "lat": 0.0, "lon": 0.0, "state": "AA", "source": "", "link": ""},
            # coal
            {"name": "C0", "unit": "", "category": "coal", "lat": 0.0, "lon": 0.0, "state": "AA", "source": "", "link": ""},
            {"name": "C5", "unit": "", "category": "coal", "lat": 0.072, "lon": 0.0, "state": "AA", "source": "", "link": ""},
            {"name": "C15", "unit": "", "category": "coal", "lat": 0.217, "lon": 0.0, "state": "AA", "source": "", "link": ""},
            # chemical
            {"name": "H8", "unit": "", "category": "chemical", "lat": 0.116, "lon": 0.0, "state": "AA", "source": "", "link": ""},
            {"name": "H30", "unit": "", "category": "chemical", "lat": 0.435, "lon": 0.0, "state": "AA", "source": "", "link": ""},
            # refinery (petro)
            {"name": "R9", "unit": "", "category": "refinery", "lat": 0.130, "lon": 0.0, "state": "AA", "source": "", "link": ""},
        ]
    )


def _synthetic_counties() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {"state": "AA", "county_fips": "00001", "county_name": "Center", "latitude": 0.0, "longitude": 0.0},
            {"state": "AA", "county_fips": "00003", "county_name": "Far", "latitude": 2.0, "longitude": 2.0},
        ]
    )


def test_per_nuclear_counts_are_correct() -> None:
    df = _synthetic_hazards()
    radii = [10.0, 20.0]
    out = build_per_nuclear(df, radii)
    row = out.iloc[0]

    # Coal: 2 within 10 (C0,C5), 3 within 20 (+C15)
    assert int(row["coal_within_10mi"]) == 2
    assert int(row["coal_within_20mi"]) == 3

    # Chemical: 1 within 10 (H8), 1 within 20 (H8)
    assert int(row["chemical_within_10mi"]) == 1
    assert int(row["chemical_within_20mi"]) == 1

    # Petro/refinery: 1 within 10 and 20 (R9)
    assert int(row["petro_within_10mi"]) == 1
    assert int(row["petro_within_20mi"]) == 1


def test_nuclear_summary_uses_average_only() -> None:
    df = _synthetic_hazards()
    radii = [10.0]
    per = build_per_nuclear(df, radii)
    summary = build_summary(per, radii)
    assert set(summary.columns) == {"target", "radius_miles", "average_count"}


def test_county_counts_and_summary_are_correct() -> None:
    hazards = _synthetic_hazards()
    counties = _synthetic_counties()
    radii = [10.0]

    counts = build_county_counts(hazards, counties, radii)
    center = counts[counts["county_name"] == "Center"].iloc[0]
    far = counts[counts["county_name"] == "Far"].iloc[0]

    assert int(center["coal_within_10mi"]) == 2
    assert int(center["chemical_within_10mi"]) == 1
    assert int(far["coal_within_10mi"]) == 0
    assert int(far["chemical_within_10mi"]) == 0

    summary = build_county_summary(counts, radii)
    assert set(summary.columns) == {"target", "radius_miles", "average_count"}
    coal_avg = float(summary[summary["target"] == "coal"]["average_count"].iloc[0])
    chem_avg = float(summary[summary["target"] == "chemical"]["average_count"].iloc[0])
    assert coal_avg == 1.0  # (2 + 0) / 2
    assert chem_avg == 0.5  # (1 + 0) / 2
