"""Bounded strain-based scalar mixing on a diagnostic mean wind.

Uses the Smagorinsky algebraic form Kt=(Cs Delta)^2 |S| / Sc_t.
This is an algebraic closure on a steady mean field, NOT an LES calculation.
"""
from dataclasses import asdict, dataclass

import numpy as np


@dataclass(frozen=True)
class MixingSettings:
    cs: float = 0.17
    schmidt: float = 0.7
    max_addition_m2_s: float = 10.0

    @classmethod
    def parse(cls, raw=None):
        raw = {} if raw is None else raw
        if not isinstance(raw, dict) or set(raw) - {"cs", "schmidt", "max_addition_m2_s"}:
            raise ValueError("transport.mixing has unknown settings")
        result = cls(**raw)
        for key, lo, hi in (("cs", 0, .3), ("schmidt", .1, 3), ("max_addition_m2_s", 0, 100)):
            value = getattr(result, key)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not np.isfinite(value) or not lo <= value <= hi:
                raise ValueError(f"transport.mixing.{key} must be finite in [{lo}, {hi}]")
        return result


def mixing_diffusivity(wind, solid, spacing, settings=None):
    """Compute Kt without differencing a solid zero as if it were air velocity."""
    settings = MixingSettings.parse(asdict(settings or MixingSettings()))
    solid = np.asarray(solid, dtype=bool)
    if solid.ndim != 3 or min(solid.shape) < 1:
        raise ValueError("mixing solid mask must be a nonempty 3D array")
    if len(spacing) != 3 or not np.isfinite(spacing).all() or min(spacing) <= 0:
        raise ValueError("mixing spacing must be finite positive (dz,dy,dx)")
    air = ~solid
    fields = (wind.w, wind.v, wind.u)  # component order follows z,y,x axes
    if any(np.shape(a) != solid.shape or not np.isfinite(a).all() for a in fields):
        raise ValueError("mixing velocity must be finite and match the mask")
    gradients = []
    for field in fields:
        derivatives = []
        for axis, delta in enumerate(spacing):
            a = np.moveaxis(np.asarray(field), axis, 0)
            fluid = np.moveaxis(air, axis, 0)
            difference = np.zeros_like(a, dtype=float)
            neighbours = np.zeros(a.shape, dtype=int)
            if a.shape[0] > 1:
                connected = fluid[:-1] & fluid[1:]
                slope = np.where(connected, (a[1:] - a[:-1]) / delta, 0)
                difference[:-1] += slope
                difference[1:] += slope
                neighbours[:-1] += connected
                neighbours[1:] += connected
            derivatives.append(np.moveaxis(np.divide(difference, neighbours,
                out=np.zeros_like(difference), where=neighbours > 0), 0, axis))
        gradients.append(derivatives)
    strain_squared = np.zeros(solid.shape)
    for i in range(3):
        for j in range(3):
            strain_squared += 2 * (.5 * (gradients[i][j] + gradients[j][i])) ** 2
    delta = float(np.prod(spacing)) ** (1 / 3)
    kt = (settings.cs * delta) ** 2 * np.sqrt(strain_squared) / settings.schmidt
    return np.where(air, np.minimum(kt, settings.max_addition_m2_s), 0)
