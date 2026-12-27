"""Point and region summaries on the target grid, one overpass at a time."""

import csv
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pyarrow.parquet as pq
import zarr

from .store import SCHEMA

_META = ("observation", "platform", "cycle", "relative_orbit", "start", "end")
_COLUMNS = (
    *_META,
    "synthetic",
    "phase",
    "status",
    "west",
    "south",
    "east",
    "north",
    "target_count",
    "covered_count",
    "valid_count",
    "valid_fraction",
    "time_utc",
    "lst_k",
    "lst_c",
    "uncertainty_k",
)
_PHASES = {"day": 1, "night": 0, "unknown": -1}


def _utc(value):
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        if len(value) != 10:
            raise ValueError("Use a UTC date or an ISO timestamp with a timezone")
        return stamp.replace(tzinfo=UTC)
    return stamp.astimezone(UTC)


def _window(lon, lat, point, bounds):
    if point is not None and bounds is not None:
        raise ValueError("Select one point or one bounding box")
    # Round decimal edges so a point exactly on a boundary has a stable owner.
    x, y = np.round(lon, 8), np.round(lat, 8)
    w, s, e, n = np.round([x[0] - 0.005, y[-1] - 0.005, x[-1] + 0.005, y[0] + 0.005], 8)
    if point is not None:
        px, py = point
        if not (w <= px < e and s <= py < n):
            raise ValueError("Point outside the cube")
        col = np.searchsorted(np.round(x + 0.005, 8), px, side="right")
        row = len(y) - 1 - np.searchsorted(np.round(y[::-1] + 0.005, 8), py, side="right")
        xs, ys = slice(col, col + 1), slice(row, row + 1)
    else:
        left, bottom, right, top = (w, s, e, n) if bounds is None else bounds
        if not (w <= left < right <= e and s <= bottom < top <= n):
            raise ValueError("Expected W,S,E,N bounds inside one cube")
        cols = np.flatnonzero((x >= left) & (x < right))
        rows = np.flatnonzero((y >= bottom) & (y < top))
        if not cols.size or not rows.size:
            raise ValueError("No target cell centres in the selected region")
        xs, ys = slice(cols[0], cols[-1] + 1), slice(rows[0], rows[-1] + 1)
    edges = np.round([x[xs][0] - 0.005, y[ys][-1] - 0.005, x[xs][-1] + 0.005, y[ys][0] + 0.005], 8)
    return ys, xs, dict(zip(("west", "south", "east", "north"), edges.tolist()))


def query(
    cube: Path,
    *,
    point: tuple[float, float] | None = None,
    bounds: tuple[float, float, float, float] | None = None,
    phase: str = "all",
    platform: str = "all",
    start: str | None = None,
    end: str | None = None,
) -> list[dict]:
    """Select overpass starts in [start, end) UTC and aggregate valid target cells."""
    if phase not in ("all", "day", "night") or platform not in ("all", "S3A", "S3B"):
        raise ValueError("Expected phase all/day/night and platform all/S3A/S3B")
    since = _utc(start) if start is not None else datetime.min.replace(tzinfo=UTC)
    until = _utc(end) if end is not None else datetime.max.replace(tzinfo=UTC)
    if since >= until:
        raise ValueError("Expected start before end")
    grid = zarr.open_group(Path(cube) / "cube.zarr", mode="r")
    if grid.attrs.get("schema") != SCHEMA:
        raise ValueError("Unsupported S3-GRiTS schema")
    ys, xs, region = _window(grid["lon"][:], grid["lat"][:], point, bounds)
    keys = ("covered", "day", "valid", "lst_k", "time_us", "uncertainty_k")
    arrays = {key: grid[key] for key in keys}
    catalog = pq.ParquetFile(Path(cube) / "catalog.parquet").read(columns=list(_META)).to_pylist()
    if sorted(r["observation"] for r in catalog) != list(range(arrays["covered"].shape[0])):
        raise ValueError("Catalog indices do not match cube observations")
    result = []
    for meta in sorted(catalog, key=lambda r: _utc(r["start"])):
        if platform != "all" and meta["platform"] != platform:
            continue
        if not since <= _utc(meta["start"]) < until:
            continue
        data = {k: a[meta["observation"], ys, xs] for k, a in arrays.items()}
        for label, code in _PHASES.items():
            if phase != "all" and phase != label:
                continue
            covered = data["covered"] & (data["day"] == code)
            if not covered.any() and (label != "unknown" or data["covered"].any()):
                continue
            valid = covered & data["valid"]
            count = int(valid.sum())
            kelvin = time_utc = uncertainty = None
            if count:
                kelvin = float(data["lst_k"][valid].mean(dtype=np.float64))
                uncertainty = float(data["uncertainty_k"][valid].mean(dtype=np.float64))
                seconds = np.median(data["time_us"][valid]) / 1e6
                time_utc = datetime.fromtimestamp(seconds, UTC).isoformat().replace("+00:00", "Z")
            result.append(
                {
                    **meta,
                    "synthetic": grid.attrs["synthetic"],
                    "phase": label,
                    "status": "ok" if count else "no_valid" if covered.any() else "no_coverage",
                    **region,
                    "target_count": valid.size,
                    "covered_count": int(covered.sum()),
                    "valid_count": count,
                    "valid_fraction": count / valid.size,
                    "time_utc": time_utc,
                    "lst_k": kelvin,
                    "lst_c": kelvin - 273.15 if count else None,
                    "uncertainty_k": uncertainty,
                }
            )
    return result


def _series(rows, phase):
    times, values = [], []
    for row in rows:
        if row["phase"] != phase and row["status"] != "no_coverage":
            continue
        stamp = _utc(row["time_utc"] or row["start"])
        # Break the plotted path across long intervals, without adding observations to the CSV.
        if (
            times
            and np.isfinite(values[-1])
            and row["lst_c"] is not None
            and stamp - times[-1] > timedelta(hours=36)
        ):
            times.append(stamp)
            values.append(np.nan)
        times.append(stamp)
        values.append(row["lst_c"] if row["lst_c"] is not None else np.nan)
    return times, values


def _plot(rows, stream):
    from matplotlib.dates import AutoDateLocator, ConciseDateFormatter, DateFormatter
    from matplotlib.figure import Figure

    fig = Figure(figsize=(10, 5), layout="constrained")
    ax, support = fig.subplots(2, 1, sharex=True, height_ratios=[4, 1])
    colors = {"day": "#b95717", "night": "#156189", "unknown": "#67746d"}
    for phase, color in colors.items():
        times, values = _series(rows, phase)
        if np.isfinite(values).any():
            ax.plot(times, values, "o-", color=color, lw=1, ms=4, label=phase.title())
    if ax.lines:
        ax.legend(frameon=False, loc="best", ncols=3)
    else:
        ax.text(0.5, 0.5, "No valid observations", transform=ax.transAxes, ha="center")
        ax.set_yticks([])
    # A phase split can produce multiple rows. Count each pass once in the support panel.
    passes = {}
    for row in rows:
        group = passes.setdefault(row["observation"], [row, 0])
        group[1] += row["valid_count"]
        if row["valid_count"] > group[0]["valid_count"]:
            group[0] = row
    for row, count in passes.values():
        stamp = _utc(row["time_utc"] or row["start"])
        percent = 100 * count / row["target_count"]
        color = colors[row["phase"]] if count else "#929da4"
        support.vlines(stamp, 0, percent, color=color, alpha=0.6, linewidth=1.6)
        support.scatter(stamp, percent, color=color, s=10, marker="o" if count else "x")
    support.set_ylim(-8, 108)
    support.set_yticks([0, 50, 100], ["0%", "50%", "100%"])
    support.set_ylabel("Valid cells")
    locator = AutoDateLocator(minticks=3, maxticks=9)
    if rows:
        first, last = _utc(rows[0]["start"]), _utc(rows[-1]["end"])
        pad = max((last - first) / 40, timedelta(minutes=1))
        ax.set_xlim(first - pad, last + pad)
        ax.xaxis.set_major_locator(locator)
        if timedelta(days=3) <= last - first <= timedelta(days=60):
            ax.xaxis.set_major_formatter(DateFormatter("%d %b"))
        else:
            ax.xaxis.set_major_formatter(ConciseDateFormatter(locator))
    else:
        support.set_xticks([])
    title = "Sentinel-3 SLSTR   /   Land surface temperature"
    if any(row["synthetic"] for row in rows):
        title += "   /   Synthetic example"
    elif rows:
        years = sorted({_utc(r["start"]).year for r in rows})
        years_label = ", ".join(map(str, years))
        fig.supxlabel(
            f"Contains modified Copernicus Sentinel data {years_label}", fontsize=8, color="#526879"
        )
    ax.set_title(title, loc="left", weight="bold", pad=12)
    ax.set_ylabel("LST (°C)")
    support.set_xlabel("Observation time (UTC)")
    for axis in (ax, support):
        axis.set_axisbelow(True)
        axis.grid(axis="y", color="#dae2e8", linewidth=0.7)
        axis.spines[["top", "right"]].set_visible(False)
    fig.savefig(stream, dpi=180, format="png")


def export(rows: list[dict], csv_path: Path, plot_path: Path | None = None) -> None:
    """Write a CSV with blank missing values and an optional PNG without replacing files."""
    csv_path = Path(csv_path)
    if plot_path is not None:
        plot_path = Path(plot_path)
        if plot_path.resolve() == csv_path.resolve():
            raise ValueError("CSV and PNG require different paths")
        if plot_path.exists():
            raise FileExistsError(plot_path)
        plot_path.parent.mkdir(parents=True, exist_ok=True)
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    with csv_path.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    if plot_path is not None:
        with plot_path.open("xb") as stream:
            _plot(rows, stream)
