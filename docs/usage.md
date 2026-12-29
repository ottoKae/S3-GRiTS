# S3-GRiTS from inventory to time series

[Project home](../README.md) · [简体中文](usage.zh-CN.md)

Run from the same directory as the [offline demo](../README.md#quick-start). The first three sections follow the local swath workflow. The last section describes the independent Wuhan analysis.

| Goal | Start here |
|---|---|
| Explore the demo cube | [Query a time series](#query-a-time-series) |
| Preserve native pixels and quality flags for a region | [Check the inventory](#data-access-and-downloads), then [build a cube](#build-a-cube) |
| Import existing `.SEN3` directories or `.SEN3.zip` files | [Build from local products](#use-local-products) |
| Interpret the monthly example | [Hankou window and monthly statistics](#hankou-window-and-monthly-statistics) |

## Data access and downloads

| Source | Access and deliverable |
| --- | --- |
| Microsoft Planetary Computer | Default. Get selected NetCDF files and the manifest with anonymous temporary signatures. |
| [CDSE](https://dataspace.copernicus.eu/) | Browse the public Copernicus Data Space Ecosystem catalog. Complete product ZIPs require a CDSE access token. |

Start with one 1° tile in Oklahoma. Supply the longitude and latitude of its southwest corner. UTC intervals include the start date and exclude the end date. Write each inventory to a new file.

```sh
s3-grits inventory --grid -98 36 --start 2023-06-01 --end 2023-06-02 work/plan.json
```

Check `products` and `bytes` first. Intersecting product footprints do not guarantee clear observations. Run the download below only if the inventory contains products and fits the 256 MiB budget.

```sh
s3-grits download work/plan.json work/raw --max-mib 256
```

Rerun with the same plan and directory to reuse verified files. Partial transfers can resume when the provider and server support range requests. Keep partial files and the hidden budget ledger. Failed attempts and retries count toward the limit.

<details>
<summary>Provider options, authentication and transfer limits</summary>

- Add `--core` to the default inventory to request just four core NetCDF components and the manifest. Some ancillary fields will be unavailable. The downloader requires each Planetary Computer component to be smaller than 256 MiB.
- For complete products add `--provider cdse` to `inventory` and use a new plan and download directory. Compare versions and coverage across providers before choosing an archive.
- Follow the [authentication guide](../DATA_ACCESS.md) to put the appropriate short-lived token in the process environment variable `CDSE_ACCESS_TOKEN`. Keep passwords, client secrets and tokens out of Git and agent prompts.
- `--max-mib` caps both the planned size and cumulative product requests for that plan. Planetary Computer reserves the remaining bytes. CDSE reserves the entire ZIP. [Download and recovery details](cdse.md)

</details>

## Build a cube

Build from the reviewed inventory, then replay the raw inputs to verify the batch.

```sh
s3-grits build work/raw work/batch --plan work/plan.json
s3-grits validate work/batch --raw work/raw
```

Each batch covers a 1° × 1° window on a north-up EPSG:4326 grid of 100 × 100 cells at 0.01° spacing. Native SLSTR sampling is approximately 1 km. For each overpass, the builder selects the nearest source center within 1,000 m before checking quality. If clouds obscure that pixel, the grid preserves the flags and the time series shows a gap.

### Use local products

Put standard `.SEN3` directories or `.SEN3.zip` files directly inside `local-products/`. Adjust the southwest corner to match your region.

```sh
s3-grits build local-products work/local-batch --grid -98 36
s3-grits validate work/local-batch --raw local-products
```

### Inside a batch

| Path | Contents |
|---|---|
| `cube.zarr/` | Zarr v3 arrays of temperature, time, flags and matching distance by overpass, row and column |
| `native/*.parquet` | Regional swath pixels with coordinates and source indices, including rejected pixels |
| `catalog.parquet` | Platform, orbit, time interval and cell counts for each overpass |
| `sources.parquet` | Product names, processing baselines, components and input digests |
| `checksums.json` | SHA-256 checksums for all other files in the batch |

Repeating a build verifies and reuses a matching batch. Use a new batch directory for additional dates or product versions. Check boundary dates for duplicate overpasses before combining time series. See the [grid and storage guide](cube.md).

## Query a time series

Run these commands on the offline demo. The first selects one cell at night. The second computes daytime means over a 200-cell rectangle containing that point and plots temperature and valid coverage for each pass. For the downloaded example, replace `work/example/batch` with `work/batch`. Each export needs a new path outside the batch.

```sh
s3-grits query work/example/batch work/night.csv --point -97.065 36.665 --phase night
s3-grits query work/example/batch work/day.csv --bounds -97.20 36.60 -97.00 36.70 --phase day --plot work/day.png
```

`--point` takes longitude and latitude. `--bounds` selects cell centers in west, south, east, north order. Use `--platform S3B` to select one satellite. Regional means use valid cells only. Read `valid_fraction` alongside `lst_c`. A blank temperature with `no_valid` means no covered cell passed screening. With `no_coverage`, no source matched the selection. [Query rules and fields](queries.md)

[Check one pass in Python](../README.md#script-example)

## Hankou window and monthly statistics

The [Wuhan figure](../README.md#surface-temperature-in-wuhan) covers a 3 × 3 window of 0.01° cells centered on 114.255°E, 30.605°N. The edges span 114.24°E to 114.27°E and 30.59°N to 30.62°N. The CDSE Sentinel Hub service samples used in the figure have different quality fields from the native swath pixels available to this package.

1. Separate passes by the day flag. Check the service mask, `CONFIDENCE`, temperature and uncertainty. Average valid cells with equal weight if at least two qualify.
2. Take the monthly median of the pass means separately for day and night. In August 2022, 17 daytime passes and 12 nighttime passes contributed to medians of 42.1 °C and 31.9 °C.
3. From May 2018 through November 2026, 100 of 103 months qualified by day and 101 by night. Leave gaps where no value is available.

If you have a local batch whose southwest corner is 114°E, 30°N, use `--bounds 114.24 30.59 114.27 30.62` in the [query](#query-a-time-series) to select the same extent. Export `--phase day` and `--phase night` separately. Check `valid_count` and `valid_fraction`. Native products include retrieval exception codes, so the results may differ from this figure.
