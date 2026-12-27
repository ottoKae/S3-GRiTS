# Extract a land surface temperature time series

Use a completed batch directory containing `cube.zarr` and `catalog.parquet`. This example
assumes a grid with its southwest corner at 98° W, 36° N. Replace the directory, dates
and coordinates with those of your batch.

```python
from pathlib import Path
from s3_grits.query import export, query

cube = Path("work/batch")
rows = query(cube, bounds=(-97.6, 36.4, -97.4, 36.6),
             start="2023-06-01", end="2023-07-01")
export(rows, Path("outputs/region.csv"), Path("outputs/region.png"))

night = query(cube, point=(-97.5, 36.5), phase="night", platform="S3B")
export(night, Path("outputs/point.csv"))
```

## Select observations

- Omit both spatial options for the entire tile. A point selects its containing
  0.01° target cell. A box selects target cell centres. Coordinates are longitude,
  latitude in degrees, and box order is west, south, east, north. West and south
  edges are inclusive. East and north edges are exclusive. Use one tile per query.
- The UTC interval includes `start` and excludes `end`, applied to **overpass start**.
  Dates mean midnight UTC. ISO timestamps must have a timezone. Omit either limit
  for an open interval. `platform` accepts `all`, `S3A` and `S3B`.
- `phase="all"` returns a separate row for each illumination class present in the
  selection per overpass. Day and night come from the product flags. Unknown phase
  stays separate, including overpasses with no coverage. Selecting `day` or `night`
  restricts results to that known phase. Use `all` when auditing gaps.

## Interpret rows

| Columns | Meaning |
|---|---|
| `observation`, `platform`, `cycle`, `relative_orbit`, `start`, `end` | Catalog key, orbit identity and UTC sensing interval for the batch's contributing granules |
| `synthetic` | True for synthetic batches. Keep examples separate from observations |
| `west`, `south`, `east`, `north` | Outer edges of the selected target cells |
| `target_count` | All selected target cells, including cells without coverage |
| `covered_count`, `valid_count` | Matching targets in this phase before and after QA |
| `valid_fraction` | Valid count in this phase divided by target count |
| `time_utc` | Median observation time of valid targets, using the time precision available in the cube |
| `lst_k`, `lst_c` | Arithmetic mean of valid target temperatures in K and °C |
| `uncertainty_k` | Mean reported uncertainty of valid targets in K. No regional error propagation is applied |
| `status` | `ok`, `no_valid` for covered targets failing QA, or `no_coverage` |

Each target cell has equal weight. A single native pixel can supply several target
cells. Counts describe grid support and do not establish independent sample size.
Cloud screening can change the set of contributing cells between dates. Compare
`valid_fraction` alongside the temperature series. Source-level analysis can use
`source_id`, `source_row` and `source_col` in the cube and the native Parquet files.

Missing temperatures, times and uncertainties are blank in the CSV. The PNG plots
valid observations by phase on a UTC axis. Lines break at rejected observations of
that phase, explicit coverage gaps and intervals longer than 36 hours. The last
threshold is a display convention. Neither export interpolates observations or
invents overpasses absent from the catalog. Output paths must be new and outside
the batch to preserve its checksums.

The lower panel shows the fraction of selected target cells that pass QA for
each overpass, summing the selected phases if there is more than one. A cross
marks zero valid cells. Use CSV status and counts to distinguish lack of coverage
from rejection by the quality screen. A mean supported by only a few cells
may describe a different part of the region than the previous overpass.
