from pathlib import Path

import numpy as np
import pyarrow.parquet as pq
import pytest
import xarray as xr
import zarr
from netCDF4 import Dataset
from test_slstr import write_fixture

from s3_grits.grid import Grid, nearest
from s3_grits.slstr import source_metadata
from s3_grits.store import build, regrid, validate

NAME = "S3A_SL_2_LST____20240101T000000_20240101T000300_20240102T000000_0179_099_222_1111_PS1_O_NT_004.SEN3"


def test_geometry():
    grid = Grid(-98, 36)
    assert grid.id == "N36_W098" and grid.parent == "N35_W100_5D"
    assert grid.lon[[0, -1]].tolist() == [-97.995, -97.005]
    assert grid.lat[[0, -1]].tolist() == [36.995, 36.005]
    with pytest.raises(ValueError):
        Grid(-181, 90)
    ids, d = nearest([0, np.nan, 90], [-179.999, 0, 2], [0, 0, 89.997], [179.999, 0, 140], 1000)
    assert ids.tolist() == [0, -1, 2]
    assert d[0] == pytest.approx(222.39, abs=0.1)
    assert np.isnan(d[1])
    assert d[2] == pytest.approx(333.58, abs=0.1)


def test_cloud_cannot_borrow_clear_neighbor():
    swath = {
        "latitude": np.array([0.005, 0.005]),
        "longitude": np.array([0.005, 0.011]),
        "source_id": np.array([0, 0]),
        "source_row": np.array([0, 0]),
        "source_col": np.array([0, 1]),
        "confidence_in": np.array([16392, 8]),
        "valid": np.array([False, True]),
        "lst_k": np.array([276.0, 286.0]),
    }
    z = regrid(swath, Grid(0, 0))
    assert z["covered"][-1, 0] and not z["valid"][-1, 0]
    assert z["lst_k"][-1, 0] == 276 and z["lst_k"][-1, 1] == 286
    assert np.isnan(z["lst_k"][0, 0]) and not z["covered"][0, 0]


def test_coincident_centres_prefer_original_and_keep_clouds():
    native = {
        "latitude": np.full(5, 0.005),
        "longitude": np.array([0.005, 0.005, 0.015, 0.015, 0.015]),
        "source_id": np.array([0, 0, 1, 0, 0]),
        "source_row": np.array([2, 3, 4, 5, 6]),
        "source_col": np.zeros(5, dtype=int),
        "confidence_in": np.array([264, 520, 8, 16392, 8]),
        "valid": np.array([False, True, True, False, True]),
    }
    for reverse in [False, True]:
        swath = {k: v[::-1] if reverse else v for k, v in native.items()}
        z = regrid(swath, Grid(0, 0))
        assert z["coincident_count"][-1, :3].tolist() == [2, 3, -1]
        assert z["source_row"][-1, :2].tolist() == [3, 5]
        assert z["valid"][-1, :2].tolist() == [True, False]


def test_build_replay_and_integrity(tmp_path: Path):
    old = write_fixture(tmp_path / NAME)
    new = write_fixture(tmp_path / NAME.replace("004.", "005."))
    next_frame = write_fixture(tmp_path / NAME.replace("1111", "2222"))
    another = write_fixture(tmp_path / NAME.replace("S3A", "S3B"))
    sources = [old, new, next_frame, another]
    root = tmp_path / "cube"
    grid = Grid(0, 0)
    summary = build(sources, root, grid, synthetic=True)
    assert validate(root, tmp_path)["replayed"]
    assert summary["observations"] == 2 and summary["valid"] > 0 and summary["synthetic"]
    assert build(sources[::-1], root, grid, synthetic=True) == summary
    with pytest.raises(FileExistsError):
        build(sources[:1], root, grid, synthetic=True)
    cat = pq.read_table(root / "catalog.parquet").to_pylist()
    assert cat[0]["source_ids"] == [0, 1]
    assert cat[1]["platform"] == "S3B"
    assert pq.read_table(root / "sources.parquet")["name"][0].as_py() == new.name
    native = pq.read_table(root / "native/000000.parquet")
    assert native.num_rows == 12
    z = zarr.open_group(str(root / "cube.zarr"), mode="r")
    assert z.attrs["inputs"][0]["sha256"] and z["lst_k"].chunks == (1, 100, 100)
    assert z["sensing_start"][:].tolist() == [1704067200000000] * 2
    assert z["platform"][:].tolist() == [1, 2]
    with xr.open_zarr(root / "cube.zarr", consolidated=False, decode_times=False) as ds:
        assert ds["lst_k"].dims == ("observation", "y", "x")
        np.testing.assert_array_equal(ds.valid.values, z["valid"][:])
    (root / "catalog.parquet").write_bytes(b"damaged test catalog")
    with pytest.raises(ValueError, match="checksums"):
        validate(root)


def test_no_coverage_or_missing_input(tmp_path):
    path = write_fixture(tmp_path / NAME)
    root = tmp_path / "batch"
    with pytest.raises(ValueError, match="No target"):
        build([path], root, Grid(1, 1), synthetic=True)
    assert not root.exists()
    with pytest.raises(ValueError, match="complete inventory"):
        build([path], root, Grid(0, 0), inventory=[])


def test_components_and_internal_product_identity(tmp_path):
    source = write_fixture(tmp_path / NAME, auxiliary=False)
    with Dataset(source / "LST_in.nc", "a") as ds:
        ds.product_name = NAME
        ds.processing_baseline = "SL__LST.004.07.01"
        ds.source = "IPF-SL-2 06.21"
        ds.absolute_orbit_number = 111
    meta = source_metadata(source)
    assert meta["orbit"] == 111 and meta["ipf"] == "IPF-SL-2 06.21"
    assert meta["processing_baseline"] == "SL__LST.004.07.01"
    assert "LST_ancillary_ds.nc" not in meta["components"]
    with pytest.raises(ValueError, match="orbit"):
        build([source], tmp_path / "cube", Grid(0, 0), inventory=[{"name": NAME, "orbit": 112}])
    (source / "xfdumanifest.xml").write_text(
        f'<safe xmlns="urn:example"><productName>{NAME}</productName>'
        '<orbitNumber type="start">112</orbitNumber><orbitNumber type="stop">113</orbitNumber></safe>'
    )
    meta = source_metadata(source)
    assert meta["netcdf_orbit"] == 111 and meta["manifest_orbit"] == meta["orbit"] == 112
    assert meta["orbit_disagreement"] is True
    with pytest.raises(ValueError, match="orbit"):
        build([source], tmp_path / "cube", Grid(0, 0), inventory=[{"name": NAME, "orbit": 113}])
    with Dataset(source / "flags_in.nc", "a") as ds:
        ds.product_name = NAME.replace("S3A", "S3B")
    with pytest.raises(ValueError, match="product_name in flags"):
        build([source], tmp_path / "cube", Grid(0, 0))
    assert not (tmp_path / "cube").exists()
