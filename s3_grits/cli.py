"""Command line interface for one-degree Sentinel-3 LST batches."""

import argparse
import hashlib
import json
from pathlib import Path
from threading import Lock

from . import cdse, planetary
from .grid import Grid
from .query import export, query
from .store import build, validate


class TransferBudget:
    """One durable charge per product request, shared by a plan's worker threads."""

    def __init__(self, directory, plan, limit):
        keys = sorted((r["name"], r["size"]) for r in plan["products"])
        key = hashlib.sha256(json.dumps([plan["provider"], keys]).encode()).hexdigest()[:24]
        self.path = directory / f".s3-budget-{key}.json"
        self.lock = Lock()
        self.limit = limit
        if self.path.is_symlink():
            raise ValueError("Invalid transfer ledger")
        self.reserved = (
            json.loads(self.path.read_text(encoding="utf-8"))["reserved"]
            if self.path.exists()
            else 0
        )
        if type(self.reserved) is not int or self.reserved < 0:
            raise ValueError("Invalid transfer ledger")

    def reserve(self, size):
        # Charge before the request. A crash must not silently restore the budget.
        with self.lock:
            total = self.reserved + size
            if total > self.limit:
                raise ValueError(
                    f"Transfer exceeds --max-mib ({self.reserved} bytes reserved, {size} requested)"
                )
            part = self.path.with_suffix(".tmp")
            if part.is_symlink():
                raise ValueError("Invalid transfer ledger")
            part.write_text(json.dumps({"reserved": total}), encoding="utf-8")
            part.replace(self.path)
            self.reserved = total


def _plan(path):
    plan = json.loads(path.read_text(encoding="utf-8"))
    if plan["provider"] not in ("pc", "cdse") or not plan["products"]:
        raise ValueError("Unknown provider or empty inventory")
    names = set()
    for r in plan["products"]:
        cdse.parse_name(r["name"])
        if not r["name"].endswith(".SEN3") or r["name"] in names or r["size"] <= 0:
            raise ValueError("Invalid or repeated inventory product")
        if plan["provider"] == "pc" and r["size"] != sum(a["size"] for a in r["assets"]):
            raise ValueError("Inconsistent asset sizes")
        names.add(r["name"])
    return plan


def _verify(path, size, md5):
    if path.is_symlink() or path.stat().st_size != size:
        raise ValueError(f"Missing or inconsistent product component {path.name}")
    with path.open("rb") as f:
        if hashlib.file_digest(f, "md5").hexdigest() != md5.lower():
            raise ValueError(f"Source changed since inventory: {path.name}")


def _inputs(plan, raw):
    paths = []
    for r in plan["products"]:
        if plan["provider"] == "pc":
            path = raw / r["name"]
            for a in r["assets"]:
                planetary._validate(r["name"], a)
                _verify(path / a["file"], a["size"], a["md5"])
            if {p.name for p in path.glob("*.nc")} != {
                a["file"] for a in r["assets"] if a["file"].endswith(".nc")
            }:
                raise ValueError("NetCDF components differ from the requested inventory")
        else:
            path = raw / (r["name"] + ".zip")
            _verify(path, r["size"], r["checksum"]["MD5"])
        paths.append(path)
    return paths


def _grid(parser, required=False):
    parser.add_argument("--grid", nargs=2, type=int, metavar=("WEST", "SOUTH"), required=required)


def parser():
    p = argparse.ArgumentParser(prog="s3-grits", description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)
    inv = sub.add_parser(
        "inventory", help="List intersecting NTC products without downloading them"
    )
    _grid(inv, required=True)
    inv.add_argument("--start", required=True, help="First UTC date YYYY-MM-DD")
    inv.add_argument("--end", required=True, help="Exclusive UTC date YYYY-MM-DD")
    inv.add_argument("--provider", choices=["pc", "cdse"], default="pc")
    inv.add_argument("--core", action="store_true", help="PC only, omit optional ancillary inputs")
    inv.add_argument("plan", type=Path)
    get = sub.add_parser("download", help="Fetch and verify a reviewed inventory")
    get.add_argument("plan", type=Path)
    get.add_argument("raw", type=Path)
    get.add_argument(
        "--max-mib",
        required=True,
        type=int,
        help="Plan and cumulative product request limit in MiB",
    )
    get.add_argument("--workers", type=int, default=4, help="Parallel PC products (1 to 12)")
    make = sub.add_parser("build", help="Build from a verified inventory or local SEN3 products")
    make.add_argument("raw", type=Path)
    make.add_argument("cube", type=Path)
    origin = make.add_mutually_exclusive_group(required=True)
    origin.add_argument("--plan", type=Path)
    _grid(origin)
    check = sub.add_parser("validate", help="Recheck hashes, catalog, masks and spatial metadata")
    check.add_argument("cube", type=Path)
    check.add_argument(
        "--raw", type=Path, help="Also replay original granules and compare all fields"
    )
    q = sub.add_parser("query", help="Export target-grid time series")
    q.add_argument("cube", type=Path)
    q.add_argument("csv", type=Path)
    window = q.add_mutually_exclusive_group()
    window.add_argument("--point", nargs=2, type=float, metavar=("LON", "LAT"))
    window.add_argument("--bounds", nargs=4, type=float, metavar=("W", "S", "E", "N"))
    q.add_argument("--phase", choices=["all", "day", "night"], default="all")
    q.add_argument("--platform", choices=["all", "S3A", "S3B"], default="all")
    q.add_argument("--start")
    q.add_argument("--end")
    q.add_argument("--plot", type=Path)
    demo = sub.add_parser("demo", help="Create a new, explicitly synthetic offline example")
    demo.add_argument("output", type=Path)
    return p


def run(args):
    if args.command == "inventory":
        grid = Grid(*args.grid)
        if args.provider == "pc":
            rows = planetary.discover(grid.bounds, args.start, args.end, args.core)
        elif args.core:
            raise ValueError("--core is supported only on pc")
        else:
            rows = cdse.discover(grid.bounds, args.start, args.end)
        result = {
            "provider": args.provider,
            "grid": args.grid,
            "start": args.start,
            "end": args.end,
            "products": rows,
        }
        args.plan.parent.mkdir(parents=True, exist_ok=True)
        with args.plan.open("x", encoding="utf-8") as stream:
            json.dump(result, stream, indent=2)
        return {"products": len(rows), "bytes": sum(r["size"] for r in rows)}
    if args.command == "download":
        plan = _plan(args.plan)
        rows = plan["products"]
        size = sum(r["size"] for r in rows)
        if size > args.max_mib * 2**20:
            raise ValueError(f"Inventory exceeds --max-mib, planned {size} bytes")
        budget = TransferBudget(args.raw, plan, args.max_mib * 2**20)
        if plan["provider"] == "pc":
            planetary.download(rows, args.raw, args.workers, reserve=budget.reserve)
        else:
            for row in rows:
                cdse.download(row, args.raw, reserve=budget.reserve)
        return {"products": len(rows), "bytes": size, "reserved_bytes": budget.reserved}
    if args.command == "build":
        if args.plan:
            plan = _plan(args.plan)
            return build(
                _inputs(plan, args.raw), args.cube, Grid(*plan["grid"]), inventory=plan["products"]
            )
        paths = [p for p in args.raw.iterdir() if p.name.endswith((".SEN3", ".SEN3.zip"))]
        return build(paths, args.cube, Grid(*args.grid))
    if args.command == "validate":
        return validate(args.cube, args.raw)
    if args.command == "query":
        for output in [args.csv, args.plot]:
            if output and output.resolve().is_relative_to(args.cube.resolve()):
                raise ValueError("Export outside the batch to preserve its checksums")
        rows = query(
            args.cube,
            point=args.point,
            bounds=args.bounds,
            phase=args.phase,
            platform=args.platform,
            start=args.start,
            end=args.end,
        )
        export(rows, args.csv, args.plot)
        return {"rows": len(rows), "with_values": sum(r["status"] == "ok" for r in rows)}
    from .demo import demo

    return demo(args.output)


def main(argv=None):
    cli = parser()
    try:
        print(json.dumps(run(cli.parse_args(argv))))
    except (OSError, ValueError, KeyError) as exc:
        cli.error(str(exc))


if __name__ == "__main__":
    main()
