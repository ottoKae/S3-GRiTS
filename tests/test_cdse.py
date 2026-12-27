"""Exercise HTTP metadata, archive streaming and verification without network access."""

import hashlib
import json
from io import BytesIO
from urllib.parse import parse_qs, urlsplit
from zipfile import ZipFile

import pytest
import requests

from s3_grits.cdse import discover, download, parse_name

NAME = "S3B_SL_2_LST____20240601T034157_20240601T034457_20240601T231700_0179_093_318_0540_PS2_O_NT_004.SEN3"
ID = "00000000-0000-4000-8000-000000000001"
BOUNDS = (-98, 36, -97, 37)


def product(name=NAME):
    return {
        "Name": name,
        "Id": ID,
        "ContentLength": 12345,
        "Checksum": [{"Algorithm": "MD5", "Value": "a" * 32}],
        "ContentDate": {
            "Start": "2024-06-01T03:41:56.991510Z",
            "End": "2024-06-01T03:44:56.991510Z",
        },
        "Online": True,
        "S3Path": f"/eodata/{name}",
        "GeoFootprint": {},
        "Attributes": [{"Name": "orbitNumber", "Value": 31775}],
    }


@pytest.fixture
def transport(monkeypatch):
    # Keep real Requests preparation, streaming, ZIP and filesystem behavior.
    sent, replies = [], []

    def send(adapter, request, **kwargs):
        sent.append(request)
        status, headers, body = replies.pop(0)
        response = requests.Response()
        response.request = request
        response.status_code = status
        response.url = request.url
        response.headers.update(headers)
        response.raw = BytesIO(json.dumps(body).encode() if isinstance(body, dict) else body)
        return response

    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", send)
    monkeypatch.setenv("CDSE_ACCESS_TOKEN", "synthetic-token")
    return sent, replies


def test_discover_pages_and_reprocessing(transport):
    sent, replies = transport
    next_link = "https://catalogue.dataspace.copernicus.eu/odata/v1/Products?$skip=2"
    newer = NAME.replace("004.SEN3", "005.SEN3")
    replies.extend(
        [
            (
                200,
                {},
                {
                    "value": [product(), product(NAME.replace("S3B", "S3A"))],
                    "@odata.nextLink": next_link,
                },
            ),
            (200, {}, {"value": [product(newer), product(NAME.replace("_NT_", "_NR_"))]}),
        ]
    )
    rows = discover(BOUNDS, "2024-06-01", "2024-06-02")
    assert [row["platform"] for row in rows] == ["S3A", "S3B"]
    assert rows[1]["name"] == newer and rows[1]["orbit"] == 31775
    assert rows[1]["start"] == "2024-06-01T03:41:56.991510Z"
    assert rows[1]["checksum"]["MD5"] == "a" * 32
    assert len(sent) == 2 and all("Authorization" not in req.headers for req in sent)
    query = parse_qs(urlsplit(sent[0].url).query)["$filter"][0]
    assert "Start ge 2024-06-01" in query and "Start lt 2024-06-02" in query
    assert "'SL_2_LST___'" in query and "'NT'" in query and "Intersects" in query
    assert parse_name(NAME + ".zip")["frame"] == "0540"


def test_discover_invalid_input_and_unsafe_pagination(transport):
    sent, replies = transport
    with pytest.raises(ValueError):
        discover((10, 0, -10, 1), "2024-06-01", "2024-06-02")
    with pytest.raises(ValueError):
        discover(BOUNDS, "2024-06-02", "2024-06-02")
    replies.append((200, {}, {"value": [], "@OData.nextLink": "https://example.invalid"}))
    with pytest.raises(ValueError, match="pagination"):
        discover(BOUNDS, "2024-06-01", "2024-06-02")
    assert len(sent) == 1


@pytest.fixture
def archive():
    stream = BytesIO()
    with ZipFile(stream, "w") as package:
        package.writestr(f"{NAME}/LST_in.nc", b"synthetic test payload")
    data = stream.getvalue()
    return {
        "name": NAME,
        "size": len(data),
        "online": True,
        "id": ID,
        "url": "https://example.invalid",  # Never trust an inventory-supplied URL.
        "checksum": {"MD5": hashlib.md5(data, usedforsecurity=False).hexdigest()},
    }, data


@pytest.mark.parametrize("resume", [True, False])
def test_download_interrupted_then_retry(tmp_path, transport, archive, monkeypatch, resume):
    sent, replies = transport
    record, payload = archive
    size = len(payload)
    replies.append((200, {}, payload[:20]))
    with pytest.raises(OSError, match="size"):
        download(record, tmp_path)
    assert not (tmp_path / f"{NAME}.zip").exists()
    if resume:
        replies.append((206, {"Content-Range": f"bytes 20-{size - 1}/{size}"}, payload[20:]))
    else:
        replies.append((200, {"Content-Length": str(size)}, payload))
    path = download(record, tmp_path)
    assert path.read_bytes() == payload
    assert sent[1].headers["Range"] == "bytes=20-"
    assert sent[1].headers["Authorization"] == "Bearer synthetic-token"
    assert urlsplit(sent[1].url).hostname == "download.dataspace.copernicus.eu"
    receipt = (tmp_path / f"{NAME}.zip.json").read_text()
    assert json.loads(receipt)["sha256"] == hashlib.sha256(payload).hexdigest()
    assert "synthetic-token" not in receipt
    monkeypatch.delenv("CDSE_ACCESS_TOKEN")
    assert download(record, tmp_path) == path
    path.write_bytes(b"0" * size)
    with pytest.raises(OSError, match="MD5"):
        download(record, tmp_path)
    assert path.read_bytes() == b"0" * size
    assert len(sent) == 2


def test_reject_bad_transfer_without_appending(tmp_path, transport, archive):
    sent, replies = transport
    record, payload = archive
    part = tmp_path / f"{NAME}.zip.part"
    part.write_bytes(payload[:20])
    replies.extend(
        [
            (206, {"Content-Range": "bytes 0-19/20"}, payload[:20]),
            (200, {"Content-Length": "1"}, b"0"),
            (302, {"Location": "https://example.invalid"}, b""),
            (401, {}, b""),
            (200, {}, payload + b"0"),
        ]
    )
    for message in ("Content-Range", "Content-Length", "302", "401"):
        with pytest.raises(OSError, match=message):
            download(record, tmp_path)
    assert part.read_bytes() == payload[:20]
    with pytest.raises(OSError, match="exceeds"):
        download(record, tmp_path)
    assert len(sent) == 5 and not (tmp_path / f"{NAME}.zip").exists()


def test_archive_member_identity(tmp_path, transport, archive):
    _, replies = transport
    record, payload = archive
    # The bytes match this UUID's checksum, but the inventory label was edited.
    record["name"] = NAME.replace("S3B", "S3A")
    replies.append((200, {}, payload))
    with pytest.raises(OSError, match="contents"):
        download(record, tmp_path)
    assert not list(tmp_path.glob("*.zip"))


def test_fail_before_network(tmp_path, transport, archive, monkeypatch):
    sent, _ = transport
    record, _ = archive
    for change in (
        {"name": "../" + NAME},
        {"id": "not-a-uuid"},
        {"checksum": {}},
        {"online": False},
    ):
        with pytest.raises(ValueError):
            download(dict(record, **change), tmp_path)
    monkeypatch.delenv("CDSE_ACCESS_TOKEN")
    with pytest.raises(PermissionError):
        download(record, tmp_path)
    assert not sent and not list(tmp_path.iterdir())


def test_resume_reserves_full_cdse_fallback_before_request(tmp_path, transport, archive):
    sent, _ = transport
    record, payload = archive
    (tmp_path / f"{NAME}.zip.part").write_bytes(payload[:20])

    def reserve(size):
        assert size == len(payload)
        raise ValueError("budget exhausted")

    with pytest.raises(ValueError, match="budget exhausted"):
        download(record, tmp_path, reserve=reserve)
    assert not sent
