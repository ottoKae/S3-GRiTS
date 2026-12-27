# Batch and grid contract

## Spatial support

Select one 1° window with integer southwest corner `(west, south)` in degrees. The grid ID uses that corner, for example `N36_W098`. Its parent ID `N35_W100_5D` uses the next lower multiples of five. A parent is an addressing convention. The tool allocates just the requested 100 × 100 window.

In EPSG:4326 the centre of column `x` is `west + (x + 0.5)/100`. Row `y` has latitude `south + 1 - (y + 0.5)/100`. Indices start at zero. Longitude increases eastward and latitude decreases southward. Grid cells have unequal areas.

The native layer is a regional extract from the provider's geolocated, approximately 1 km SLSTR measurement grid. It includes a search margin, including across ±180° if necessary. Original NetCDF files remain the authority for packing, orphan pixels and unselected variables.

For each overpass, transform the native and target centres to unit vectors, find the nearest centre and convert chord length to arc length on a sphere of radius 6,371,008.8 m. Reject support beyond 1,000 m. This is an explicit sampling rule, not a footprint intersection or area average. It permits several targets to reference one input. Search across all available geolocated pixels before consulting QA, including masked temperatures and clouds. Keep independent masks for support (`covered`) and quality (`valid`).

### Coincident source centres

SLSTR can supply several image cells with exactly the same decoded longitude and latitude. The native layer retains all of them. Schema `s3-grits/lst/2` uses a single representative for each distinct location. Prefer the original over a cosmetic fill (confidence bit 8), then use ascending source ID, row and column. If every candidate is cosmetic the chosen copy still fails QA. No temperature, cloud status or quality result enters this decision. Distinct centres are never merged by a tolerance. `coincident_count` gives the number of source cells sharing the selected centre, or −1 outside coverage.

## Time and versions

Inventory windows select granule sensing start in UTC [start, end). Group frames by spacecraft, cycle and relative orbit. For repeated versions of one frame prefer the higher processing baseline and then the later creation date. Distinct frames within one pass compete in a single spatial search. Use short batches for a common region. A pass straddling two requested intervals can appear in both batches. Reconcile its source frames before combining time series.

An inventory provides precise sensing intervals, provider identifiers, orbit and direction when reported. Local imports use rounded product-name intervals. `time_us` is the observation time and `pixel_time` labels its precision. Neither catalog time nor local clock time defines day and night.

## Files in a completed batch

| Path | Content |
|---|---|
| `cube.zarr/` | Zarr v3, one array per field, dimensions `(observation, y, x)`, chunks `(1,100,100)` |
| `catalog.parquet` | One row per overpass, observation index, grid, platform, cycle, relative orbit, UTC interval, source IDs and target counts |
| `sources.parquet` | Product names, baseline, processing timestamp, source ID, input SHA-256, provider metadata, available NetCDF components and native pixel counts |
| `native/000000.parquet` etc. | Geolocated native cells for each observation in source order, including rejected pixels and the search margin |
| `checksums.json` | SHA-256 for every other file in this immutable batch, keyed by relative path |

Zarr includes `lat(y)`, `lon(x)`, `observation`, `sensing_start`, `sensing_end` and `platform` (1 for S3A and 2 for S3B). Coordinates `lat` and `lon` refer to **targets**. Arrays `latitude` and `longitude` refer to the **selected source**. The tuple `(source_id, source_row, source_col)` identifies the native cell. `distance_m` records the actual separation. Missing floats are NaN, missing signed integers are −1, and boolean masks default to false. Read `covered` before interpreting bit fields. See [source variables and QA](slstr.md).

Use `components` to distinguish omitted files from missing observations. For example, an NDVI value can be missing even when `LST_ancillary_ds.nc` was downloaded. The LST file contributes its full `processing_baseline`, processor string `ipf`, absolute orbit and `measurement_start` / `measurement_end` when present. The measurement interval can differ slightly from the discovery interval. Use the latter for catalogue selection and per-cell times for observation matching.

The absolute orbit in the LST header can differ from the SAFE product's starting orbit. Keep both `netcdf_orbit` and `manifest_orbit`. The nullable `orbit_disagreement` flag is set only when both values are available. The product-level `orbit` uses the SAFE start when present, otherwise the NetCDF value. An inventory must agree with that product-level orbit. Without either field the inventory can supply it. Overpass grouping uses the platform, cycle and relative orbit in the product name.

For directories the input digest covers the ordered list of `*.nc` files followed by `xfdumanifest.xml` when present. Each entry is UTF-8 filename, tab, lowercase file SHA-256, LF. ZIP inputs use the archive SHA-256. Hashes detect unintended changes. Preserve the original inventory and checksums separately for audits.

## Read and validate

```python
import xarray as xr

with xr.open_zarr("work/example/batch/cube.zarr", consolidated=False) as ds:
    temperature = ds.lst_k.where(ds.valid)
    print(temperature.isel(observation=0).mean().item())
```

Install the development extra for xarray. Standard `validate` checks hashes, structure, coordinates, sources, counts, distances and masks. With `--raw` it rechecks the input files, decodes every native field and recomputes each target for comparison. Replay verifies reproducibility within this implementation. It cannot establish scientific accuracy independently.

A new batch is written and verified in a sibling temporary directory before promotion. Repeated builds reuse matching, verified outputs. Changed inputs require a new name. Keep one writer per batch. Do not place reports or plots inside it. Windows preflight limits the absolute batch path to 158 UTF-16 code units to allow room for temporary Zarr names.
