"""End-to-end checks through the documented command line."""

import csv
import hashlib
import json
from io import BytesIO
from urllib.parse import urlsplit

import pytest
import requests
from test_planetary import feature
from test_slstr import write_fixture
from test_store import NAME

from s3_grits import planetary
from s3_grits.cli import main


def test_demo_replay_and_cli(tmp_path, capsys):
    out = tmp_path / "example"
    main(["demo", str(out)])
    report = json.loads(capsys.readouterr().out)
    assert report["observations"] == 12 and report["synthetic"]
    root, raw = str(out / "batch"), str(out / "synthetic")
    main(["validate", root, "--raw", raw])
    assert json.loads(capsys.readouterr().out)["replayed"] is True
    main(["build", raw, root, "--grid", "-98", "36"])
    assert json.loads(capsys.readouterr().out) == report
    assert (out / "series.png").read_bytes().startswith(b"\x89PNG")
    with (out / "region.csv").open() as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 12 and rows[5]["status"] == "no_valid" and not rows[5]["lst_c"]
    assert all(row["synthetic"] == "True" for row in rows)
    with pytest.raises(SystemExit):
        main(["query", root, str(out / "batch/bad.csv")])
    main(
        [
            "query",
            root,
            str(out / "subset.csv"),
            "--phase",
            "day",
            "--platform",
            "S3A",
            "--bounds",
            "-97.8",
            "36.1",
            "-97.6",
            "36.2",
        ]
    )
    with (out / "subset.csv").open() as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 3 and {r["target_count"] for r in rows} == {"200"}
    next((out / "synthetic").glob("*/LST_in.nc")).write_bytes(b"corrupt test data")
    with pytest.raises(SystemExit):
        main(["validate", root, "--raw", raw])


def test_refuse_over_budget_before_transfer(tmp_path, capsys):
    path = tmp_path / "plan.json"
    plan = {"provider": "cdse", "products": [{"name": NAME, "size": 2**20 + 1}]}
    path.write_text(json.dumps(plan))
    raw = tmp_path / "raw"
    with pytest.raises(SystemExit):
        main(["download", str(path), str(raw), "--max-mib", "1"])
    assert "exceeds" in capsys.readouterr().err and not raw.exists()


def test_inventory_through_verified_cube(tmp_path, monkeypatch, capsys):
    # Intercept only HTTP. The CLI, on-disk NetCDF and output stores are real.
    name = NAME.replace("PS1_O", "SIM_O")
    source = write_fixture(tmp_path / "source", auxiliary=False)
    (source / "xfdumanifest.xml").write_text("<fixture/>")
    item = feature(name)
    item["properties"].update(
        platform="Sentinel-3A",
        start_datetime="2024-01-01T00:00:00Z",
        end_datetime="2024-01-01T00:03:00Z",
    )
    for asset in item["assets"].values():
        asset["href"] = asset["href"].replace("2024/06/01", "2024/01/01")
        filename = asset["href"].split("/")[-1]
        if filename in planetary.CORE:
            data = (source / filename).read_bytes()
            asset["file:size"] = len(data)
            asset["file:checksum"] = hashlib.md5(data, usedforsecurity=False).hexdigest()

    def send(adapter, request, **kwargs):
        r = requests.Response()
        r.status_code = 200
        if request.url.startswith(planetary.SEARCH + "?"):
            data = json.dumps({"features": [item], "links": []}).encode()
        elif request.url == planetary.TOKEN:
            data = b'{"token":"sig=temporary"}'
        else:
            assert request.url.startswith(planetary.ROOT)
            data = (source / urlsplit(request.url).path.split("/")[-1]).read_bytes()
            r.status_code = 206
            r.headers["Content-Range"] = f"bytes 0-{len(data) - 1}/{len(data)}"
            r.headers["Content-Length"] = str(len(data))
        r.raw = BytesIO(data)
        return r

    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", send)
    plan, raw, cube = [str(tmp_path / x) for x in ("pc.json", "raw", "batch")]
    main(
        [
            "inventory",
            plan,
            "--grid",
            "0",
            "0",
            "--start",
            "2024-01-01",
            "--end",
            "2024-01-02",
            "--core",
        ]
    )
    size = json.loads(capsys.readouterr().out)["bytes"]
    main(["download", plan, raw, "--max-mib", "1"])
    assert json.loads(capsys.readouterr().out.splitlines()[-1])["reserved_bytes"] == size
    main(["build", raw, cube, "--plan", plan])
    report = json.loads(capsys.readouterr().out)
    assert report["observations"] == 1 and report["valid"] > 0 and report["synthetic"]
    main(["validate", cube, "--raw", raw])
    assert json.loads(capsys.readouterr().out)["replayed"]
    (tmp_path / "raw" / name / "flags_in.nc").write_bytes(b"broken")
    with pytest.raises(SystemExit):
        main(["build", raw, cube, "--plan", plan])
    assert "inconsistent product component" in capsys.readouterr().err
