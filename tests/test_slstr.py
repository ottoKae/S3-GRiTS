from pathlib import Path
from zipfile import ZipFile

import numpy as np
import pytest
from netCDF4 import Dataset

from s3_grits.slstr import UNITS, read_swath


def write_fixture(path: Path, *, auxiliary=True):
    """Small synthetic SLSTR-like files for reader tests, including packed integers."""
    path.mkdir()

    def dataset(name, ncols=3):
        ds = Dataset(path / f"{name}.nc", "w")
        ds.createDimension("rows", 2)
        ds.createDimension("columns", ncols)
        return ds

    grid = ("rows", "columns")
    with dataset("geodetic_in") as ds:
        for name, raw in (
            ("latitude_in", [[20000] * 3, [10000] * 3]),
            ("longitude_in", [[10000, 20000, 30000]] * 2),
        ):
            var = ds.createVariable(name, "i4", grid, fill_value=-2147483648)
            var[:] = raw
            var.scale_factor = 1e-6
        ds.createVariable("elevation_in", "i2", grid)[:] = 42
    with dataset("LST_in") as ds:
        for name, offset, raw in (
            ("LST", 290.0, [[0, -100, 500], [5000, -32768, 3000]]),
            ("LST_uncertainty", 0.0, [[250, 255, 260], [265, 256, -32768]]),
        ):
            var = ds.createVariable(name, "i2", grid, fill_value=-32768)
            var[:] = raw
            var.setncatts({"scale_factor": 0.002, "add_offset": offset, "units": "K"})
        ds.createVariable("exception", "i2", grid)[:] = [[0, 0, 655], [0, 0, 0]]
    with dataset("time_in") as ds:
        var = ds.createVariable("time_stamp_i", "i8", "rows", fill_value=-(2**63))
        var[:] = [757382400123456, 757382400273445]
        var.units = "microseconds since 2000-01-01T00:00:00Z"
    with dataset("flags_in") as ds:
        ds.createVariable("cloud_in", "u2", grid, fill_value=0)[:] = 32
        ds.createVariable("bayes_in", "u1", grid, fill_value=0)[:] = [[0, 3, 1], [0, 2, 0]]
        ds.createVariable("pointing_in", "u1", grid, fill_value=0)[:] = 0
        ds.createVariable("confidence_in", "u2", grid, fill_value=0)[:] = [
            [1032, 8, 2056],
            [8, 32776, 8],
        ]
    if auxiliary:
        with dataset("LST_ancillary_ds") as ds:
            ds.createVariable("biome", "u1", grid)[:] = 110
            ds.createVariable("TCWV", "f4", grid)[:] = 12.5
            ds.createVariable("NDVI", "f4", grid)[:] = 0.5
            ds.createVariable("fraction", "f4", grid)[:] = 0.7
        with dataset("geodetic_tx", 1) as ds:
            ds.createVariable("latitude_tx", "f8", grid)[:] = [[0.01], [0.02]]
            ds.createVariable("longitude_tx", "f8", grid)[:] = 0.01
        with dataset("geometry_tn", 1) as ds:
            for var in ("solar_zenith", "solar_azimuth", "sat_zenith", "sat_azimuth"):
                ds.createVariable(f"{var}_tn", "f4", grid)[:] = [[30], [60]]
    return path


def test_scale_qa_time_and_geolocated_angles(tmp_path):
    data = read_swath(write_fixture(tmp_path / "test.SEN3"))
    assert data.keys() == UNITS.keys()
    assert all(array.shape == (6,) for array in data.values())
    np.testing.assert_array_equal(data["source_row"], [0, 0, 0, 1, 1, 1])
    np.testing.assert_array_equal(data["source_col"], [0, 1, 2, 0, 1, 2])
    np.testing.assert_allclose(data["lst_k"], [290, 289.8, 291, 300, np.nan, 296])
    np.testing.assert_allclose(data["uncertainty_k"], [0.5, 0.51, 0.52, 0.53, 0.512, np.nan])
    np.testing.assert_array_equal(data["qa_reason"], [0, 8, 4, 0, 1 | 8 | 16, 2])
    np.testing.assert_array_equal(data["valid"], [True, False, False, True, False, False])
    np.testing.assert_array_equal(data["day"], [1, 0, -1, 0, 0, 0])
    np.testing.assert_array_equal(data["bayes_in"], [0, 3, 1, 0, 2, 0])
    np.testing.assert_array_equal(data["solar_zenith"], [60, 60, 60, 30, 30, 30])
    assert data["tie_distance_m"][2] == pytest.approx(2223.9, abs=0.1)
    assert data["time_us"][0] == 1704067200123456
    assert data["time_us"][-1] == 1704067200273445
    assert not data["pixel_time"].any()
    assert data["fraction"][0] == pytest.approx(0.7)
    assert data["tcwv"][0] == 12.5
    assert data["biome"][0] == 110


def test_zip_window_and_no_overlap(tmp_path):
    path = write_fixture(tmp_path / "test.SEN3", auxiliary=False)
    archive = tmp_path / "product.zip"
    with ZipFile(archive, "w") as z:
        for file in path.iterdir():
            z.write(file, arcname=f"{path.name}/{file.name}")
    bounds = 0.015, 0, 0.025, 0.05
    subset = read_swath(archive, bounds)
    np.testing.assert_array_equal(subset["source_col"], [1, 1])
    np.testing.assert_array_equal(subset["valid"], [False, False])
    assert np.isnan(subset["ndvi"]).all()
    assert np.isnan(subset["sat_zenith"]).all()
    assert (subset["biome"] == -1).all()
    for key, values in read_swath(path, bounds).items():
        np.testing.assert_equal(subset[key], values)
    empty = read_swath(archive, (-76, 50, -75, 51))
    assert empty.keys() == subset.keys()
    assert all(array.shape == (0,) for array in empty.values())
    with ZipFile(archive, "a") as z:
        z.write(path / "flags_in.nc", arcname="other.SEN3/flags_in.nc")
    with pytest.raises(ValueError, match="one SLSTR"):
        read_swath(archive)


def test_invalids_and_dateline(tmp_path):
    path = write_fixture(tmp_path / "test.SEN3")
    with Dataset(path / "geodetic_in.nc", "a") as ds:
        ds["longitude_in"][0] = [179.99, -179.99, 181]
    with Dataset(path / "flags_in.nc", "a") as ds:
        ds["confidence_in"][0] = [0, 16392, 8]
    with Dataset(path / "time_in.nc", "a") as ds:
        ds["time_stamp_i"][0] = -(2**63)
    data = read_swath(path, (175, 0, -175, 1))
    np.testing.assert_array_equal(data["time_us"], [-1, -1])
    np.testing.assert_array_equal(data["qa_reason"], [32 | 64, 32 | 8])
    assert np.isnan(data["sat_zenith"]).all()
    with Dataset(path / "LST_in.nc", "a") as ds:
        ds["LST"].units = "C"
    with pytest.raises(ValueError, match="Kelvin"):
        read_swath(path)


def test_missing_files_are_explicit(tmp_path):
    with pytest.raises(ValueError, match="geodetic_in.nc"):
        read_swath(tmp_path)


def test_reject_nonzero_flag_fills_and_inconsistent_shapes(tmp_path):
    path = write_fixture(tmp_path / "test.SEN3")
    with Dataset(path / "flags_in.nc", "a") as ds:
        ds.renameVariable("bayes_in", "old_bayes")
        flags = ds.createVariable("bayes_in", "u1", ("rows", "columns"), fill_value=255)
        flags[:] = [[255, 0, 1], [0, 2, 0]]
        ds["confidence_in"][0, 1] = 16392
    data = read_swath(path)
    assert data["bayes_in"][0] == -1
    np.testing.assert_array_equal(data["qa_reason"][:2], [64, 8])
    with Dataset(path / "LST_ancillary_ds.nc", "a") as ds:
        ds.renameVariable("biome", "old_biome")
        ds.createVariable("biome", "u1", "rows")[:] = 112
    with pytest.raises(ValueError, match="Inconsistent image shape"):
        read_swath(path)


def test_per_pixel_timing_and_row_fallback(tmp_path):
    path = write_fixture(tmp_path / "test.SEN3")
    with Dataset(path / "time_in.nc", "a") as ds:
        var = ds.createVariable("Nadir_Minimal_ts_i", "i8", "rows")
        var.units = ds["time_stamp_i"].units
        var[:] = [757382400000000, 757382400299985]
        ds.createVariable("Nadir_First_scan_i", "u2", "rows")[:] = [10, 11]
        ds.createVariable("Nadir_Last_scan_i", "u2", "rows")[:] = [12, 12]
        ds.createVariable("NADIR_FIRST_PIXEL_i", "i4")[...] = 100
        ds.createVariable("SCANSYNC", "i4")[...] = 299985
        ds.createVariable("PIXSYNC_i", "f8")[...] = 81.74
    with Dataset(path / "indices_in.nc", "w") as ds:
        ds.createDimension("rows", 2)
        ds.createDimension("columns", 3)
        grid = ("rows", "columns")
        ds.createVariable("scan_in", "u2", grid)[:] = [[10, 11, 12], [11, 10, 12]]
        ds.createVariable("pixel_in", "u2", grid, fill_value=65535)[:] = [
            [100, 200, 65535],
            [123, 100, 300],
        ]
    data = read_swath(path)
    np.testing.assert_array_equal(data["pixel_time"], [True, True, False, True, False, True])
    np.testing.assert_array_equal(
        data["time_us"] - 1704067200000000,
        [16348, 324507, 123456, 318213, 273445, 632666],
    )
    with Dataset(path / "time_in.nc", "a") as ds:
        ds["NADIR_FIRST_PIXEL_i"][...] = -101
    data = read_swath(path)
    assert not data["pixel_time"][0] and data["time_us"][0] == 1704067200123456
    with Dataset(path / "time_in.nc", "a") as ds:
        ds["NADIR_FIRST_PIXEL_i"][...] = 3470
    data = read_swath(path)
    assert data["pixel_time"][0] and not data["pixel_time"][1]
