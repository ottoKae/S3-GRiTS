"""Unsigned Planetary Computer STAC inventory and selective, verified asset reads."""

import hashlib
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from threading import local

import requests

from .cdse import parse_name

SEARCH = "https://planetarycomputer.microsoft.com/api/stac/v1/search"
TOKEN = "https://planetarycomputer.microsoft.com/api/sas/v1/token/sentinel3euwest/sentinel-3"
ROOT = "https://sentinel3euwest.blob.core.windows.net/sentinel-3/SLSTR/SL_2_LST___/"
COLLECTION = "sentinel-3-slstr-lst-l2-netcdf"
CORE = {"LST_in.nc", "geodetic_in.nc", "flags_in.nc", "time_in.nc", "xfdumanifest.xml"}
FULL = CORE | {"indices_in.nc", "LST_ancillary_ds.nc", "geodetic_tx.nc", "geometry_tn.nc"}


def _session():
    session = requests.Session()
    session.trust_env = False
    return session


def _validate(name, asset):
    parse_name(name)
    if not name.endswith(".SEN3") or asset["file"] not in FULL:
        raise ValueError("Unexpected product or filename")
    if not re.fullmatch(r"[0-9a-f]{32}", asset["md5"]) or not 0 < asset["size"] < 256 * 2**20:
        raise ValueError("Invalid asset metadata")
    suffix = r"\d{4}/\d{2}/\d{2}/" + re.escape(name + "/" + asset["file"])
    if not re.fullmatch(re.escape(ROOT) + suffix, asset["href"]):
        raise ValueError("Unexpected or signed asset URL")


def records(features, core=False):
    selected = {}
    files = CORE if core else FULL
    for f in features:
        p = f["properties"]
        if p["s3:processing_timeliness"] != "NT" or p["platform"] not in (
            "Sentinel-3A",
            "Sentinel-3B",
        ):
            continue
        name = f["assets"]["lst-in"]["href"].split("/")[-2]
        fields = parse_name(name)
        assets = []
        for item in f["assets"].values():
            filename = item["href"].split("/")[-1]
            if filename in files:
                asset = {
                    "file": filename,
                    "href": item["href"],
                    "size": item["file:size"],
                    "md5": item["file:checksum"].lower(),
                }
                _validate(name, asset)
                assets.append(asset)
        if len(assets) != len(files) or {a["file"] for a in assets} != files:
            raise ValueError(f"Incomplete STAC assets for {name}")
        key = fields["platform"], fields["cycle"], fields["relative_orbit"], fields["frame"]
        rank = fields["baseline"], fields["created"], name
        if key not in selected or rank > selected[key][0]:
            selected[key] = (
                rank,
                dict(
                    fields,
                    id=f["id"],
                    name=name,
                    start=p["start_datetime"],
                    end=p["end_datetime"],
                    orbit=p["sat:absolute_orbit"],
                    direction=p["sat:orbit_state"],
                    size=sum(a["size"] for a in assets),
                    assets=assets,
                ),
            )
    return sorted((v for _, v in selected.values()), key=lambda v: (v["start"], v["name"]))


def discover(bounds, start, end, core=False):
    w, s, e, n = bounds
    if not (
        -180 <= w < e <= 180
        and -90 <= s < n <= 90
        and date.fromisoformat(start) < date.fromisoformat(end)
    ):
        raise ValueError("Invalid bounds or dates")
    params = {
        "collections": COLLECTION,
        "bbox": ",".join(map(str, bounds)),
        "datetime": f"{start}T00:00:00Z/{end}T00:00:00Z",
        "limit": 250,
    }
    features, seen, url = [], set(), SEARCH
    with _session() as session:
        while url:
            if url.partition("?")[0] != SEARCH or url in seen:
                raise ValueError("Invalid STAC pagination")
            seen.add(url)
            with session.get(url, params=params, allow_redirects=False, timeout=(15, 90)) as r:
                if r.status_code != 200:
                    raise OSError(f"STAC search HTTP {r.status_code}")
                page = r.json()
            features.extend(
                f for f in page["features"] if start <= f["properties"]["start_datetime"][:10] < end
            )
            url = next((link["href"] for link in page["links"] if link["rel"] == "next"), None)
            params = None
    return records(features, core)


def _asset(session, token, dest, a, reserve=None):
    part = dest.with_suffix(dest.suffix + ".part")
    if dest.is_symlink() or part.is_symlink():
        raise ValueError("Symlink asset paths are not supported")
    src = dest if dest.exists() else part
    offset = src.stat().st_size if src.exists() else 0
    size = a["size"]
    if src == part and offset < size:
        headers = {"Range": f"bytes={offset}-", "Accept-Encoding": "identity"}
        if reserve is not None:
            reserve(size - offset)
        with session.get(
            a["href"] + "?" + token,
            headers=headers,
            stream=True,
            timeout=(20, 90),
            allow_redirects=False,
        ) as r:
            if (
                r.status_code != 206
                or r.headers.get("Content-Range") != f"bytes {offset}-{size - 1}/{size}"
            ):
                raise OSError(f"Unexpected asset range or HTTP {r.status_code}")
            if int(r.headers.get("Content-Length", -1)) != size - offset:
                raise OSError("Incorrect blob size")
            with part.open("ab") as fp:
                for block in r.iter_content(256 * 1024):
                    offset += len(block)
                    if offset > size:
                        raise OSError("Asset exceeded expected size")
                    fp.write(block)
    with src.open("rb") as fp:
        if src.stat().st_size != size or hashlib.file_digest(fp, "md5").hexdigest() != a["md5"]:
            raise ValueError(f"Failed integrity check for {dest.name}")
    if src == part:
        part.rename(dest)


def download(rows, directory: Path, workers=4, *, reserve=None):
    """Parallelize across products, leaving failed transfers resumable on disk."""
    directory = Path(directory)
    if len({r["name"] for r in rows}) != len(rows) or not 1 <= workers <= 12:
        raise ValueError("Duplicate products or invalid worker count")
    for row in rows:
        files = [a["file"] for a in row["assets"]]
        if set(files) not in (CORE, FULL) or len(files) != len(set(files)):
            raise ValueError("Invalid asset selection")
        for a in row["assets"]:
            _validate(row["name"], a)
    directory.mkdir(exist_ok=True, parents=True)
    state = local()

    def fetch(row):
        dest = directory / row["name"]
        if dest.is_symlink():
            raise ValueError("Unexpected symlink product path")
        dest.mkdir(exist_ok=True)
        if not hasattr(state, "session"):
            state.session = _session()
            state.token = None
        for a in row["assets"]:
            target = dest / a["file"]
            for retry in range(4):
                try:
                    if not state.token and not target.exists():
                        with state.session.get(TOKEN, timeout=30, allow_redirects=False) as r:
                            if r.status_code != 200:
                                raise OSError("Could not sign Planetary Computer access")
                            state.token = r.json()["token"]
                    _asset(state.session, state.token, target, a, reserve)
                    break
                except (requests.RequestException, OSError):
                    if retry == 3:
                        raise OSError(
                            f"Transfer interrupted for {dest.name}/{target.name}"
                        ) from None
                    state.token = None
                    time.sleep(2**retry)
        receipt = dest / "verified.json"
        if receipt.is_symlink():
            raise ValueError("Unexpected receipt symlink")
        verified = [{k: a[k] for k in ("file", "size", "md5", "href")} for a in row["assets"]]
        receipt.write_text(
            json.dumps({"name": row["name"], "assets": verified}, indent=2) + "\n", encoding="utf-8"
        )
        return dest

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for i, result in enumerate(pool.map(fetch, rows), 1):
            print(f"Verified {i}/{len(rows)} {result.name}", flush=True)
