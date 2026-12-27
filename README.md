# S3-GRiTS

[简体中文](README.zh-CN.md) · [Data access](DATA_ACCESS.md) · [Observation fields](docs/slstr.md) · [Cube layout](docs/cube.md) · [Queries](docs/queries.md)

Build local Sentinel-3 time series for any integer-degree land window. The first release candidate supports **Sentinel-3A/B SLSTR Level-2 land surface temperature**, non-time-critical `SL_2_LST___` products only.

Each batch preserves geolocated swath observations in Parquet and produces a separate 0.01° Zarr v3 cube. Start with the nearest source pixel and then apply the quality flags. Keep the original temperature and the reason for rejection. Query by target cell or area, split day and night and inspect the number of valid cells at every overpass.

## Try it offline

Use Python 3.11 or later in an isolated environment. Run from this repository. On Windows prefer a short working path. If you downloaded the [v0.1.0rc1 wheel](https://github.com/ottoKae/S3-GRiTS/releases/tag/v0.1.0rc1), replace the first command with `python -m pip install ./s3_grits-0.1.0rc1-py3-none-any.whl`.

```sh
python -m pip install .
s3-grits demo work/example
s3-grits validate work/example/batch --raw work/example/synthetic
```

Open `work/example/series.png` and compare `region.csv` with `point.csv`. These are **synthetic** temperatures. The example creates twelve small NetCDF granules with a deliberately cloudy daytime pass and reads them through the same pipeline as local products. Each demo needs a new output directory.

## Build a batch from public data

For one cell in Oklahoma, use southwest corner 98° W, 36° N. The interval includes June 1 and excludes June 2 in UTC. Inventory only lists products. Check the returned byte count before running the second command. The example caps the plan and cumulative product requests at 256 MiB, including retries.

```sh
s3-grits inventory --grid -98 36 --start 2023-06-01 --end 2023-06-02 work/plan.json
s3-grits download work/plan.json work/raw --max-mib 256
s3-grits build work/raw work/batch --plan work/plan.json
s3-grits validate work/batch --raw work/raw
s3-grits query work/batch work/point.csv --point -97.09 36.12
s3-grits query work/batch work/region.csv --bounds -97.20 36.05 -97.02 36.20 --plot work/region.png
```

The default Microsoft Planetary Computer route requests public assets using temporary signatures. Compare its inventory to the [official CDSE catalogue](docs/cdse.md) for your dates. CDSE downloads require an account. [Data access](DATA_ACCESS.md) explains the two providers, quotas and attribution.

For existing local products, place standard `.SEN3` folders or `.SEN3.zip` files directly inside a directory. Run `s3-grits build local-products work/local-batch --grid -98 36`. Leave the originals unchanged. A matching build rechecks the batch. For different dates, data or algorithm versions use a new batch and retain the earlier one.

## Read the result

```python
from pathlib import Path
import zarr
from s3_grits.query import query

batch = Path("work/example/batch")
cube = zarr.open_group(batch / "cube.zarr", mode="r")
print(cube["lst_k"].shape, cube.attrs["bounds"])
print(query(batch, point=(-97.09, 36.12), phase="night")[0])
```

Use `covered` for spatial support and `valid` for analysis. A target value with `valid=False` may be finite. The source grid has nominal 1 km spacing on a moving swath. The fixed grid is derived. A finer output step cannot recover new detail.

SLSTR senses the radiating surface, which can include a vegetation canopy. These files contain **no subsurface soil temperature estimates**. Observation time, view and illumination geometry, uncertainty, flags and available ancillary vegetation and water-vapour data support later work with independent soil measurements.

## Development

See [validation and scope](docs/validation.md) and [security](SECURITY.md). S3-GRiTS software is available under the [MIT License](LICENSE). For Sentinel observations, derived products and attribution, follow the [data terms](DATA_ACCESS.md#attribution).
