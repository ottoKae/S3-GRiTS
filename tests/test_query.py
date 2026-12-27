"""Local Zarr and Parquet integration tests using synthetic target cells."""

import csv
from datetime import datetime

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
import zarr

from s3_grits.grid import Grid
from s3_grits.query import _series, export, query
from s3_grits.store import SCHEMA


@pytest.fixture(scope="module")
def cube(tmp_path_factory):
    path = tmp_path_factory.mktemp("query")
    z = zarr.open_group(
        path / "cube.zarr",
        mode="w",
        zarr_format=3,
        attributes={"schema": SCHEMA, "synthetic": True},
    )
    grid = Grid(-98, 36)
    z.create_array("lon", data=grid.lon)
    z.create_array("lat", data=grid.lat)
    day = np.full((4, 100, 100), -1, dtype=np.int8)
    day[0, -2:, :2] = [[1, 0], [1, 1]]
    day[1, -1, 0] = 1
    day[3, 0, -1] = 0
    covered = day >= 0
    valid = covered.copy()
    valid[0, -1, 1] = valid[1, -1, 0] = False
    lst = np.full(day.shape, 333.0)
    lst[0, -2:, :2] = [[292, 280], [290, 999]]
    times = np.full(day.shape, -1, dtype=np.int64)
    catalog = []
    for i in range(4):
        start = f"2023-06-0{i + 1}T10:00:00Z"
        times[i, covered[i]] = int(datetime.fromisoformat(start).timestamp()) * 1_000_000
        catalog.append(
            {
                "observation": i,
                "platform": "S3A" if i == 0 else "S3B",
                "cycle": 10,
                "relative_orbit": 123 + i,
                "start": start,
                "end": f"2023-06-0{i + 1}T10:03:00Z",
            }
        )
    times[0, -2, 0] += 200_000
    for key, data in {
        "covered": covered,
        "valid": valid,
        "day": day,
        "lst_k": lst,
        "uncertainty_k": np.full(day.shape, 1.25),
        "time_us": times,
    }.items():
        z.create_array(key, data=data)
    pq.write_table(pa.Table.from_pylist(catalog[::-1]), path / "catalog.parquet")
    return path


def test_region_and_phase_counts(cube):
    rows = query(cube, bounds=(-98, 36, -97.98, 36.02))
    assert [r["status"] for r in rows] == ["ok", "ok", "no_valid", "no_coverage", "no_coverage"]
    daytime, night, rejected, empty, _ = rows
    assert daytime["phase"] == "day" and night["phase"] == "night"
    assert (daytime["target_count"], daytime["covered_count"], daytime["valid_count"]) == (4, 3, 2)
    assert daytime["valid_fraction"] == 0.5
    assert daytime["time_utc"] == "2023-06-01T10:00:00.100000Z"
    assert daytime["lst_k"] == 291 and daytime["lst_c"] == pytest.approx(17.85)
    assert daytime["uncertainty_k"] == 1.25
    assert night["lst_k"] == 280
    assert rejected["covered_count"] == 1 and rejected["lst_k"] is None
    assert empty["covered_count"] == 0 and empty["phase"] == "unknown"
    assert empty["time_utc"] is None
    assert query(cube, bounds=(-97.995, 36.005, -97.985, 36.015))[0]["lst_k"] == 290


def test_cell_edges_platform_and_utc(cube):
    assert query(cube, point=(-98, 36))[0]["lst_k"] == 290
    assert query(cube, point=(-97.99, 36.01))[0]["lst_k"] == 280
    assert query(cube, point=(-97.001, 36.999))[-1]["lst_k"] == 333
    assert query(cube, phase="night", platform="S3B")[0]["target_count"] == 10000
    assert query(cube, start="2023-06-05") == []
    rows = query(cube, start="2023-06-02T18:00:00+08:00", end="2023-06-03T10:00:00Z")
    assert [r["observation"] for r in rows] == [1]


@pytest.mark.parametrize(
    "kwargs",
    [
        {"point": (-97, 36)},
        {"point": (-98, 37)},
        {"point": (float("nan"), 36)},
        {"point": (-98, 36), "bounds": (-98, 36, -97, 37)},
        {"bounds": (-98, 36, -97.999, 36.001)},
        {"bounds": (-99, 36, -97, 37)},
        {"phase": "solar"},
        {"platform": "S3"},
        {"start": "2023-06-01T10:00:00"},
        {"start": "2023-06-01", "end": "2023-06-01"},
    ],
)
def test_invalid_selection(cube, kwargs):
    with pytest.raises(ValueError):
        query(cube, **kwargs)


def test_figure_gaps(cube):
    rows = query(cube)
    # The three losses are a rejected observation, no coverage, and a long interval.
    _, day = _series(rows, "day")
    assert np.isnan(day).tolist() == [False, True, True]
    _, night = _series(rows, "night")
    assert np.isnan(night).tolist() == [False, True, False]
    _, night_only = _series(query(cube, phase="night"), "night")
    assert np.isnan(night_only).tolist() == [False, True, False]


def test_export(cube, tmp_path):
    rows = query(cube)
    csv_path = tmp_path / "out" / "series.csv"
    plot = tmp_path / "out" / "series.png"
    export(rows, csv_path, plot)
    with csv_path.open(encoding="utf-8", newline="") as stream:
        data = list(csv.DictReader(stream))
    assert data[0]["synthetic"] == "True" and data[2]["lst_k"] == ""
    assert plot.read_bytes().startswith(b"\x89PNG\r\n")
    with pytest.raises(FileExistsError):
        export(rows, csv_path)
    with pytest.raises(FileExistsError):
        export(rows, tmp_path / "other.csv", plot)
    assert not (tmp_path / "other.csv").exists()
    with pytest.raises(ValueError):
        export(rows, csv_path, csv_path)
    export([], tmp_path / "empty.csv", tmp_path / "empty.png")
    assert len((tmp_path / "empty.csv").read_text().splitlines()) == 1
