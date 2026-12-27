"""Exercise STAC and signed Azure byte ranges with synthetic HTTP responses."""

import hashlib
import json
from io import BytesIO

import pytest
import requests

from s3_grits import planetary as pc
from s3_grits.cli import TransferBudget

NAME = "S3B_SL_2_LST____20240601T034157_20240601T034457_20240601T231700_0179_093_318_0540_PS2_O_NT_004.SEN3"
DATA = b"synthetic bytes"
SIGNATURE = "sig=synthetic-test-value"


def feature(name=NAME):
    assets = {}
    for file in sorted(pc.FULL):
        assets["lst-in" if file == "LST_in.nc" else file] = {
            "href": f"{pc.ROOT}2024/06/01/{name}/{file}",
            "file:size": len(DATA),
            "file:checksum": hashlib.md5(DATA, usedforsecurity=False).hexdigest().upper(),
        }
    return {
        "id": name,
        "properties": {
            "platform": "Sentinel-3B",
            "s3:processing_timeliness": "NT",
            "start_datetime": "2024-06-01T03:41:56.991510Z",
            "end_datetime": "2024-06-01T03:44:56.991510Z",
            "sat:absolute_orbit": 31775,
            "sat:orbit_state": "ascending",
        },
        "assets": assets,
    }


@pytest.fixture
def transport(monkeypatch):
    sent = []

    def send(adapter, request, **kwargs):
        sent.append(request)
        response = requests.Response()
        if request.url == pc.TOKEN:
            response.status_code = 200
            response.raw = BytesIO(json.dumps({"token": SIGNATURE}).encode())
        else:
            assert request.url.startswith(pc.ROOT) and request.url.endswith("?" + SIGNATURE)
            offset = int(request.headers["Range"][6:-1])
            response.status_code = 206
            response.headers["Content-Range"] = f"bytes {offset}-{len(DATA) - 1}/{len(DATA)}"
            response.headers["Content-Length"] = str(len(DATA) - offset)
            response.raw = BytesIO(DATA[offset:])
        return response

    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", send)
    return sent


def test_stac_selection():
    newer = NAME.replace("004.SEN3", "005.SEN3")
    nrt = feature()
    nrt["properties"]["s3:processing_timeliness"] = "NR"
    assert pc.records([nrt]) == []
    (row,) = pc.records([feature(newer), feature()])
    assert row["name"] == newer and row["orbit"] == 31775
    assert row["size"] == len(pc.FULL) * len(DATA)
    assert {a["file"] for a in row["assets"]} == pc.FULL
    incomplete = feature()
    del incomplete["assets"]["flags_in.nc"]
    with pytest.raises(ValueError):
        pc.records([incomplete])


def test_unsigned_urls_only(tmp_path, transport):
    rows = pc.records([feature()], core=True)
    asset = rows[0]["assets"][0]
    for href in (
        asset["href"] + "?" + SIGNATURE,
        asset["href"].replace(pc.ROOT, "https://example.invalid/"),
    ):
        asset["href"] = href
        with pytest.raises(ValueError) as error:
            pc.download(rows, tmp_path)
        assert SIGNATURE not in str(error.value)
    assert not transport and not list(tmp_path.iterdir())


def test_resume_and_verify_cache(tmp_path, transport, capsys):
    rows = pc.records([feature()], core=True)
    dest = tmp_path / NAME
    dest.mkdir()
    (dest / "LST_in.nc.part").write_bytes(DATA[:3])
    pc.download(rows, tmp_path, workers=1)
    assert len(transport) == 1 + len(pc.CORE)
    assert [r.headers["Range"] for r in transport if "/LST_in.nc?" in r.url] == ["bytes=3-"]
    assert all((dest / f).read_bytes() == DATA for f in pc.CORE)
    assert not list(dest.glob("*.part"))
    receipt = (dest / "verified.json").read_text(encoding="utf-8")
    assert SIGNATURE not in receipt and SIGNATURE not in capsys.readouterr().out
    transport.clear()
    pc.download(rows, tmp_path)
    (dest / "LST_in.nc").write_bytes(b"x" * len(DATA))
    with pytest.raises(ValueError, match="integrity"):
        pc.download(rows, tmp_path)
    assert not transport


def test_failed_request_hides_signature(tmp_path, monkeypatch, transport, capsys):
    send = requests.adapters.HTTPAdapter.send

    def fail(adapter, request, **kwargs):
        if request.url == pc.TOKEN:
            return send(adapter, request, **kwargs)
        assert SIGNATURE in request.url
        raise requests.ConnectionError(f"Download failed on {request.url}")

    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", fail)
    monkeypatch.setattr(pc.time, "sleep", lambda _: None)
    with pytest.raises(OSError) as error:
        pc.download(pc.records([feature()]), tmp_path)
    assert SIGNATURE not in str(error.value) and SIGNATURE not in capsys.readouterr().out
    assert not (tmp_path / NAME / "verified.json").exists()


def test_corrupt_partial_cannot_be_promoted(tmp_path, transport):
    dest = tmp_path / NAME
    dest.mkdir()
    (dest / "LST_in.nc.part").write_bytes(b"bad")
    with pytest.raises(ValueError, match="integrity"):
        pc.download(pc.records([feature()]), tmp_path)
    assert not (dest / "LST_in.nc").exists()
    assert not (dest / "verified.json").exists()


def test_retries_cannot_reset_plan_limit(tmp_path, transport, monkeypatch):
    rows = pc.records([feature()], core=True)
    plan = {"provider": "pc", "products": rows}
    send = requests.adapters.HTTPAdapter.send
    size = rows[0]["size"]

    def fail_first(adapter, request, **kwargs):
        if request.url != pc.TOKEN:
            raise requests.ConnectionError("simulated network outage")
        return send(adapter, request, **kwargs)

    monkeypatch.setattr(pc.time, "sleep", lambda _: None)
    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", fail_first)
    with pytest.raises(OSError, match="interrupted"):
        pc.download(rows, tmp_path, reserve=TransferBudget(tmp_path, plan, size).reserve)
    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", send)
    after_restart = TransferBudget(tmp_path, plan, size)
    assert after_restart.reserved == 4 * len(DATA)
    with pytest.raises(ValueError, match="exceeds"):
        pc.download(rows, tmp_path, reserve=after_restart.reserve)
    assert after_restart.reserved == size
    assert len([r for r in transport if r.url != pc.TOKEN]) == 1
    assert not (tmp_path / NAME / "verified.json").exists()


def test_parallel_budget_resumes_range_without_charging_cache(tmp_path, transport):
    rows = pc.records([feature(), feature(NAME.replace("S3B", "S3A"))], core=True)
    plan = {"provider": "pc", "products": rows}
    target = tmp_path / NAME
    target.mkdir()
    (target / "LST_in.nc.part").write_bytes(DATA[:3])
    amount = sum(r["size"] for r in rows) - 3
    budget = TransferBudget(tmp_path, plan, amount)
    pc.download(rows, tmp_path, workers=2, reserve=budget.reserve)
    assert budget.reserved == amount
    transport.clear()
    plan["products"].reverse()
    cached = TransferBudget(tmp_path, plan, amount)
    pc.download(rows, tmp_path, workers=2, reserve=cached.reserve)
    assert cached.reserved == amount and not transport
