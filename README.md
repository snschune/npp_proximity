# U.S. Hazard Dataset Builder

CLI project to build a collated U.S. hazard/infrastructure dataset from public sources.

## Project Goal
1. Download hazard-related facilities and sites from authoritative public sources:
- Nuclear plants
- Coal plants
- Refineries
- Chemical plants
- LNG terminals
- Superfund sites
- Major mining sites
2. Normalize into one CSV with columns:
- `name`
- `unit`
- `category`
- `lat`
- `lon`
- `state`
- `source`
- `link`
3. Support downstream distance analysis and data verification workflows.

## Status
Current implementation covers:
- Source-specific loaders in `build_us_hazard_dataset.py`
- Dataset collation and cleaning to a single CSV
- Per-row provenance (`source`, `link`)
- Basic quality filtering and de-duplication

## Setup
1. Create a virtual environment.
2. Install project dependencies.

Using `conda` (fully reproducible):
```bash
conda env create -f environment.yml
conda activate harvard-npp-bs
```

Using `uv` (preferred):
```bash
uv venv
uv pip install pandas requests openpyxl beautifulsoup4 pyarrow
```

Using `pip`:
```bash
python -m venv .venv
source .venv/bin/activate
pip install pandas requests openpyxl beautifulsoup4 pyarrow
```

Optional geospatial dependencies (needed for Superfund and USMIN loaders):
```bash
pip install geopandas pyogrio
```

## CLI Usage
```bash
python build_us_hazard_dataset.py
```

Write to a custom output file:
```bash
python build_us_hazard_dataset.py ./us_hazard_sites.csv
```

## Examples
```bash
python build_us_hazard_dataset.py
python build_us_hazard_dataset.py outputs/us_hazard_sites.csv
```

## Output
- Main file: `us_hazard_sites.csv` (or path passed as first CLI arg)
- Supporting downloads: `downloads/`
- Data contract: `DATA_CONTRACT.md`
