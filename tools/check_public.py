"""Check a Git checkout and its two distributions against the public file list."""

import subprocess
import sys
import tarfile
import zipfile
from email.parser import BytesHeaderParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = {
    f"s3_grits/{name}.py"
    for name in ["__init__", "cdse", "cli", "demo", "grid", "planetary", "query", "slstr", "store"]
}
DOCS = {f"docs/{name}.md" for name in ["cdse", "cube", "queries", "slstr", "validation"]}
TESTS = {
    f"tests/test_{name}.py" for name in ["cdse", "cli", "planetary", "query", "slstr", "store"]
}
SOURCE = (
    PACKAGE
    | DOCS
    | TESTS
    | {
        "README.md",
        "README.zh-CN.md",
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
    if headers.get("License-Expression") != "MIT" or headers.get_all("License-File") != ["LICENSE"]:
        raise SystemExit("Expected MIT and LICENSE in package metadata")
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
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 512 * 1024:
            raise SystemExit(f"Unexpected file type or size {name}")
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
