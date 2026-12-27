"""Public CDSE inventory and authenticated, verified SLSTR LST transfers."""

import hashlib
import json
import os
import re
from datetime import UTC, date, datetime
from pathlib import Path
from uuid import UUID
from zipfile import ZipFile

import requests

_CATALOGUE = "https://catalogue.dataspace.copernicus.eu/odata/v1/Products"
_DOWNLOAD = "https://download.dataspace.copernicus.eu/odata/v1/Products"
_PRODUCT = re.compile(
    r"(?P<platform>S3[AB])_SL_2_LST____(?P<start>\d{8}T\d{6})_(?P<end>\d{8}T\d{6})_"
    r"(?P<created>\d{8}T\d{6})_\d{4}_(?P<cycle>\d{3})_(?P<relative_orbit>\d{3})_"
    r"(?P<frame>\d{4})_[A-Z0-9]{3}_[OR]_(?P<timeliness>NT)_(?P<baseline>\d{3})\.SEN3",
    re.ASCII,
)


def parse_name(name: str) -> dict:
    """Parse a standard S3A/B non-time-critical LST basename, optionally zipped."""
    match = _PRODUCT.fullmatch(name.removesuffix(".zip"))
    if not match:
        raise ValueError("Expected an S3A/B SL_2_LST non-time-critical .SEN3 product")
    fields = match.groupdict()
    for key in ("start", "end", "created"):
        fields[key] = datetime.strptime(fields[key], "%Y%m%dT%H%M%S").isoformat() + "Z"
    if fields["end"] <= fields["start"]:
        raise ValueError("Invalid product sensing interval")
    return dict(fields, cycle=int(fields["cycle"]), relative_orbit=int(fields["relative_orbit"]))


def _url(identifier: str) -> str:
    return f"{_DOWNLOAD}({UUID(identifier)})/$value"


def discover(bounds: tuple[float, float, float, float], start: str, end: str) -> list[dict]:
    """Find intersecting products whose UTC sensing start is in [start, end)."""
    w, s, e, n = map(float, bounds)
    if not (-180 <= w < e <= 180 and -90 <= s < n <= 90):
        raise ValueError("Use west, south, east, north within EPSG:4326, split at the dateline")
    first, stop = date.fromisoformat(start), date.fromisoformat(end)
    if first >= stop:
        raise ValueError("start must precede end")
    ring = f"{w} {s},{e} {s},{e} {n},{w} {n},{w} {s}"
    params = {
        "$filter": (
            "Collection/Name eq 'SENTINEL-3' "
            f"and ContentDate/Start ge {first}T00:00:00.000Z "
            f"and ContentDate/Start lt {stop}T00:00:00.000Z "
            f"and OData.CSC.Intersects(area=geography'SRID=4326;POLYGON(({ring}))') "
            "and Attributes/OData.CSC.StringAttribute/any(a:a/Name eq 'productType' "
            "and a/OData.CSC.StringAttribute/Value eq 'SL_2_LST___') "
            "and Attributes/OData.CSC.StringAttribute/any(a:a/Name eq 'timeliness' "
            "and a/OData.CSC.StringAttribute/Value eq 'NT')"
        ),
        "$expand": "Attributes",
        "$orderby": "ContentDate/Start asc",
        "$top": 500,
    }
    url = _CATALOGUE
    visited = set()
    selected = {}
    with requests.Session() as session:
        session.trust_env = False  # Catalogue requests must not inherit netrc credentials.
        while url:
            if url in visited or url.partition("?")[0] != _CATALOGUE:
                raise ValueError("Unsafe or repeated CDSE pagination link")
            visited.add(url)
            with session.get(
                url, params=params, timeout=(15, 90), allow_redirects=False
            ) as response:
                if response.status_code != 200:
                    raise OSError(f"CDSE inventory HTTP {response.status_code}")
                page = response.json()
            params = None
            url = page.get("@odata.nextLink") or page.get("@OData.nextLink")
            for item in page["value"]:
                name = item["Name"]
                if not name.startswith(("S3A_", "S3B_")) or "_NT_" not in name:
                    continue
                fields = parse_name(name)
                attrs = {a["Name"]: a["Value"] for a in item["Attributes"]}
                key = (
                    fields["platform"],
                    fields["cycle"],
                    fields["relative_orbit"],
                    fields["frame"],
                )
                rank = (fields["baseline"], fields["created"], item["Id"])
                if key in selected and selected[key][0] >= rank:
                    continue
                selected[key] = (
                    rank,
                    {
                        **fields,
                        "name": name,
                        "id": item["Id"],
                        "url": _url(item["Id"]),
                        "size": int(item["ContentLength"]),
                        "checksum": {c["Algorithm"].upper(): c["Value"] for c in item["Checksum"]},
                        "start": item["ContentDate"]["Start"],
                        "end": item["ContentDate"]["End"],
                        "online": item["Online"],
                        "s3_path": item["S3Path"],
                        "footprint": item["GeoFootprint"],
                        "orbit": attrs.get("orbitNumber"),
                        "direction": attrs.get("orbitDirection"),
                        "processor": attrs.get("processorVersion"),
                    },
                )
    return sorted((r for _, r in selected.values()), key=lambda r: (r["start"], r["name"]))


def _transfer(url: str, part: Path, size: int, offset: int, reserve=None) -> None:
    token = os.environ.get("CDSE_ACCESS_TOKEN", "").strip()
    if not token or not re.fullmatch(r"[a-zA-Z0-9._~+/=-]+", token):
        raise PermissionError("Set a valid CDSE_ACCESS_TOKEN in the process environment")
    headers = {"Authorization": f"Bearer {token}", "Accept-Encoding": "identity"}
    if offset:
        headers["Range"] = f"bytes={offset}-"
    if reserve is not None:
        reserve(size)  # CDSE may return the entire archive for a range request.
    with requests.Session() as session:
        session.trust_env = False
        with session.get(
            url, headers=headers, stream=True, timeout=(15, 120), allow_redirects=False
        ) as response:
            status = response.status_code
            if status in (401, 403):
                raise PermissionError(f"CDSE HTTP {status}, check or renew CDSE_ACCESS_TOKEN")
            if status == 206:
                expected = f"bytes {offset}-{size - 1}/{size}"
                if response.headers.get("Content-Range") != expected:
                    raise OSError("Unexpected CDSE Content-Range")
            elif status == 200:
                offset = 0  # This server returned the full archive instead of a byte range.
            else:
                raise OSError(f"CDSE download HTTP {status}")
            remaining = size - offset
            if int(response.headers.get("Content-Length", remaining)) != remaining:
                raise OSError("Unexpected CDSE Content-Length")
            with part.open("ab" if offset else "wb") as out:
                for chunk in response.iter_content(1024 * 1024):
                    remaining -= len(chunk)
                    if remaining < 0:
                        raise OSError("Response exceeds catalogue size")
                    out.write(chunk)


def download(record: dict, directory: Path, *, reserve=None) -> Path:
    """Return a verified ZIP, resuming interrupted transfers when supported."""
    name, size = record["name"], record["size"]
    parse_name(name)
    url = _url(record["id"])
    md5 = record["checksum"].get("MD5", "").lower()
    if (
        not name.endswith(".SEN3")
        or not isinstance(size, int)
        or size <= 0
        or not re.fullmatch("[0-9a-f]{32}", md5)
    ):
        raise ValueError("Expected a .SEN3 name, positive byte count and CDSE MD5")
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    dest = directory / f"{name}.zip"
    part = directory / f"{name}.zip.part"
    receipt = directory / f"{name}.zip.json"
    if any(p.is_symlink() for p in (dest, part, receipt)):
        raise ValueError("Refusing symlink download paths")
    path = dest if dest.exists() else part
    offset = path.stat().st_size if path.exists() else 0
    if path == part and offset < size:
        if not record["online"]:
            raise ValueError("CDSE product is offline")
        _transfer(url, part, size, offset, reserve)
    if path.stat().st_size != size:
        raise OSError("Archive size differs from catalogue")
    check, local = hashlib.md5(usedforsecurity=False), hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            check.update(block)
            local.update(block)
    if check.hexdigest() != md5:
        raise OSError("Archive MD5 differs from catalogue")
    with ZipFile(path) as archive:
        if f"{name}/LST_in.nc" not in archive.namelist() or archive.testzip() is not None:
            raise OSError("Invalid SLSTR archive contents or CRC")
    if path == part:
        part.rename(dest)
    summary = {
        "id": record["id"],
        "name": name,
        "url": url,
        "size": size,
        "md5": md5,
        "sha256": local.hexdigest(),
        "verified_utc": datetime.now(UTC).isoformat(),
    }
    receipt.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return dest
