# Sentinel-3 LST inventory and transfers

Use the [Copernicus Data Space Ecosystem (CDSE) OData catalogue](https://documentation.dataspace.copernicus.eu/APIs/OData.html) to estimate a transfer before committing storage or account quota. This example only reads public metadata.

```python
from s3_grits.cdse import discover

records = discover((-98, 36, -97, 37), "2024-06-01", "2024-07-01")
print(len(records), sum(r["size"] for r in records) / 2**30, "GiB")
```

Bounds follow west, south, east, north in geographic degrees. Split boxes at the antimeridian. The catalogue tests footprint intersection and filters by granule **sensing start** in UTC, including the first date and excluding the last. An intersecting footprint may contain no usable retrievals. For exact pixel-time cutoffs, include the preceding day's boundary granules and filter by observation time after decoding.

The [SLSTR product specification](https://sentiwiki.copernicus.eu/web/slstr-products) distinguishes non-time-critical (`NT`) products from near-real-time (`NR`). This implementation accepts operational or reprocessed S3A/B `SL_2_LST___` frames with `NT` timeliness. Within a platform, cycle, relative orbit and frame, the highest baseline wins, then the latest creation time, then the highest catalogue UUID. Adjacent frames remain separate inventory entries. The search follows CDSE pagination. Split long runs into shorter date ranges to stay within the service's skip limit.

Each record retains the full product name, UUID, catalogue sensing interval, platform, cycle, orbit, frame, baseline, processor version, direction, footprint, online status, storage path, download endpoint, byte count and catalogue checksums. Save the inventory with your run. Reprocessed products may change future searches.

## Download one complete product

Sign in to [CDSE](https://dataspace.copernicus.eu/) and follow the [official token instructions](https://documentation.dataspace.copernicus.eu/APIs/Token.html). Supply the short-lived access token through `CDSE_ACCESS_TOKEN` in the current process. Never include it in code, command arguments, inventories or issues. The client contacts the official HTTPS endpoint by UUID, ignores inventory-supplied URLs and disables redirects, environment proxies and implicit netrc credentials.

```python
from pathlib import Path
from s3_grits.cdse import download

record = next(r for r in records if r["online"])
archive = download(record, Path("work/raw"))
```

Use a short path and only one writer per product. Each transfer requests the entire frame, regardless of the size of the search box. To retry after interruption or token expiry, renew the token if needed and rerun the same call. A matching HTTP 206 range resumes the partial file. A complete HTTP 200 response restarts it. A redirect or inconsistent range fails without appending. Offline products require separate action at CDSE.

The client checks archive length, CDSE MD5, the expected LST member and ZIP CRCs before promoting `.zip.part` to `.zip`. It also verifies cached archives before reuse. The adjacent `.zip.json` records the product identity, endpoint, size, provider MD5, local SHA-256 and verification time. MD5 checks transfer integrity against the inventory. Keep the inventory from a trusted source. If verification fails, compare a fresh catalogue entry and put any suspect files aside before retrying. Existing completed archives are never replaced by a repair attempt.
