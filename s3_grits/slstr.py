"""Read the SL_2_LST___ 1 km nadir grid without discarding rejected observations."""

from contextlib import nullcontext
from datetime import datetime
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree
from zipfile import ZipFile

import numpy as np
from netCDF4 import Dataset, date2num

from .grid import nearest

FLAGS = ("cloud_in", "bayes_in", "pointing_in", "confidence_in")
ANGLES = ("solar_zenith", "solar_azimuth", "sat_zenith", "sat_azimuth")
QA_REASONS = {
    1: "invalid_lst",
    2: "invalid_uncertainty",
    4: "exception",
    8: "cloud",
    16: "unfilled_cosmetic_or_pointing",
    32: "missing_time",
    64: "missing_flags",
}
UNITS = {
    "latitude": "degrees_north",
    "longitude": "degrees_east",
    "lst_k": "K",
    "uncertainty_k": "K",
    "time_us": "microseconds since 1970-01-01T00:00:00Z",
    "elevation_m": "m",
    "tie_distance_m": "m",
    "tcwv": "kg m-2",
    **dict.fromkeys(ANGLES, "degrees"),
    **dict.fromkeys(
        (
            *FLAGS,
            "exception",
            "biome",
            "ndvi",
            "fraction",
            "source_row",
            "source_col",
            "valid",
            "day",
            "pixel_time",
            "qa_reason",
        ),
        "1",
    ),
}


def _components(path, archive):
    if archive is None:
        return {f.name: f for f in path.glob("*.nc")}
    files = {}
    roots = set()
    for member in archive.infolist():
        name = PurePosixPath(member.filename)
        if name.suffix != ".nc":
            continue
        roots.add(name.parent)
        if len(roots) > 1 or name.name in files or member.file_size > 128 * 1024**2:
            raise ValueError("Expected one SLSTR granule with unique NetCDF members <=128 MiB")
        files[name.name] = member
    return files


def _open_nc(files, archive, name):
    if name not in files:
        raise ValueError(f"Missing SLSTR component {name}")
    if archive is not None:
        return Dataset(name, memory=archive.read(files[name]))
    return Dataset(files[name])


def _manifest_orbit(path, archive, files, name):
    if archive is None:
        manifest = path / "xfdumanifest.xml"
        if not manifest.exists():
            return None
        stream = manifest.open("rb")
    else:
        member = PurePosixPath(files["LST_in.nc"].filename).with_name("xfdumanifest.xml")
        if str(member) not in archive.namelist():
            return None
        stream = archive.open(str(member))
    with stream:
        data = stream.read(4 * 1024**2 + 1)
    if len(data) > 4 * 1024**2 or b"<!DOCTYPE" in data or b"\x00" in data:
        raise ValueError("Unexpected SAFE manifest format")
    try:
        root = ElementTree.fromstring(data)
    except ElementTree.ParseError as exc:
        raise ValueError("Invalid SAFE manifest") from exc
    product = root.findtext(".//{*}productName")
    if product is not None and product != name:
        raise ValueError("SAFE product name differs from input name")
    start = root.findtext(".//{*}orbitNumber[@type='start']")
    if start is not None and product is None:
        raise ValueError("SAFE orbit has no product identity")
    return int(start) if start is not None else None


def source_metadata(path):
    """Read the actual NetCDF baseline and record which components are available."""
    with nullcontext() if path.is_dir() else ZipFile(path) as archive:
        files = _components(path, archive)
        with _open_nc(files, archive, "LST_in.nc") as ds:
            name = path.name.removesuffix(".zip")
            if getattr(ds, "product_name", name) != name:
                raise ValueError("LST product_name differs from input name")
            orbit = getattr(ds, "absolute_orbit_number", None)
            netcdf_orbit = int(orbit) if orbit is not None else None
            manifest_orbit = _manifest_orbit(path, archive, files, name)
            return {
                "components": sorted(files),
                "processing_baseline": getattr(ds, "processing_baseline", None),
                "ipf": getattr(ds, "source", None),
                "measurement_start": getattr(ds, "start_time", None),
                "measurement_end": getattr(ds, "stop_time", None),
                "netcdf_orbit": netcdf_orbit,
                "manifest_orbit": manifest_orbit,
                "orbit": manifest_orbit if manifest_orbit is not None else netcdf_orbit,
                "orbit_disagreement": (
                    netcdf_orbit != manifest_orbit
                    if None not in (netcdf_orbit, manifest_orbit)
                    else None
                ),
            }


def _float(values, dtype=np.float32):
    return np.ma.asarray(values, dtype=dtype).filled(np.nan)


def _locations(ds, suffix):
    lat = _float(ds[f"latitude_{suffix}"][:], np.float64)
    lon = _float(ds[f"longitude_{suffix}"][:], np.float64)
    if lat.ndim != 2 or lat.shape != lon.shape:
        raise ValueError("Inconsistent SLSTR geolocation shapes")
    return lat, lon, (np.abs(lat) <= 90) & (np.abs(lon) <= 180)


def _times(var, rows, height):
    if var.shape != (height,) or not var.units.startswith("microseconds since "):
        raise ValueError(f"Expected per-row UTC microseconds in {var.name}")
    epoch = int(date2num(datetime(1970, 1, 1), var.units))
    return np.ma.asarray(var[:], dtype=np.int64)[rows] - epoch


def _pixel_times(out, ds, indices, sample):
    """Apply the Land User Handbook section 8.2.6 timing equation where inputs exist."""
    fields = {
        "Nadir_Minimal_ts_i",
        "Nadir_First_scan_i",
        "SCANSYNC",
        "NADIR_FIRST_PIXEL_i",
        "PIXSYNC_i",
    }
    if not fields <= ds.variables.keys():
        return
    row = out["source_row"]
    initial = _times(ds["Nadir_Minimal_ts_i"], row, len(ds.dimensions["rows"]))
    first = np.ma.asarray(ds["Nadir_First_scan_i"][:], dtype=np.int64)[row]
    scan = sample(indices["scan_in"]).astype(np.float64)
    pixel = sample(indices["pixel_in"]).astype(np.float64)
    scan_us, pixel_us, offset = (
        _float(ds[name][...], np.float64).item()
        for name in ("SCANSYNC", "PIXSYNC_i", "NADIR_FIRST_PIXEL_i")
    )
    # Unknown timing conventions fall back to the row timestamp.
    if not (290000 < scan_us < 310000 and 80 <= pixel_us <= 83):
        return
    delta = scan - first
    increment = delta * scan_us + (pixel + offset) * pixel_us
    # A full SLSTR mirror rotation contains 3670 one-kilometre samples.
    usable = (
        (initial > 0)
        & (delta >= 0)
        & (pixel >= 0)
        & (pixel + offset >= 0)
        & (pixel + offset < 3670)
    )
    if "Nadir_Last_scan_i" in ds.variables:
        usable &= scan <= ds["Nadir_Last_scan_i"][:][row]
    usable = np.ma.filled(usable & np.isfinite(increment), False)
    out["time_us"][usable] = initial[usable] + np.rint(increment[usable]).astype(np.int64)
    out["pixel_time"] = usable


def _geometry(out, open_nc):
    with open_nc("geodetic_tx.nc") as ds:
        lat, lon, ok = _locations(ds, "tx")
    if not ok.any() or not out["latitude"].size:
        return
    # The tie grid is asymmetric relative to the image and can be offset along-track.
    idx, distance = nearest(lat[ok], lon[ok], out["latitude"], out["longitude"], 10_000)
    out["tie_distance_m"] = distance.astype(np.float32)
    matched = idx >= 0
    with open_nc("geometry_tn.nc") as ds:
        for field in ANGLES:
            var = ds[f"{field}_tn"]
            if var.shape != lat.shape:
                raise ValueError(f"Inconsistent tie-point shape in {var.name}")
            out[field][matched] = _float(var[:])[ok][idx[matched]]


def _quality(out):
    confidence = out["confidence_in"]
    bayes = out["bayes_in"]
    # Confidence bits 5/10/11 identify unfilled pixels, daylight, and twilight.
    known = (confidence > 0) & ((confidence & ((1 << 5) | (1 << 11))) == 0)
    out["day"] = np.where(known, (confidence >> 10) & 1, -1).astype(np.int8)
    reason = np.zeros(confidence.size, dtype=np.int16)
    reason[~np.isfinite(out["lst_k"]) | (out["lst_k"] <= 0)] |= 1
    reason[~np.isfinite(out["uncertainty_k"]) | (out["uncertainty_k"] < 0)] |= 2
    reason[out["exception"] > 0] |= 4
    cloud = ((bayes >= 0) & (bayes & 2 != 0)) | ((confidence >= 0) & (confidence & (1 << 14) != 0))
    reason[cloud] |= 8
    reject_bits = (1 << 5) | (1 << 8) | (1 << 15)
    reason[(confidence >= 0) & (confidence & reject_bits != 0)] |= 16
    reason[out["time_us"] < 0] |= 32
    reason[confidence == 0] |= 64
    for field in (*FLAGS, "exception"):
        reason[out[field] < 0] |= 64
    out["qa_reason"] = reason
    out["valid"] = reason == 0


def read_swath(
    path: Path, bounds: tuple[float, float, float, float] | None = None
) -> dict[str, np.ndarray]:
    """Select geolocated source pixels in inclusive W,S,E,N bounds, in row-major order."""
    path = Path(path)
    with nullcontext() if path.is_dir() else ZipFile(path) as archive:
        files = _components(path, archive)

        def open_nc(name):
            ds = _open_nc(files, archive, name)
            expected = path.name.removesuffix(".zip")
            if expected.endswith(".SEN3") and getattr(ds, "product_name", expected) != expected:
                ds.close()
                raise ValueError(f"Unexpected product_name in {name}")
            return ds

        with open_nc("geodetic_in.nc") as ds:
            lat, lon, select = _locations(ds, "in")
            if bounds is not None:
                w, s, e, n = bounds
                if not np.isfinite(bounds).all() or s > n:
                    raise ValueError("Expected finite west, south, east, north bounds")
                select &= (lat >= s) & (lat <= n)
                select &= (lon >= w) & (lon <= e) if w <= e else (lon >= w) | (lon <= e)
            row, col = np.nonzero(select)
            out = {
                "latitude": lat[select],
                "longitude": lon[select],
                "source_row": row.astype(np.int32),
                "source_col": col.astype(np.int32),
            }
            height, width = lat.shape
            del lat, lon, select
            for key in ("elevation_m", "ndvi", "fraction", "tcwv", *ANGLES, "tie_distance_m"):
                out[key] = np.full(row.size, np.nan, dtype=np.float32)
            out["biome"] = np.full(row.size, -1, dtype=np.int32)

            # netCDF4 indexes arrays orthogonally. Slice first, then pair row and column in NumPy.
            y = slice(row.min(), row.max() + 1) if row.size else slice(0, 0)
            x = slice(col.min(), col.max() + 1) if col.size else slice(0, 0)
            indices = row - y.start, col - x.start

            def sample(var, *, flags=False):
                if var.shape != (height, width):
                    raise ValueError(f"Inconsistent image shape in {var.name}")
                if flags:
                    # Collection 005 uses _FillValue=0 even for clear-sky Bayes flags.
                    var.set_auto_maskandscale(False)
                    raw = var[y, x][indices]
                    if raw.dtype.kind not in "iu":
                        raise ValueError(f"Expected integer codes in {var.name}")
                    values = raw.astype(f"u{raw.itemsize}", copy=False).astype(np.int32)
                    fill = getattr(var, "_FillValue", None)
                    if fill:
                        values[raw == fill] = -1
                    return values
                return _float(var[y, x][indices])

            if "elevation_in" in ds.variables:
                out["elevation_m"] = sample(ds["elevation_in"])

        with open_nc("LST_in.nc") as ds:
            for key, name in (("lst_k", "LST"), ("uncertainty_k", "LST_uncertainty")):
                if ds[name].units.lower() not in ("k", "kelvin"):
                    raise ValueError(f"Expected Kelvin in {name}")
                out[key] = sample(ds[name])
            out["exception"] = sample(ds["exception"], flags=True)

        with open_nc("flags_in.nc") as ds:
            for key in FLAGS:
                out[key] = sample(ds[key], flags=True)

        with open_nc("time_in.nc") as ds:
            out["time_us"] = _times(ds["time_stamp_i"], row, height).filled(-1)
            out["pixel_time"] = np.zeros(row.size, dtype=bool)
            if "indices_in.nc" in files:
                with open_nc("indices_in.nc") as indices_ds:
                    _pixel_times(out, ds, indices_ds, sample)

        if "LST_ancillary_ds.nc" in files:
            with open_nc("LST_ancillary_ds.nc") as ds:
                for name in ("NDVI", "fraction", "TCWV", "biome"):
                    if name in ds.variables:
                        out[name.lower()] = sample(ds[name], flags=name == "biome")
        if {"geodetic_tx.nc", "geometry_tn.nc"} <= files.keys():
            _geometry(out, open_nc)
        _quality(out)
        return out
