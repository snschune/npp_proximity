# Test Structure

Run tests from repo root:

```bash
pytest -q
```

## Files

- `test_haversine_reference.py`
  - Validates the internal distance calculator with known coordinate pairs.
- `test_gold_coordinates.py`
  - Compares selected nuclear/coal/chemical coordinates from `us_hazard_sites.csv`
    against your gold reference file.
- `test_counts_within_radius.py`
  - Validates counting logic for "within X miles" using synthetic fixtures with
    known expected answers.
- `test_synthetic_radius_counts.py`
  - Reads `tests/gold/synthetic_facilities.csv` and asserts coal/chemical counts
    around named nuclear plants at `5`, `25`, and `50` miles.

## Gold Inputs You Provide

Place your files under `tests/gold/`:

- `distance_reference.csv`
  - Columns: `id,lat1,lon1,lat2,lon2,expected_miles,tolerance_miles`
  - Reference calculator used for expected distances:
    `https://www.omnicalculator.com/other/latitude-longitude-distance`
- `plant_coordinate_gold.csv`
  - Columns: `category,name,latitude,longitude,tolerance_degrees`
  - Use categories: `nuclear`, `coal`, `chemical`
  - Suggested count: 5 per category (minimum), 10+ preferred long-term.
- `synthetic_facilities.csv`
  - Columns: `category,name,lat,lon`
  - Categories used by the test: `nuclear`, `coal`, `chemical`
  - Purpose: controlled synthetic geometry for deterministic radius-count checks.

## Gold Data Provenance (Current Plan)

- `nuclear` reference coordinates: Wikipedia
- `coal` reference coordinates: mostly Wikipedia, with exceptions:
  - `Tennessee Eastman Operations`: Google Maps
  - `Covington Facility`: GEM Wiki (`https://www.gem.wiki/Covington_Westvaco_power_station`)
- `chemical` reference coordinates: EPA source data

This setup is intentional: it cross-checks repository outputs against independent
reference sources and exercises the data download + processing path end-to-end.

## Run Only the Synthetic Radius-Count Test

```bash
pytest -q tests/test_synthetic_radius_counts.py
```
