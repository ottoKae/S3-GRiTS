# SLSTR observation contract

The first adapter reads the **Sentinel-3A/B SLSTR Level-2 Land Surface Temperature**
product (`SL_2_LST___`). The provider's wide nadir measurement grid has approximately
1 km spacing and a geolocated centre for each cell. Retain the original SEN3 files
if you also need orphan samples, other ancillary variables or original packing.
The regional native table contains the selected image-grid cells, including pixels
rejected by quality control. Each record points back to a source, row and column.

## Source variables

`s3_grits.slstr.read_swath(path, bounds)` accepts a local SEN3 directory or a ZIP
with one granule. Each NetCDF member in a ZIP must be at most 128 MiB. Bounds are
inclusive west, south, east and north in degrees. West greater than east selects
across the antimeridian. Omit bounds for the full geolocated image. Invalid
geolocation is excluded. No overlap yields the same fields with zero rows.

| Required component | Output and interpretation |
|---|---|
| `geodetic_in.nc` | `latitude`, `longitude` in degrees, `elevation_m` above the reference ellipsoid when available. `source_row` and `source_col` are zero-based image indices. |
| `LST_in.nc` | `lst_k` and `uncertainty_k` are decoded LST and total estimated uncertainty in K. `exception` retains the retrieval flags. |
| `flags_in.nc` | `cloud_in`, `bayes_in`, `pointing_in` and `confidence_in` preserve the source bit patterns. Derived `day`, `qa_reason` and `valid` are explained below. |
| `time_in.nc` | `time_us` is UTC microseconds since 1970-01-01. `pixel_time` distinguishes acquisition timing from the row timestamp. |

NetCDF scale and offset are applied once to physical measurements. Missing floats
are NaN and missing integer observations are −1. Missing optional fields never
force a valid temperature to zero.

| Optional component | Output and spatial support |
|---|---|
| `indices_in.nc` | `scan_in` and `pixel_in` enable calculation of acquisition times using the timing annotations. |
| `LST_ancillary_ds.nc` | `ndvi`, fractional vegetation cover `fraction`, surface class code `biome` and total column water vapour `tcwv` in kg m⁻². Some inputs are ancillary estimates or climatologies. |
| `geodetic_tx.nc` with `geometry_tn.nc` | `solar_zenith`, `solar_azimuth`, `sat_zenith` and `sat_azimuth` in degrees. The adapter chooses the nearest geolocated tie point within 10 km on a sphere and records `tie_distance_m`. Tie points are spaced about 16 km across track and 1 km along track. Both files are needed. |

## Time and quality

Where the annotations permit it, `pixel_time=true` identifies a reconstructed
acquisition time. The calculation adds the scan offset times the scan period and
the within-scan pixel offset times the pixel period to the first scan's timestamp
for that row. The result is rounded to microseconds. Otherwise `pixel_time=false`
uses `time_stamp_i`, the time the sub-satellite point crossed the image row.
Missing row times remain −1 when reconstruction is unavailable. Granule start
time is never substituted for a pixel observation.

All bit numbers below start at zero. The confidence day bit (10) gives `day=1`
for daylight and `day=0` for night. Twilight (bit 11), unfilled or unavailable
classification gives −1. A twilight retrieval can still pass general LST QA.

For a geolocated source, `valid` means `qa_reason == 0`. For a target cell,
check `covered` first. Multiple rejection reasons can coexist.

| Mask value | Reason |
|---:|---|
| 1 | Missing, non-finite or non-positive LST |
| 2 | Missing, non-finite or negative total uncertainty |
| 4 | Nonzero retrieval exception |
| 8 | Probabilistic cloud flag (`bayes_in` bit 1, single moderate) or summary cloud (`confidence_in` bit 14) |
| 16 | Unfilled, cosmetically filled or summary pointing warning (confidence bits 5, 8, 15) |
| 32 | Missing observation time |
| 64 | Missing flag value or zero confidence word |

The probabilistic flag follows the SLSTR Land User Handbook. Additional checks
are S3-GRiTS screening choices. Generic threshold tests in `cloud_in` are retained
for sensitivity checks. Collection 005 labels zero as a fill value in the flags
file, although zero can indicate clear sky in `bayes_in`. Reading the words without
automatic masking preserves this distinction. A nonzero declared fill code is
represented as −1.

An accepted LST value describes thermal emission from the visible surface, which can
include water, snow, ice or the vegetation canopy. For future soil applications,
use the confidence flags and biome to define a study-specific surface mask.
Subsurface temperatures require independent observations and modelling.

## References

The [Copernicus Sentinel-3 document library](https://sentiwiki.copernicus.eu/web/s3-documents)
lists the *SLSTR Land User Handbook* (OMPC.ACR.HBK.002, issue 1.4,
sections 5 and 8.2.5–8.2.6) and *SLSTR Level 2 Land Product Data Format
Specification* (S3IPF.PDS.005.2, issue 2.10, sections 4 and 7.1.1).
The [SLSTR product page](https://sentiwiki.copernicus.eu/web/slstr-products)
describes the Collection 005 flags change.
