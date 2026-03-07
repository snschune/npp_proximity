# Data Contract: U.S. Hazard Dataset

## Output File
- Default output: `us_hazard_sites.csv`
- One record per facility/site observation from a source loader.

## Required Columns
1. `name`
2. `unit`
3. `category`
4. `lat`
5. `lon`
6. `state`
7. `source`
8. `link`

## Column Definitions
- `name`: Facility/site name from source.
- `unit`: Unit/reactor/train identifier when available; otherwise `""`.
- `category`: Canonical category label.
- `lat`: Latitude in decimal degrees.
- `lon`: Longitude in decimal degrees.
- `state`: USPS 2-letter state/territory code when available; otherwise `""`.
- `source`: Short source system label (for provenance).
- `link`: Landing/download URL for the source used.

## Allowed Category Values
- `nuclear`
- `coal`
- `refinery`
- `chemical`
- `lng_terminal`
- `superfund`
- `mine`

## Validation Rules
1. Schema order is fixed as listed above.
2. `name`, `category`, `lat`, `lon`, `source`, and `link` must be present.
3. `unit` is allowed to be empty string.
4. `state` must be either:
- a 2-letter uppercase USPS-style code, or
- empty string when source state is unavailable/unmappable.
5. `lat` and `lon` must parse as numeric.
6. Geographic quality filter for U.S.-focused dataset:
- `lat` between `15` and `75`
- `lon` between `-180` and `-50`
7. De-dup key:
- `name`, `unit`, `category`, `lat`, `lon`, `state`, `source`
