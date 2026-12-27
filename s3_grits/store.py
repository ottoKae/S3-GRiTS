"""Build immutable, relocatable batches from local SLSTR granules."""

import json
import os
from collections import defaultdict
from datetime import UTC, datetime
from hashlib import file_digest, sha256
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import zarr

from .cdse import parse_name
from .grid import LIMIT_M, RADIUS_M, Grid, nearest
from .slstr import QA_REASONS, UNITS, read_swath, source_metadata

SCHEMA = "s3-grits/lst/2"
GRID_UNITS = {**UNITS, "covered": "1", "source_id": "1", "distance_m": "m", "coincident_count": "1"}


def _hash(path):
    with path.open("rb") as f:
        return file_digest(f, "sha256").hexdigest()


def _identity(path):
    if path.is_file():
        return _hash(path)
    digest = sha256()
    files = sorted(path.glob("*.nc")) + list(path.glob("xfdumanifest.xml"))
    if not files:
        raise ValueError(f"No NetCDF inputs in {path.name}")
    for f in files:
        if f.is_symlink():
            raise ValueError("Symlink product components are not supported")
        digest.update(f"{f.name}\t{_hash(f)}\n".encode())
    return digest.hexdigest()


def _sources(paths, inventory):
    index = {item["name"]: item for item in inventory or []}
    sources = {}
    for path in map(Path, paths):
        fields = parse_name(path.name)
        name = path.name.removesuffix(".zip")
        if name in sources or path.is_symlink() or not path.exists():
            raise ValueError(f"Duplicate, linked or missing input {name}")
        record = index.get(name, {})
        info = {k: record.get(k) for k in ("id", "direction", "processor")}
        fingerprint = _identity(path)
        info.update(source_metadata(path))
        if record.get("orbit") is not None:
            orbit = int(record["orbit"])
            if info["orbit"] not in (None, orbit):
                raise ValueError(
                    "Inventory orbit disagrees with the SAFE or standalone NetCDF orbit"
                )
            info["orbit"] = orbit
        for field in ("start", "end"):
            if field in record:
                precise = datetime.fromisoformat(record[field])
                rounded = datetime.fromisoformat(fields[field])
                if abs((precise - rounded).total_seconds()) > 1:
                    raise ValueError("Inventory time disagrees with the product name")
                fields[field] = record[field]
        sources[name] = (
            path,
            dict(
                fields,
                **info,
                name=name,
                sha256=fingerprint,
                storage="zip" if path.is_file() else "directory",
            ),
        )
    if not sources or (
        inventory is not None and (index.keys() != sources.keys() or len(index) != len(inventory))
    ):
        raise ValueError("Expected nonempty inputs matching the complete inventory")
    # Keep the newest baseline for each orbital frame, independent of filesystem order.
    frames = {}
    for path, meta in sources.values():
        key = tuple(meta[k] for k in ("platform", "cycle", "relative_orbit", "frame"))
        rank = meta["baseline"], meta["created"], meta["name"]
        if key not in frames or rank > frames[key][0]:
            frames[key] = rank, path, meta
    groups = defaultdict(list)
    for key, (_, path, meta) in sorted(frames.items()):
        groups[key[:3]].append((path, meta))
    return sorted(groups.values(), key=lambda group: min(m["start"] for _, m in group))


def regrid(swath, grid):
    """Map once per overpass, using all geolocated pixels including cloudy ones."""
    lat, lon = np.meshgrid(grid.lat, grid.lon, indexing="ij")
    # A cosmetic copy can be at the exact coordinates of the original observation.
    # Resolve these ties by provenance only, without consulting temperature or cloud QA.
    y, x = swath["latitude"], swath["longitude"]
    cosmetic = (swath["confidence_in"] & 256) != 0
    order = np.lexsort((swath["source_col"], swath["source_row"], swath["source_id"], cosmetic))
    _, starts, counts = np.unique(
        np.column_stack((y[order], x[order])), axis=0, return_index=True, return_counts=True
    )
    reps = order[starts]
    ids, dist = nearest(y[reps], x[reps], lat.ravel(), lon.ravel(), LIMIT_M)
    covered = ids >= 0
    tied = np.full(ids.shape, -1, dtype=np.int32)
    tied[covered] = counts[ids[covered]]
    ids[covered] = reps[ids[covered]]
    out = {
        "covered": covered.reshape(lat.shape),
        "distance_m": dist.reshape(lat.shape),
        "coincident_count": tied.reshape(lat.shape),
    }
    for name, values in swath.items():
        fill = {"b": False, "f": np.nan, "i": -1}[values.dtype.kind]
        arr = np.full(ids.shape, fill, dtype=values.dtype)
        arr[covered] = values[ids[covered]]
        out[name] = arr.reshape(lat.shape)
    return out


def _write_arrays(group, data, i, count):
    for name, array in data.items():
        if i == 0:
            attrs = {"units": GRID_UNITS[name], "coordinates": "lat lon sensing_start platform"}
            if name == "time_us":
                attrs["missing_value"] = -1
            if name == "qa_reason":
                attrs.update(
                    flag_masks=list(QA_REASONS), flag_meanings=" ".join(QA_REASONS.values())
                )
            if name == "day":
                attrs.update(flag_values=[-1, 0, 1], flag_meanings="unknown night day")
            group.create_array(
                name,
                shape=(count, 100, 100),
                chunks=(1, 100, 100),
                dtype=array.dtype,
                dimension_names=("observation", "y", "x"),
                attributes=attrs,
            )
        group[name][i] = array


def _files(root):
    return {
        p.relative_to(root).as_posix(): _hash(p)
        for p in sorted(root.rglob("*"))
        if p.is_file() and p != root / "checksums.json"
    }


def _coordinates(catalog):
    epoch = datetime(1970, 1, 1, tzinfo=UTC)
    for boundary in ("start", "end"):
        dates = [datetime.fromisoformat(row[boundary]) - epoch for row in catalog]
        values = np.array(
            [(d.days * 86400 + d.seconds) * 1000000 + d.microseconds for d in dates], dtype=np.int64
        )
        yield f"sensing_{boundary}", values, {"units": UNITS["time_us"]}
    platforms = np.array([{"S3A": 1, "S3B": 2}[r["platform"]] for r in catalog], dtype=np.int8)
    yield "platform", platforms, {"flag_values": [1, 2], "flag_meanings": "S3A S3B"}


def validate(root, raw=None):
    """Re-read all file hashes and check catalog, masks and observation geometry."""
    root = Path(root)
    expected = json.loads((root / "checksums.json").read_text(encoding="utf-8"))
    if _files(root) != expected:
        raise ValueError("Batch files differ from the completed checksums")
    z = zarr.open_group(str(root / "cube.zarr"), mode="r")
    cat = pq.ParquetFile(root / "catalog.parquet").read().to_pylist()
    if not cat or z.attrs["schema"] != SCHEMA or z.metadata.zarr_format != 3:
        raise ValueError("Invalid or empty S3-GRiTS cube")
    grid = Grid(*z.attrs["bounds"][:2])
    sources = pq.ParquetFile(root / "sources.parquet").read().to_pylist()
    if len(sources) != len(z.attrs["inputs"]):
        raise ValueError("Incomplete source table")
    for sid, (src, original) in enumerate(zip(sources, z.attrs["inputs"], strict=True)):
        if src["source_id"] != sid or any(src[k] != v for k, v in original.items()):
            raise ValueError("Source metadata mismatch")
    for name, expected_values, _ in _coordinates(cat):
        np.testing.assert_array_equal(z[name][:], expected_values)
    for axis in ("lat", "lon"):
        np.testing.assert_array_equal(z[axis][:], getattr(grid, axis))
    arrays = {k: z[k] for k in GRID_UNITS}
    for name, arr in arrays.items():
        if arr.shape != (len(cat), 100, 100) or arr.attrs["units"] != GRID_UNITS[name]:
            raise ValueError(f"Invalid shape or units for {name}")
    for i, row in enumerate(cat):
        covered, valid = arrays["covered"][i], arrays["valid"][i]
        if (
            row["observation"] != i
            or row["covered"] != covered.sum()
            or row["valid"] != valid.sum()
            or row["grid"] != grid.id
        ):
            raise ValueError("Catalog mismatch")
        np.testing.assert_array_equal(valid, covered & (arrays["qa_reason"][i] == 0))
        dist = arrays["distance_m"][i]
        np.testing.assert_array_equal(covered, np.isfinite(dist) & (dist <= LIMIT_M))
        np.testing.assert_array_equal(covered, arrays["coincident_count"][i] > 0)
        if not np.isfinite(arrays["lst_k"][i][valid]).all():
            raise ValueError("Valid temperatures must be finite")
        if raw is not None:
            _replay(Path(raw), root, grid, row, sources, arrays)
    return {
        "observations": len(cat),
        "covered": sum(r["covered"] for r in cat),
        "valid": sum(r["valid"] for r in cat),
        "synthetic": z.attrs["synthetic"],
        "replayed": raw is not None,
    }


def _replay(raw, root, grid, row, sources, arrays):
    i = row["observation"]
    table = pq.ParquetFile(root / "native" / f"{i:06}.parquet").read()
    native = {k: table[k].to_numpy() for k in table.column_names}
    pos = 0
    for sid in row["source_ids"]:
        src = sources[sid]
        parse_name(src["name"])
        path = raw / (src["name"] + (".zip" if src["storage"] == "zip" else ""))
        if src["observation"] != i or _identity(path) != src["sha256"]:
            raise ValueError(f"Source mismatch for observation {i}")
        data = read_swath(path, grid.padded())
        stop = pos + src["pixels"]
        np.testing.assert_array_equal(native["source_id"][pos:stop], sid)
        for field, values in data.items():
            np.testing.assert_array_equal(native[field][pos:stop], values, err_msg=field)
        pos = stop
    if pos != table.num_rows:
        raise ValueError("Orphan native pixels")
    for key, values in regrid(native, grid).items():
        np.testing.assert_array_equal(arrays[key][i], values, err_msg=key)


def build(paths, root, grid, *, inventory=None, synthetic=False):
    """Build one immutable batch in a new directory, or verify a matching previous run."""
    root = Path(root).resolve()
    if os.name == "nt" and len(str(root).encode("utf-16-le")) // 2 > 158:
        raise ValueError("Choose a shorter Windows batch path (at most 158 UTF-16 code units)")
    groups = _sources(paths, inventory)
    provenance = [meta for group in groups for _, meta in group]
    if any("_SIM_O_NT_" in m["name"] for m in provenance):
        synthetic = True
    attrs = {
        "schema": SCHEMA,
        "synthetic": synthetic,
        "product": "SL_2_LST___",
        "timeliness": "NT",
        "grid": grid.id,
        "parent": grid.parent,
        "bounds": list(grid.bounds),
        "crs": "EPSG:4326",
        "step_degrees": 0.01,
        "sampling": "nearest centre before QA",
        "coincident_rule": "exact lon/lat: non-cosmetic first, then source ID, row and column",
        "distance_limit_m": LIMIT_M,
        "sphere_radius_m": RADIUS_M,
        "inputs": provenance,
        "native_units": UNITS,
        "missing": "NaN floats, -1 signed integers, false booleans. Check covered before valid.",
        "description": "Radiometric land surface temperature. No subsurface temperature estimates.",
    }
    if root.exists():
        prev = zarr.open_group(str(root / "cube.zarr"), mode="r")
        if any(prev.attrs.get(k) != v for k, v in attrs.items()):
            raise FileExistsError("Existing batch differs. Choose a new output directory.")
        return validate(root)
    root.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=root.parent, prefix=".s3-") as tmp:
        stage = Path(tmp) / "batch"
        (stage / "native").mkdir(parents=True)
        z = zarr.open_group(str(stage / "cube.zarr"), mode="w", zarr_format=3, attributes=attrs)
        for name, data, axis, unit in [
            ("lat", grid.lat, "y", "degrees_north"),
            ("lon", grid.lon, "x", "degrees_east"),
            ("observation", np.arange(len(groups)), "observation", "1"),
        ]:
            z.create_array(name, data=data, dimension_names=(axis,), attributes={"units": unit})
        catalog, sources = [], []
        for i, group in enumerate(groups):
            pieces, ids = [], []
            for path, meta in group:
                piece = read_swath(path, grid.padded())
                sid = len(sources)
                pieces.append(piece)
                ids.append(sid)
                piece["source_id"] = np.full(piece["valid"].shape, sid, dtype=np.int32)
                sources.append(dict(meta, source_id=sid, observation=i, pixels=len(piece["valid"])))
            native = {k: np.concatenate([piece[k] for piece in pieces]) for k in pieces[0]}
            pq.write_table(
                pa.table(native), stage / "native" / f"{i:06}.parquet", compression="zstd"
            )
            mapped = regrid(native, grid)
            _write_arrays(z, mapped, i, len(groups))
            catalog.append(
                {
                    "observation": i,
                    "grid": grid.id,
                    "platform": meta["platform"],
                    "cycle": meta["cycle"],
                    "relative_orbit": meta["relative_orbit"],
                    "source_ids": ids,
                    "start": min(m["start"] for _, m in group),
                    "end": max(m["end"] for _, m in group),
                    "covered": int(mapped["covered"].sum()),
                    "valid": int(mapped["valid"].sum()),
                }
            )
        if not any(r["covered"] for r in catalog):
            raise ValueError("No target cell within range of the input products")
        for name, values, info in _coordinates(catalog):
            z.create_array(name, data=values, dimension_names=("observation",), attributes=info)
        pq.write_table(pa.Table.from_pylist(catalog), stage / "catalog.parquet")
        pq.write_table(pa.Table.from_pylist(sources), stage / "sources.parquet")
        z.attrs["created_utc"] = datetime.now(UTC).isoformat()
        (stage / "checksums.json").write_text(json.dumps(_files(stage), indent=2), encoding="utf-8")
        summary = validate(stage)
        stage.rename(root)
    return summary
