"""Deterministic simulation with visible cloud gaps. Uses no observed temperatures."""

from datetime import UTC, datetime, timedelta

import numpy as np
from netCDF4 import Dataset

from .grid import Grid
from .query import export, query
from .store import build


def _simulate(path, grid, when, i):
    path.mkdir()
    y, x = np.indices((100, 100))
    day = i % 2
    clouds = (x + y + 7 * i) % 29 < 5
    if i == 5:
        clouds[:] = True
    signal = 285 + 12 * day + 2 * np.sin(i / 2) + (y - x) / 100
    datasets = {
        "geodetic_in": {"latitude_in": grid.lat[y], "longitude_in": grid.lon[x]},
        "LST_in": {
            "LST": signal,
            "LST_uncertainty": np.full(x.shape, 0.8),
            "exception": np.zeros(x.shape, dtype="i2"),
        },
        "flags_in": {
            "confidence_in": np.full(x.shape, 8 + 1024 * day, dtype="u2"),
            "bayes_in": clouds.astype("u1") * 2,
            "cloud_in": clouds.astype("u2"),
            "pointing_in": np.zeros(x.shape, dtype="u1"),
        },
    }
    for name, fields in datasets.items():
        with Dataset(path / (name + ".nc"), "w") as ds:
            ds.createDimension("rows", 100)
            ds.createDimension("columns", 100)
            ds.synthetic = "true"
            for key, values in fields.items():
                var = ds.createVariable(key, values.dtype, ("rows", "columns"))
                var[:] = values
                if key.startswith("LST"):
                    var.units = "K"
    with Dataset(path / "time_in.nc", "w") as ds:
        ds.createDimension("rows", 100)
        var = ds.createVariable("time_stamp_i", "i8", ("rows",))
        var.units = "microseconds since 1970-01-01T00:00:00Z"
        var[:] = int(when.timestamp()) * 1_000_000 + np.arange(100) * 150_000


def demo(output):
    output.mkdir(parents=True, exist_ok=False)
    grid = Grid(-98, 36)
    raw = output / "synthetic"
    raw.mkdir()
    paths = []
    for i in range(12):
        t = datetime(2023, 6, 1, 4, tzinfo=UTC) + timedelta(hours=12 * i)
        stamp = "%Y%m%dT%H%M%S"
        name = (
            f"S3{'AB'[(i // 2) % 2]}_SL_2_LST____{t:{stamp}}_{t + timedelta(minutes=3):{stamp}}_"
            f"{t + timedelta(days=1):{stamp}}_0179_001_{i + 1:03}_0540_SIM_O_NT_004.SEN3"
        )
        path = raw / name
        _simulate(path, grid, t, i)
        paths.append(path)
    cube = output / "batch"
    report = build(paths, cube, grid, synthetic=True)
    export(query(cube), output / "region.csv", output / "series.png")
    export(query(cube, point=(-97.09, 36.12)), output / "point.csv")
    return report
