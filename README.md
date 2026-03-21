# U.S. Hazard Dataset Builder

CLI project to build a collated U.S. hazard dataset and evaluate proximity statistics.

## Project Goal
1. Download hazard-related facilities and sites from authoritative public sources:
- Nuclear plants
- Coal plants
- Refineries
- Chemical plants
2. Normalize into one CSV with columns:
- `name`
- `unit`
- `category`
- `lat`
- `lon`
- `state`
- `source`
- `link`
3. Compute proximity statistics around nuclear plants and county reference points.
4. Provide test scaffolding for distance, coordinate, and synthetic radius-count checks.

## Status
Current implementation covers:
- `build_us_hazard_dataset.py`
  - Active default categories: `nuclear`, `coal`, `chemical`, `refinery`
  - EIA + EPA/FRS sourcing with local caching/fallback behavior
- `download_us_county_coordinates.py`
  - Builds county coordinate CSV from Census Gazetteer
- `evaluate_hazard_proximity.py`
  - Per-nuclear coal/chemical/petro counts at configurable mile radii
  - County coal/chemical counts at configurable mile radii
  - Summary outputs with average counts by radius
- Test scaffolding in `tests/`
  - gold reference distance checks
  - gold coordinate checks
  - synthetic radius-count regression checks

## Setup
1. Create a virtual environment.
2. Install project dependencies.

Using `conda` (fully reproducible):
```bash
conda env create -f environment.yml
conda activate harvard-npp-bs
```

Update an existing env:
```bash
conda env update -f environment.yml --prune
```

## Data Build
```bash
python build_us_hazard_dataset.py
```

Write to a custom output file:
```bash
python build_us_hazard_dataset.py ./us_hazard_sites.csv
```

## County Coordinates
```bash
python download_us_county_coordinates.py --year 2025 --output us_county_coordinates_2025.csv
```

## Proximity Evaluation
```bash
python evaluate_hazard_proximity.py us_hazard_sites.csv --county-csv us_county_coordinates_2025.csv --radii-miles 5,10,20,50,100,200
```

## Testing
Run all tests:
```bash
python -m pytest -q
```

Run specific tests:
```bash
python -m pytest -q tests/test_haversine_reference.py
python -m pytest -q tests/test_gold_coordinates.py
python -m pytest -q tests/test_synthetic_radius_counts.py
```

## Output
- Main dataset: `us_hazard_sites.csv` (or path passed as first CLI arg)
- County coordinates: `us_county_coordinates_2025.csv` (or custom output path)
- Proximity outputs:
  - `nuclear_proximity_counts.csv`
  - `nuclear_coal_chemical_detail.csv`
  - `nuclear_proximity_summary.csv`
  - `county_coal_chemical_counts.csv`
  - `county_coal_chemical_summary.csv`
- Supporting downloads/cache: `downloads/`
- Data contract: `DATA_CONTRACT.md`
