<p align="center"><img src="assets/logo.svg" width="164" alt="S3-GRiTS · Satellite orbit around the sun, terrain and a thermometer"></p>
<p align="center">
  <strong>A local Sentinel-3 surface temperature cube.</strong><br>
  <em>Follow day and night over years.</em>
</p>
<p align="center"><strong>English</strong> | <a href="README.zh-CN.md">简体中文</a></p>
<p align="center">
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&amp;logoColor=white" alt="Python 3.11+"></a>
  <a href="#quick-start"><img src="https://img.shields.io/badge/CLI-s3--grits-FE7402" alt="s3-grits CLI"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-GRiTS%20NC%201.0-226476" alt="GRiTS Noncommercial Software License 1.0"></a>
</p>
<p align="center">
  <a href="docs/slstr.md"><img src="https://img.shields.io/badge/Sentinel--3-SLSTR%20L2-042566" alt="Sentinel-3 SLSTR L2"></a>
  <a href="docs/cube.md"><img src="https://img.shields.io/badge/Zarr-v3-117971" alt="Zarr v3"></a>
  <a href="docs/cube.md#files-in-a-completed-batch"><img src="https://img.shields.io/badge/Parquet-6B51A3" alt="Parquet"></a>
</p>

<p align="center"><a href="#surface-temperature-in-wuhan">Wuhan</a> · <a href="#products-and-variables">Products</a> · <a href="#data-cube-structure">Cube</a> · <a href="#data-quality-and-time-series">Quality</a><br>
<a href="#quick-start">Start</a> · <a href="#script-example">Script</a> · <a href="#ai-agent">AI Agent</a> · <a href="#documentation-and-citation">Docs</a></p>

---

🌡️ **[S3-GRiTS](https://github.com/ottoKae/S3-GRiTS)** tracks land surface temperature by pass in [GRiTS Data Cubes](https://github.com/ottoKae/GRiTS_Data_Cubes_Agent).<br>
🌍 Use Planetary Computer anonymously or sign in to [CDSE](DATA_ACCESS.md) for full products.<br>
📦 Save swath pixels in Parquet and gridded passes in Zarr v3.<br>
📈 Trace each mean to valid cells and source pixels.

## Surface temperature in Wuhan

In the Hankou window, the daytime median peaked at **42.1 °C in August 2022**. The night median was **31.9 °C**. The record spans May 2018 to November 2026.

<p align="center">
  <a href="assets/wuhan-lst-2018-2026.png">
    <picture>
      <source media="(max-width: 600px)" srcset="assets/wuhan-lst-2018-2026-mobile.png">
      <img src="assets/wuhan-lst-2018-2026.png" alt="Daytime surface temperatures in Wuhan in August 2022. The time series and heat strips for the 3 × 3 window in Hankou highlight the same month.">
    </picture>
  </a>
</p>

<p align="center"><a href="assets/wuhan-lst-2018-2026.png">Full size</a> · <a href="assets/wuhan-lst-2018-2026-mobile.png">Mobile view</a> · <a href="docs/usage.md#hankou-window-and-monthly-statistics">Window and time aggregation</a></p>

**Legend**　The map shows each cell’s median daytime temperature (°C) in August 2022. The curves cover only the **3 × 3 cells** in the white square. Orange shows 100 months with daytime estimates and blue shows 101 months with nighttime estimates. Each column of the heat strips represents one month. The three rows for each phase cover days 1–10, 11–20 and 21 through month end.

<details>
<summary>Data source, aggregation and gaps</summary>

- The time series uses a 3 × 3 window on the 0.01° CDSE Sentinel Hub service grid, centered on 114.255°E, 30.605°N. The city boundary provides geographic context.
- Each overpass needs at least two valid cells per phase to contribute an equally weighted mean. The curves and strips show medians of these means by month and by part of the month. Shading spans the 25th to 75th percentiles. In the highlighted month, 17 daytime and 12 nighttime overpasses qualified.
- No daytime pass qualified in February 2019. The service returned no scenes in March or April 2020. Gaps are left unfilled. The number of valid cells and overpasses varies over time.
- This figure uses a separate screen based on `CONFIDENCE`, the service mask, temperature and uncertainty. The local swath workflow also checks Bayesian cloud flags and retrieval exceptions. Coverage and monthly estimates can differ.
- Contains modified Copernicus Sentinel data 2018–2026, accessed through CDSE Sentinel Hub. [Data terms and attribution](DATA_ACCESS.md#attribution)

</details>

## Products and variables

Sentinel-3A and Sentinel-3B provide the non-time-critical (NTC) SLSTR Level-2 land surface temperature product **`SL_2_LST___`**. The nadir swath has a nominal sampling interval of about 1 km. The radiating surface may be a vegetation canopy. LST cannot directly measure air temperature or soil temperature at 5 cm depth.

| Source file | Measurements retained |
| --- | --- |
| `LST_in.nc` | `lst_k` is surface temperature and `uncertainty_k` is total uncertainty, both in K. `exception` records retrieval flags. |
| `geodetic_in.nc` | `latitude` and `longitude` locate the source center in degrees. `lat` and `lon` locate the target. |
| `flags_in.nc` | Cloud, Bayesian cloud, pointing and confidence flags. `day` is 1 for day, 0 for night and −1 for unclassified. |
| `time_in.nc` | `time_us` counts UTC microseconds since 1970. `pixel_time` distinguishes reconstructed pixel times from row times. |

[Optional fields and flag definitions](docs/slstr.md) cover NDVI, vegetation fraction, water vapor and viewing geometry. Check flags and masks across processing baselines.

## Data cube structure

**Target grid reference**　An integer southwest corner in EPSG:4326 anchors a 1° × 1° tile. `N36_W098` starts at 98°W, 36°N. It contains 100 × 100 cells at 0.01° spacing, with rows increasing south and columns east. Cell area varies with latitude.

<p align="center">
  <a href="assets/swath-cube.svg">
    <picture>
      <source media="(max-width: 600px)" srcset="assets/swath-cube-mobile.svg">
      <img src="assets/swath-cube.svg" width="100%" alt="Offline simulation. Each pass uses the closest center within 1,000 m before screening. The first mean uses 189 of 200 cells.">
    </picture>
  </a>
</p>

The diagram uses the [offline simulation](#quick-start). Each pass first selects the nearest source center within 1,000 m, then checks quality. A cloudy match leaves a gap. Several cells can share a source pixel.

- **Trace a value.** `native/*.parquet` keeps regional swath records, including rejected pixels. Look up `source_id`, `source_row` and `source_col` together.
- **Stack passes.** `cube.zarr` has axes `(observation, y, x)` and chunks `(1, 100, 100)`. Spacecraft, cycle and relative orbit group frames from one pass.
- **Extend the record.** `catalog.parquet` lists passes and `sources.parquet` lists inputs. Reuse a verified batch for identical inputs. Write new dates to another batch and check boundary passes for duplicates. [Grid and files](docs/cube.md)

## Data quality and time series

The time filter uses UTC pass start. Product flags separate day and night. Each row reports the median acquisition time of valid cells (`time_utc`) and their equally weighted mean temperature in °C (`lst_c`). `valid_fraction` divides valid cells in that phase by **all selected cells**.

| Query status | Interpretation |
| --- | --- |
| `ok` | Check `covered` and then `valid`. A numeric `lst_k` alone does not establish quality. |
| `no_valid` | Matched cells failed screening. Check `qa_reason` for clouds, timing or retrieval problems. |
| `no_coverage` | No source matched the selection. Leave both types of gaps blank. Zero °C is a temperature. |

**How much of the region does a mean represent?** In an archived Sentinel-3A daytime pass on June 1, 2023, all 200 cells in the rectangle below had coverage. Only 28 (14%) passed screening. The mean describes those 28. The Wuhan figure uses a separate service grid and monthly summaries. Day and night medians come from different sets of passes.

## Quick start

From the root of this [source checkout](https://github.com/ottoKae/S3-GRiTS), work in an isolated Python 3.11+ environment. Use a short working path on Windows. Once installed, the demo runs offline without a data provider account.

```sh
python -m pip install .
s3-grits demo work/example
s3-grits validate work/example/batch --raw work/example/synthetic
```

Open `work/example/series.png` and compare `region.csv` with `point.csv` in the same directory. The demo simulates 12 overpasses, including one fully cloudy daytime pass. Look for `observations: 12`, `synthetic: true` and `replayed: true` in the validation report. Use a fresh directory for each demo.

[Inventory and budget](docs/usage.md#data-access-and-downloads) · [Build from a plan](docs/usage.md#build-a-cube) · [Import local SEN3](docs/usage.md#use-local-products) · [Hankou monthly statistics](docs/usage.md#hankou-window-and-monthly-statistics)

## Script example

Use the demo batch. Query one cell at night, then print each daytime pass for a fixed box given in west, south, east, north order.

```python
from pathlib import Path

import zarr
from s3_grits.query import query

batch = Path("work/example/batch")
cube = zarr.open_group(batch / "cube.zarr", mode="r")
print(cube["lst_k"].shape, cube.attrs["bounds"])
rows = query(batch, point=(-97.065, 36.665), phase="night")
print(rows[0]["time_utc"], rows[0]["lst_c"], rows[0]["status"])

box = (-97.20, 36.60, -97.00, 36.70)
for row in query(batch, bounds=box, phase="day"):
    print(row["start"], row["status"], row["valid_count"], row["lst_c"])
```

The simulated array has shape `(12, 100, 100)`. Five of six daytime passes have valid values. June 1 gives **24.26 °C** (189/200 cells, 94.5%). Cloud covers the region on June 3, leaving `no_valid`. [Export CSV and a plot from the CLI](docs/usage.md#query-a-time-series).

## AI Agent

After installation, a terminal agent can use `s3-grits` directly. This [inventory check](docs/usage.md#data-access-and-downloads) queries the network and writes only a new plan. Confirm the budget separately before downloads.

> Use S3-GRiTS to inventory June 1, 2023 UTC for the 1° tile with its southwest corner at 98°W, 36°N. Use the default provider and write a new inventory only. Report the product count, total MiB and whether the total exceeds 256 MiB. Do not download products or read credentials.

## Documentation and citation

**[GRiTS Noncommercial Software License 1.0](LICENSE)**　Starting with `0.1.0rc2`, project-owned code is free for noncommercial research, teaching and personal projects. **Commercial use and paid delivery are prohibited**, including paid client work by universities, internal business use and paid APIs. Earlier versions and third-party materials retain their original terms.

[Workflow guide](docs/usage.md) · [Query fields](docs/queries.md) · [Issues](https://github.com/ottoKae/S3-GRiTS/issues)<br>
[Observation fields and quality](docs/slstr.md) · [Validation and development](docs/validation.md) · [Security](SECURITY.md) · [Data access and attribution](DATA_ACCESS.md#attribution)

Follow the [Copernicus data terms](DATA_ACCESS.md#attribution) for Sentinel observations and derived figures. Credit the data years, access provider and processing method.
