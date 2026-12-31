"""Check a Git checkout and its two distributions against the public file list."""

import subprocess
import sys
import tarfile
import zipfile
from email.parser import BytesHeaderParser
from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = {
    f"s3_grits/{name}.py"
    for name in ["__init__", "cdse", "cli", "demo", "grid", "planetary", "query", "slstr", "store"]
}
DOCS = {
    f"docs/{name}.md"
    for name in [
        "cdse",
        "cube",
        "queries",
        "slstr",
        "usage",
        "usage.zh-CN",
        "validation",
    ]
}
TESTS = {
    f"tests/test_{name}.py" for name in ["cdse", "cli", "planetary", "query", "slstr", "store"]
}
# Only reviewed PNGs may bypass the UTF-8 text check.
FIGURES = {
    "assets/wuhan-lst-2018-2026.png": "110fcbc165f0e80a2b351c563cbf304ad055cf591be46d477c7d3d2f072d4e8d",
    "assets/wuhan-lst-2018-2026.zh-CN.png": "5e57ef6fa59d7446c7910e6ef6faad9747a5c0233b7f3578b61d18a2646ee99c",
    "assets/wuhan-lst-2018-2026-mobile.png": "24b383d61f3b5184bb2e0ab3591151cd427248e0447ae92689528fbbf5c1024e",
    "assets/wuhan-lst-2018-2026-mobile.zh-CN.png": "d70be7723a3192cda499edac285bd5e2399c7dfe2cc7deae6cb29c963fecc743",
}
SOURCE = (
    PACKAGE
    | DOCS
    | TESTS
    | set(FIGURES)
    | {
        "README.md",
        "README.zh-CN.md",
        "assets/logo.svg",
        "assets/swath-cube.svg",
        "assets/swath-cube.zh-CN.svg",
        "assets/swath-cube-mobile.svg",
        "assets/swath-cube-mobile.zh-CN.svg",
        "SECURITY.md",
        "DATA_ACCESS.md",
        "LICENSE",
        ".gitignore",
        "pyproject.toml",
    }
)
GIT = SOURCE | {".gitattributes", ".github/workflows/ci.yml", "tools/check_public.py"}


def check(label, expected, actual):
    items = set(actual)
    if items != expected or len(actual) != len(items):
        raise SystemExit(
            f"{label} unexpected {sorted(items - expected)}, missing {sorted(expected - items)}. Check duplicates."
        )
    print(f"{label} verified {len(items)} paths")


def check_license(metadata, contents):
    headers = BytesHeaderParser().parsebytes(metadata)
    expression = headers.get("License-Expression")
    files = headers.get_all("License-File")
    if expression != "LicenseRef-GRiTS-Noncommercial-1.0" or files != ["LICENSE"]:
        raise SystemExit("Expected the GRiTS noncommercial license and LICENSE in metadata")
    if contents.decode("utf-8").replace("\r\n", "\n") != (ROOT / "LICENSE").read_text(
        encoding="utf-8"
    ):
        raise SystemExit("Distribution licence differs from LICENSE")


def main(dist):
    names = (
        subprocess.check_output(
            ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], cwd=ROOT
        )
        .decode("utf-8")
        .split("\0")[:-1]
    )
    check("Git", GIT, names)
    for name in names:
        path = ROOT / name
        limit = 1024 * 1024 if name in FIGURES else 512 * 1024
        if path.is_symlink() or not path.is_file() or path.stat().st_size > limit:
            raise SystemExit(f"Unexpected file type or size {name}")
        if name in FIGURES:
            if sha256(path.read_bytes()).hexdigest() != FIGURES[name]:
                raise SystemExit(f"Unreviewed README figure {name}")
        else:
            path.read_text(encoding="utf-8")
    (wheel,) = dist.glob("*.whl")
    (archive,) = dist.glob("*.tar.gz")
    base = archive.name.removesuffix(".tar.gz")
    with tarfile.open(archive) as src:
        members = src.getmembers()
        if any(not m.isfile() for m in members):
            raise SystemExit("Only regular files are expected in the sdist")
        check(
            "sdist", {f"{base}/{name}" for name in SOURCE | {"PKG-INFO"}}, [m.name for m in members]
        )
        check_license(
            src.extractfile(f"{base}/PKG-INFO").read(), src.extractfile(f"{base}/LICENSE").read()
        )
        for name, expected in FIGURES.items():
            if sha256(src.extractfile(f"{base}/{name}").read()).hexdigest() != expected:
                raise SystemExit(f"Unexpected README figure in sdist {name}")
    metadata = {
        f"{base}.dist-info/{name}" for name in ("METADATA", "WHEEL", "entry_points.txt", "RECORD")
    }
    with zipfile.ZipFile(wheel) as whl:
        license_path = f"{base}.dist-info/licenses/LICENSE"
        check("wheel", PACKAGE | metadata | {license_path}, whl.namelist())
        check_license(whl.read(f"{base}.dist-info/METADATA"), whl.read(license_path))
        for name in PACKAGE:
            if whl.read(name).replace(b"\r\n", b"\n") != (ROOT / name).read_bytes().replace(
                b"\r\n", b"\n"
            ):
                raise SystemExit(f"Rebuild wheel after changes to {name}")


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "dist")
