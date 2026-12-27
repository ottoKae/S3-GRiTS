# Validation and release scope

Use a fresh environment, a short working path and a unique temporary test directory. From the repository, prepare the development environment with `python -m pip install ".[dev]"`. Select a new directory under `.test-tmp/` on every run.

```sh
ruff check s3_grits tests tools
ruff format --check s3_grits tests tools
python -c "from pathlib import Path; Path('.test-tmp').mkdir(exist_ok=True)"
python -m pytest -p no:cacheprovider --basetemp .test-tmp/check-001
python -m build
python tools/check_public.py
```

The local public-file check requires Git and a fresh `dist` containing one wheel and one source distribution. It examines candidate paths, including files already tracked despite ignore rules, and package contents. Manually inspect new source text, author email, commit history and licensing before publication. The cross-platform workflow uses only synthetic inputs and needs no data-service credentials.

## Engineering stages

| Stage | Evidence required |
|---|---|
| P0 | Review provider, data definition, grid and release boundary |
| P1 | Match provider inventories for the selected period, estimate bytes, verify transfers and interrupted retrievals |
| P2 | Compare NetCDF temperatures, uncertainty, clocks, masks and optional fields with source records |
| P3 | Check native and fixed-grid references, distance, counts, replay and idempotence |
| P4 | Export point and region series, verify day/night and missing observations, inspect the plot |
| P5 | Run the small real-data acceptance below, preserve an independent local report |

## Reproducible pilot

Use the [data access commands](../DATA_ACCESS.md) to inventory both providers for June 2023 in `N36_W098`. Use a new private run directory. Compare product names, exact UTC intervals and orbit numbers. Record mismatches and investigate before downloading. Inspect estimates and available disk space. A 1° request can still require several GiB. Choose the approved limit for `--max-mib`. Keep raw assets, plans and receipts together.

For a smaller pilot, retain all passes and sample the optional fields across the month. The code below uses four evenly spaced products per platform and orbit direction, including both endpoints. It takes the rest from the same inventory with only the core components. Keep the original full inventory unchanged.

```python
import json
from collections import defaultdict
from pathlib import Path
import numpy as np
from s3_grits.planetary import CORE

plan = json.loads(Path("work/pc.json").read_text(encoding="utf-8"))
groups = defaultdict(list)
for i, item in enumerate(plan["products"]):
    groups[item["platform"], item["direction"]].append(i)
keep = set()
for indices in groups.values():
    for idx in np.linspace(0, len(indices)-1, min(4, len(indices)), dtype=int):
        keep.add(indices[idx])
for i, item in enumerate(plan["products"]):
    if i not in keep:
        item["assets"] = [a for a in item["assets"] if a["file"] in CORE]
        item["size"] = sum(a["size"] for a in item["assets"])
print(sum(item["size"] for item in plan["products"]), "bytes")
with Path("work/pilot.json").open("x", encoding="utf-8") as stream:
    json.dump(plan, stream, indent=2)
```

The command below allows up to 1,920 MiB of product requests for this plan, including retries. Review the estimate before starting. Use a fresh destination for the pilot, then replay the sources and repeat the build to verify reuse.

```sh
s3-grits download work/pilot.json work/raw --max-mib 1920
s3-grits build work/raw work/batch --plan work/pilot.json
s3-grits validate work/batch --raw work/raw
s3-grits build work/raw work/batch --plan work/pilot.json
s3-grits query work/batch work/full.csv --plot work/series.png
s3-grits query work/batch work/stillwater.csv --point -97.09 36.12
s3-grits query work/batch work/area.csv --bounds -97.20 36.05 -97.02 36.20
```

The point is near [Stillwater, Oklahoma](https://www.ncei.noaa.gov/access/crn/station-listing). It provides a reproducible location only. No ground data are ingested. Report days with granules, days with valid estimates, day/night counts by platform, coverage and QA rejections. Inspect decoded values against independently scaled source pixels and the source flag metadata. Review unexpected temperature ranges, time offsets and unavailable ancillary fields. Include data baseline, software version, file hashes and all failed checks. A passing synthetic test, populated inventory or successful replay alone cannot establish physical accuracy.

## Public boundary

Only the Python package, source tests, development configuration, documentation and public checks belong in Git. Keep observations, coordinates tied to private work, downloaded manifests, exports, diagnostics, credentials, web viewers and soil studies outside the public tree. No push, data publication, account registration or remote CI execution is part of local validation.
