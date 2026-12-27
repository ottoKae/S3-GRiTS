"""One-degree GRiTS windows and spherical nearest-centre matching."""

from dataclasses import dataclass
from math import cos, radians

import numpy as np
from scipy.spatial import cKDTree

RADIUS_M = 6_371_008.8
LIMIT_M = 1000.0


def _label(w, s):
    return f"{'N' if s >= 0 else 'S'}{abs(s):02}_{'E' if w >= 0 else 'W'}{abs(w):03}"


@dataclass(frozen=True)
class Grid:
    west: int
    south: int

    def __post_init__(self):
        if not (
            isinstance(self.west, int)
            and isinstance(self.south, int)
            and -180 <= self.west < 180
            and -90 <= self.south < 90
        ):
            raise ValueError("Expected integer southwest corner in [-180,180) x [-90,90)")

    @property
    def id(self):
        return _label(self.west, self.south)

    @property
    def parent(self):
        return _label(self.west // 5 * 5, self.south // 5 * 5) + "_5D"

    @property
    def bounds(self):
        return self.west, self.south, self.west + 1, self.south + 1

    def padded(self):
        w, s, e, n = self.bounds
        edge = max(abs(s), abs(n)) + 0.01
        pad = 0.01 / cos(radians(edge)) if edge < 90 else 180
        # Read both sides near the dateline. The final spherical search clips by distance.
        if w - pad < -180 or e + pad > 180:
            return -180, max(-90, s - 0.01), 180, min(90, n + 0.01)
        return w - pad, s - 0.01, e + pad, n + 0.01

    @property
    def lat(self):
        return self.south + 1 - (np.arange(100) + 0.5) / 100

    @property
    def lon(self):
        return self.west + (np.arange(100) + 0.5) / 100


def _xyz(lat, lon):
    phi, lam = np.deg2rad(np.asarray([lat, lon], dtype=np.float64))
    return np.column_stack((np.cos(phi) * np.cos(lam), np.cos(phi) * np.sin(lam), np.sin(phi)))


def nearest(src_lat, src_lon, dst_lat, dst_lon, limit_m):
    """Return flat source indices and great-circle metres, before any quality filter."""
    src = (np.abs(src_lat) <= 90) & (np.abs(src_lon) <= 180)
    dst = (np.abs(dst_lat) <= 90) & (np.abs(dst_lon) <= 180)
    index = np.full(len(dst), -1, dtype=np.int64)
    distance = np.full(len(dst), np.nan, dtype=np.float32)
    if src.any() and dst.any():
        tree = cKDTree(_xyz(np.asarray(src_lat)[src], np.asarray(src_lon)[src]))
        d, i = tree.query(_xyz(np.asarray(dst_lat)[dst], np.asarray(dst_lon)[dst]))
        arc = 2 * RADIUS_M * np.arcsin(np.minimum(d / 2, 1))
        take = arc <= limit_m
        target = np.flatnonzero(dst)[take]
        index[target] = np.flatnonzero(src)[i[take]]
        distance[target] = arc[take]
    return index, distance
