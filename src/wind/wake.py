"""Mean lee-side wind initialization, followed by mass projection.

This is a documented subset/adaptation of URock (Bernard et al., 2023,
doi:10.5194/gmd-16-5703-2023, A4 and B3), not a complete URock solver.
No momentum equation or transient turbulence is solved. See docs/WIND_MODEL.md.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np
from scipy.ndimage import label

MODEL = "lee-wake-v1"


@dataclass(frozen=True)
class WakeSettings:
    cavity_strength: float = 0.75
    wake_length_factor: float = 3.0

    @classmethod
    def parse(cls, raw=None):
        if raw is None:
            raw = {}
        if not isinstance(raw, dict) or set(raw) - {"cavity_strength", "wake_length_factor"}:
            raise ValueError("wind.wake must contain only cavity_strength, wake_length_factor")
        settings = cls(**raw)
        for key, lower, upper in (("cavity_strength", 0, 1), ("wake_length_factor", 1.01, 10)):
            value = getattr(settings, key)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not np.isfinite(value) or not lower <= value <= upper:
                raise ValueError(f"wind.wake.{key} must be finite in [{lower}, {upper}]")
        return settings


def _facade(cross, cells_x, cells_y, ex, ey, dx, dy):
    """Farthest intersection of each wind-parallel ray with footprint cells.

    Slab intersections with the actual voxel rectangles avoid inventing a wall
    across gaps in an irregular footprint. Coordinates are in projected metres.
    """
    last = np.full(cross.shape, -np.inf)
    nx, ny = -ey, ex
    for cx, cy in zip(cells_x, cells_y):
        low = np.full(cross.shape, -np.inf)
        high = np.full(cross.shape, np.inf)
        valid = np.ones(cross.shape, dtype=bool)
        for centre, half, along, normal in ((cx, dx / 2, ex, nx), (cy, dy / 2, ey, ny)):
            if abs(along) < 1e-12:
                valid &= np.abs(normal * cross - centre) <= half + 1e-12
            else:
                a = (centre - half - normal * cross) / along
                b = (centre + half - normal * cross) / along
                low = np.maximum(low, np.minimum(a, b))
                high = np.minimum(high, np.maximum(a, b))
        last = np.maximum(last, np.where(valid & (low <= high), high, -np.inf))
    return last


def initialize_wake(u0, v0, w0, solid, *, dx, dy, dz, settings=None):
    """Return initialized fields and diagnostics without mutating caller inputs.

    Overlap rule: strongest signed along-wind effect wins, never add deficits.
    Connected footprint columns of identical roof height form one block. This
    preserves stepped heights but is a voxel approximation of stacked buildings.
    """
    settings = settings or WakeSettings()
    # Validate dataclass callers too, not only configuration dictionaries.
    settings = WakeSettings.parse(asdict(settings))
    fields = tuple(np.asarray(a, dtype=float).copy() for a in (u0, v0, w0))
    solid = np.asarray(solid, dtype=bool)
    if solid.ndim != 3 or min(solid.shape) < 1 or any(a.shape != solid.shape or not np.isfinite(a).all() for a in fields):
        raise ValueError("wake fields must be finite matching 3D [z,y,x] arrays")
    spacing = np.asarray((dx, dy, dz), dtype=float)
    if not np.isfinite(spacing).all() or np.any(spacing <= 0):
        raise ValueError("wake grid spacing must be finite and positive")
    info = {"model": MODEL, "settings": asdict(settings), "blocks": 0,
            "cavity_cells": 0, "wake_cells": 0, "unresolved_blocks": 0}
    nz, ny, nx = solid.shape
    roofs = solid.sum(axis=0)
    grounded = np.arange(nz)[:, None, None] < roofs
    if not np.array_equal(solid, grounded):
        raise ValueError("lee-wake-v1 requires ground-connected, vertically contiguous solid columns")
    air = ~solid
    if not air.any():
        raise ValueError("wake domain must contain air")
    # This initialization expects an inlet with one horizontal direction.
    u, v, w = fields
    ex, ey = float(np.mean(u[air])), float(np.mean(v[air]))
    speed = np.hypot(ex, ey)
    if speed < 1e-8:
        info["calm"] = True
        return (*fields, info)
    ex, ey = ex / speed, ey / speed
    along0 = ex * u + ey * v
    cross0 = -ey * u + ex * v
    if np.max(np.abs(cross0[air]), initial=0) > 1e-6 * max(np.max(np.abs(along0[air])), 1):
        raise ValueError("wake inlet must have one horizontal direction")
    yy, xx = np.meshgrid((np.arange(ny) + .5) * dy, (np.arange(nx) + .5) * dx, indexing="ij")
    along_xy = ex * xx + ey * yy
    cross_xy = -ey * xx + ex * yy
    z = (np.arange(nz) + .5) * dz
    # Inlet speed at each height must exclude solid zeros.
    count = air.sum(axis=(1, 2))
    profile = np.divide(np.where(air, along0, 0).sum(axis=(1, 2)), count,
                        out=np.zeros(nz), where=count > 0)
    if np.any(count == 0):
        raise ValueError("wake inlet requires air at every vertical level")
    corrected = along0.copy()
    cavity_seen = np.zeros(solid.shape, bool)
    wake_seen = np.zeros(solid.shape, bool)
    for roof in np.unique(roofs[roofs > 0]):
        components, total = label(roofs == roof)
        for component in range(1, total + 1):
            rows, cols = np.nonzero(components == component)
            cx, cy = xx[rows, cols], yy[rows, cols]
            s = ex * cx + ey * cy
            t = -ey * cx + ex * cy
            along_half = (abs(ex) * dx + abs(ey) * dy) / 2
            cross_half = (abs(ey) * dx + abs(ex) * dy) / 2
            width = float(np.ptp(t) + 2 * cross_half)
            length = float(np.ptp(s) + 2 * along_half)
            height = float(roof * dz)
            ratio = length / height
            cavity_length = 1.8 * width / (ratio ** .3 * (1 + .24 * ratio))
            info["blocks"] += 1
            if cavity_length < 2 * min(dx, dy) or roof < 2:
                info["unresolved_blocks"] += 1
                continue
            distance = along_xy - _facade(cross_xy, cx, cy, ex, ey, dx, dy)
            cross_ratio = (cross_xy - (float(t.min()) + float(t.max())) / 2) / (width / 2)
            # Finite footprint support and a shrinking ellipsoidal cavity.
            shape = 1 - cross_ratio[None, :, :] ** 2 - (z[:, None, None] / height) ** 2
            local_length = cavity_length * np.sqrt(np.maximum(shape, 0))
            d = distance[None, :, :]
            supported = air & np.isfinite(d) & (d > 0) & (local_length > 0)
            q = np.divide(d, local_length, out=np.full(solid.shape, np.inf), where=local_length > 0)
            cavity = supported & (q < 1)
            wake = supported & (q >= 1) & (q < settings.wake_length_factor)
            roof_speed = float(np.interp(height, z, profile))
            # B3 negative velocity; lateral taper/local length are adaptations.
            candidate = np.broadcast_to(profile[:, None, None], solid.shape).copy()
            candidate[cavity] = -settings.cavity_strength * roof_speed * (1 - q[cavity]) ** 2
            # Positive wake recovery, smoothly reaching the inlet at 3 Lc.
            # This explicitly avoids the ambiguous sign of printed URock B4.
            taper = np.maximum(0, 1 - (q[wake] - 1) / (settings.wake_length_factor - 1)) ** 2
            candidate[wake] *= 1 - q[wake] ** -1.5 * taper
            affected = cavity | wake
            corrected[affected] = np.minimum(corrected[affected], candidate[affected])
            cavity_seen |= cavity
            wake_seen |= wake
    u = ex * corrected - ey * cross0
    v = ey * corrected + ex * cross0
    u[solid] = v[solid] = w[solid] = 0
    info.update(cavity_cells=int(cavity_seen.sum()), wake_cells=int(wake_seen.sum()))
    return u, v, w, info
