"""
Finite-volume advection-diffusion transport on a voxel grid.

Solves  dC/dt + div(uC) - div(K grad C) = S  with first-order upwind
advection, central diffusion and explicit time stepping.

Upwind, not central differencing: central is unbounded and gives negative
concentrations at a sharp front. The cost is numerical diffusion,
K_num ~ 0.5*u*dx*(1-Cr), reported by numerical_diffusion().

Flux form: fluxes are taken on cell faces and differenced, so mass is
conserved to machine precision. Check it with total_mass().

Positivity is checked on the raw update, before any correction (spec BR-10,
BR-37). A negative value beyond round-off raises NegativeConcentrationError;
round-off negatives are zeroed and the mass this adds is written to the
optional ledger, so a correction can never hide inside a green test.

All 3D arrays are [z, y, x]. Velocity components always follow the shared
project convention (u, v, w) = (x, y, z); they are mapped to array axes
internally before fluxes are computed.
"""

from __future__ import annotations

from typing import Iterable

import numpy as np

# Axis index for each spatial direction, in the project's [z, y, x] order.
AXIS_Z = 0
AXIS_Y = 1
AXIS_X = 2

# A raw negative smaller than this fraction of the field's peak is round-off.
# Upwind under the CFL limit is bounded, so anything larger is a real defect.
NEGATIVE_RTOL = 1e-9


class NegativeConcentrationError(RuntimeError):
    """The raw update went negative beyond round-off: the step is unstable."""

    def __init__(self, min_value: float, tolerance: float) -> None:
        super().__init__(
            f"raw concentration reached {min_value:.3e}, beyond the "
            f"round-off tolerance -{tolerance:.3e}; reduce dt or check the "
            "velocity field"
        )
        self.min_value = min_value
        self.tolerance = tolerance


def _face_flux_divergence_staggered(
    concentration: np.ndarray,
    face_velocity: np.ndarray,
    diffusivity: float,
    spacing_m: float,
    axis: int,
    solid: np.ndarray | None,
    closed_lower_face: bool,
) -> tuple[np.ndarray, float]:
    """Divergence and outward boundary flux from an authoritative face field."""

    c = np.moveaxis(concentration, axis, 0)
    vel = np.moveaxis(face_velocity, axis, 0)
    expected = (c.shape[0] + 1,) + c.shape[1:]
    if vel.shape != expected:
        raise ValueError(
            f"face velocity for axis {axis} has shape {vel.shape}, expected {expected}"
        )
    solid_axis = None if solid is None else np.moveaxis(solid, axis, 0)
    flux = np.zeros_like(vel, dtype=np.result_type(c, vel, float))

    if c.shape[0] >= 2:
        left = c[:-1]
        right = c[1:]
        interior_velocity = vel[1:-1]
        advective = np.where(
            interior_velocity >= 0.0,
            interior_velocity * left,
            interior_velocity * right,
        )
        k_face = interior_diffusivity(diffusivity, axis)
        diffusive = -k_face * (right - left) / spacing_m
        flux[1:-1] = advective + diffusive

    # Clean inflow and advective outflow. Diffusive domain flux is zero.
    flux[0] = np.where(vel[0] < 0.0, vel[0] * c[0], 0.0)
    flux[-1] = np.where(vel[-1] > 0.0, vel[-1] * c[-1], 0.0)
    if closed_lower_face:
        flux[0] = 0.0

    if solid_axis is not None:
        if c.shape[0] >= 2:
            flux[1:-1] = np.where(
                solid_axis[:-1] | solid_axis[1:], 0.0, flux[1:-1]
            )
        flux[0] = np.where(solid_axis[0], 0.0, flux[0])
        flux[-1] = np.where(solid_axis[-1], 0.0, flux[-1])

    face_area = 1.0  # multiplied by the two perpendicular spacings by caller
    outward_per_area = float(np.sum(np.maximum(-flux[0], 0.0)))
    outward_per_area += float(np.sum(np.maximum(flux[-1], 0.0)))
    divergence = (flux[1:] - flux[:-1]) / spacing_m
    return np.moveaxis(divergence, 0, axis), outward_per_area * face_area


def transport_step_faces(
    concentration: np.ndarray,
    face_velocity: tuple[np.ndarray, np.ndarray, np.ndarray],
    source: np.ndarray,
    diffusivity: float | Iterable[float],
    dt: float,
    *,
    dz_m: float,
    dy_m: float,
    dx_m: float,
    solid: np.ndarray | None = None,
    negative_rtol: float = NEGATIVE_RTOL,
    ledger: dict[str, float] | None = None,
) -> np.ndarray:
    """Advance one step using corrected staggered ``(uf, vf, wf)`` directly."""

    if concentration.shape != source.shape:
        raise ValueError("concentration and source must have the same shape")
    if len(face_velocity) != 3 or dt <= 0.0:
        raise ValueError("face_velocity must be (uf, vf, wf) and dt must be positive")
    if solid is not None and solid.shape != concentration.shape:
        raise ValueError("solid mask must match concentration")

    uf, vf, wf = face_velocity
    kz, ky, kx = diffusivity_components(diffusivity, concentration.shape)
    components = ((wf, kz, dz_m, 0, True, dx_m * dy_m),
                  (vf, ky, dy_m, 1, False, dx_m * dz_m),
                  (uf, kx, dx_m, 2, False, dy_m * dz_m))
    net_outflow = np.zeros_like(concentration, dtype=float)
    escaped_rate = 0.0
    for velocity, k, spacing, axis, closed_lower, area in components:
        divergence, boundary_flux = _face_flux_divergence_staggered(
            concentration, velocity, k, spacing, axis, solid, closed_lower
        )
        net_outflow += divergence
        escaped_rate += boundary_flux * area

    updated = concentration + dt * (source - net_outflow)
    cell_volume = dz_m * dy_m * dx_m
    if ledger is not None:
        ledger["emitted_kg"] = ledger.get("emitted_kg", 0.0) + float(source.sum()) * cell_volume * dt
        ledger["escaped_kg"] = ledger.get("escaped_kg", 0.0) + escaped_rate * dt

    if solid is not None:
        removed = float(np.sum(updated[solid])) * cell_volume
        if ledger is not None:
            ledger["solid_removed_kg"] = ledger.get("solid_removed_kg", 0.0) + removed
        updated = np.where(solid, 0.0, updated)

    tolerance = negative_rtol * float(np.max(np.abs(updated), initial=0.0))
    min_value = float(np.min(updated, initial=0.0))
    if min_value < -tolerance:
        raise NegativeConcentrationError(min_value, tolerance)
    negative = updated < 0.0
    if np.any(negative):
        added = -float(np.sum(updated[negative])) * cell_volume
        if ledger is not None:
            ledger["positivity_correction_kg"] = ledger.get("positivity_correction_kg", 0.0) + added
        updated = np.where(negative, 0.0, updated)
    return updated


def cfl_time_step_faces(
    face_velocity: tuple[np.ndarray, np.ndarray, np.ndarray],
    diffusivity: float | Iterable[float],
    *, dz_m: float, dy_m: float, dx_m: float, courant: float = 0.5,
) -> float:
    """Stable explicit step computed from corrected face velocities."""
    if not 0.0 < courant <= 1.0:
        raise ValueError("courant must be in (0, 1]")
    uf, vf, wf = face_velocity
    advective_rate = np.max(np.abs(uf)) / dx_m + np.max(np.abs(vf)) / dy_m + np.max(np.abs(wf)) / dz_m
    shape = (uf.shape[0], uf.shape[1], uf.shape[2] - 1)
    kz, ky, kx = diffusivity_components(diffusivity, shape)
    diffusive_rate = float(np.max(kz)) / dz_m**2 + float(np.max(ky)) / dy_m**2 + float(np.max(kx)) / dx_m**2
    if any(np.ndim(k) for k in (kz, ky, kx)):
        # A nonnegative FV update requires the SUM of outgoing advective and
        # diffusive rates. Max cell coefficients also bound their face averages.
        rate = advective_rate + 2 * diffusive_rate
        if rate <= 0:
            raise ValueError("A zero velocity and zero diffusivity impose no limit.")
        return float(courant / rate)
    limits = ([1.0 / advective_rate] if advective_rate > 0.0 else [])
    if diffusive_rate > 0.0:
        limits.append(0.5 / diffusive_rate)
    if not limits:
        raise ValueError("A zero velocity and zero diffusivity impose no limit.")
    return courant * min(limits)


def courant_number_faces(
    face_velocity: tuple[np.ndarray, np.ndarray, np.ndarray], dt: float,
    *, dz_m: float, dy_m: float, dx_m: float,
) -> float:
    uf, vf, wf = face_velocity
    return float(dt * (np.max(np.abs(uf)) / dx_m + np.max(np.abs(vf)) / dy_m + np.max(np.abs(wf)) / dz_m))


def _as_triplet(value: float | Iterable[float]) -> tuple[float, float, float]:
    """Accept a scalar or a (Kz, Ky, Kx) triplet and return a triplet."""

    if np.isscalar(value):
        return (float(value), float(value), float(value))

    values = tuple(float(item) for item in value)  # type: ignore[arg-type]

    if len(values) != 3:
        raise ValueError(
            "Expected a scalar or three values in (z, y, x) order."
        )

    return values


def diffusivity_components(value, shape):
    """Validated scalar or (Kz,Ky,Kx), each scalar or cell-centred array."""
    values = (value,) * 3 if np.isscalar(value) else tuple(value)
    if len(values) != 3:
        raise ValueError("diffusivity must be scalar or (Kz,Ky,Kx)")
    result = []
    for k in values:
        a = np.asarray(k, dtype=float)
        if (a.ndim and a.shape != shape) or not np.isfinite(a).all() or np.any(a < 0):
            raise ValueError("diffusivity must be finite, nonnegative and match the grid")
        result.append(float(a) if a.ndim == 0 else a)
    return tuple(result)


def interior_diffusivity(k, axis):
    """One shared face coefficient for both adjacent cells preserves mass."""
    if np.ndim(k) == 0:
        return k
    a = np.moveaxis(k, axis, 0)
    return .5 * (a[:-1] + a[1:])


def _face_flux_divergence(
    concentration: np.ndarray,
    velocity_component: np.ndarray,
    diffusivity: float,
    spacing_m: float,
    axis: int,
    solid: np.ndarray | None,
    closed_lower_face: bool,
) -> np.ndarray:
    """
    Net outflow per unit volume along one axis: (F[i+1/2] - F[i-1/2]) / spacing.

    Domain faces are open, with clean inflow. `closed_lower_face` makes the
    first face zero-flux, which is how the ground is represented in z.
    Building faces carry zero flux, so air cannot pass through a wall.
    """

    n = concentration.shape[axis]

    # Move the working axis to the front so slicing stays readable.
    c = np.moveaxis(concentration, axis, 0)
    vel = np.moveaxis(velocity_component, axis, 0)

    solid_axis = None if solid is None else np.moveaxis(solid, axis, 0)

    flux = np.zeros((n + 1,) + c.shape[1:], dtype=c.dtype)

    # ---- interior faces: between cell i-1 (left) and cell i (right) -------
    # An axis one cell thick has no interior face. That is the 2D-slice case
    # and is legitimate, so skip rather than refuse.
    if n >= 2:
        c_left = c[:-1]
        c_right = c[1:]

        vel_face = 0.5 * (vel[:-1] + vel[1:])

        # Upwind: take the value from whichever side the flow comes FROM.
        advective = np.where(vel_face >= 0.0, vel_face * c_left, vel_face * c_right)

        diffusive = -diffusivity * (c_right - c_left) / spacing_m

        flux[1:-1] = advective + diffusive

    # ---- domain faces ------------------------------------------------------
    # Outflow carries material away; inflow brings clean air, so it adds none.
    flux[0] = np.where(vel[0] >= 0.0, 0.0, vel[0] * c[0])
    flux[-1] = np.where(vel[-1] >= 0.0, vel[-1] * c[-1], 0.0)

    if closed_lower_face:
        flux[0] = 0.0

    # ---- walls -------------------------------------------------------------
    if solid_axis is not None:
        if n >= 2:
            blocked = solid_axis[:-1] | solid_axis[1:]
            flux[1:-1] = np.where(blocked, 0.0, flux[1:-1])

        flux[0] = np.where(solid_axis[0], 0.0, flux[0])
        flux[-1] = np.where(solid_axis[-1], 0.0, flux[-1])

    divergence = (flux[1:] - flux[:-1]) / spacing_m

    return np.moveaxis(divergence, 0, axis)


def transport_step(
    concentration: np.ndarray,
    velocity: tuple[np.ndarray, np.ndarray, np.ndarray],
    source: np.ndarray,
    diffusivity: float | Iterable[float],
    dt: float,
    *,
    dz_m: float = 1.0,
    dy_m: float = 1.0,
    dx_m: float = 1.0,
    solid: np.ndarray | None = None,
    ground_is_reflective: bool = True,
    negative_rtol: float = NEGATIVE_RTOL,
    ledger: dict[str, float] | None = None,
) -> np.ndarray:
    """
    Advance the concentration field by one explicit finite-volume step.

    concentration  [z, y, x], kg/m^3
    velocity       (u, v, w) cell-centred, where u->x, v->y, w->z, m/s
    source         [z, y, x] emission rate, kg/m^3/s
    diffusivity    m^2/s; scalar or (Kz, Ky, Kx)
    dt             seconds; choose it with cfl_time_step()
    solid          optional [z, y, x] bool mask, True = building
    negative_rtol  round-off allowance for negatives, relative to the peak
    ledger         optional dict; accumulates, in kg,
                   "positivity_correction_kg" (mass added by zeroing
                   round-off negatives) and "solid_removed_kg" (mass found
                   in building voxels and dropped)

    Raises NegativeConcentrationError when the raw update is negative beyond
    the allowance.
    """

    if concentration.shape != source.shape:
        raise ValueError("concentration and source must have the same shape")

    if len(velocity) != 3:
        raise ValueError("velocity must be (u, v, w) with u->x, v->y, w->z")

    for component in velocity:
        if component.shape != concentration.shape:
            raise ValueError("each velocity component must match concentration")

    if solid is not None and solid.shape != concentration.shape:
        raise ValueError("solid mask must match concentration")

    if dt <= 0.0:
        raise ValueError("dt must be positive")

    k_z, k_y, k_x = _as_triplet(diffusivity)

    u, v, w = velocity

    # Arrays are stored [z, y, x], but velocity tuples use the physical
    # component convention (u, v, w) = (x, y, z). Map components to array
    # axes explicitly so storage order can never silently redefine meaning.
    axis_components = (w, v, u)
    spacing = (dz_m, dy_m, dx_m)
    diffusivities = (k_z, k_y, k_x)

    net_outflow = np.zeros_like(concentration)

    for axis, (velocity_component, spacing_m, k) in enumerate(
        zip(axis_components, spacing, diffusivities)
    ):
        net_outflow = net_outflow + _face_flux_divergence(
            concentration=concentration,
            velocity_component=velocity_component,
            diffusivity=k,
            spacing_m=spacing_m,
            axis=axis,
            solid=solid,
            closed_lower_face=(axis == AXIS_Z and ground_is_reflective),
        )

    updated = concentration + dt * (source - net_outflow)

    cell_volume = dz_m * dy_m * dx_m

    if solid is not None:
        if ledger is not None:
            removed = float(np.sum(updated[solid])) * cell_volume
            ledger["solid_removed_kg"] = ledger.get("solid_removed_kg", 0.0) + removed
        updated = np.where(solid, 0.0, updated)

    # Check the raw update, before any correction touches it.
    tolerance = negative_rtol * float(np.max(np.abs(updated), initial=0.0))
    min_value = float(np.min(updated, initial=0.0))

    if min_value < -tolerance:
        raise NegativeConcentrationError(min_value, tolerance)

    negative = updated < 0.0

    if np.any(negative):
        if ledger is not None:
            added = -float(np.sum(updated[negative])) * cell_volume
            ledger["positivity_correction_kg"] = (
                ledger.get("positivity_correction_kg", 0.0) + added
            )
        updated = np.where(negative, 0.0, updated)

    return updated


def cfl_time_step(
    velocity: tuple[np.ndarray, np.ndarray, np.ndarray],
    diffusivity: float | Iterable[float],
    *,
    dz_m: float,
    dy_m: float,
    dx_m: float,
    courant: float = 0.5,
) -> float:
    """
    Largest stable explicit time step, times a safety factor.

    Velocity follows the project convention (u, v, w) = (x, y, z).
    Two limits, smaller wins: Courant dt*(|u|/dx + |v|/dy + |w|/dz) <= 1,
    and von Neumann dt <= 0.5 / (Kz/dz^2 + Ky/dy^2 + Kx/dx^2).
    """

    if not 0.0 < courant <= 1.0:
        raise ValueError("courant must be in (0, 1]")

    u, v, w = velocity

    advective_rate = (
        np.max(np.abs(u)) / dx_m
        + np.max(np.abs(v)) / dy_m
        + np.max(np.abs(w)) / dz_m
    )

    k_z, k_y, k_x = _as_triplet(diffusivity)

    diffusive_rate = k_z / dz_m**2 + k_y / dy_m**2 + k_x / dx_m**2

    limits = []

    if advective_rate > 0.0:
        limits.append(1.0 / advective_rate)

    if diffusive_rate > 0.0:
        limits.append(0.5 / diffusive_rate)

    if not limits:
        raise ValueError("A zero velocity and zero diffusivity impose no limit.")

    return courant * min(limits)


def courant_number(
    velocity: tuple[np.ndarray, np.ndarray, np.ndarray],
    dt: float,
    *,
    dz_m: float,
    dy_m: float,
    dx_m: float,
) -> float:
    """Courant number actually realised by a given time step."""

    u, v, w = velocity

    return float(
        dt
        * (
            np.max(np.abs(u)) / dx_m
            + np.max(np.abs(v)) / dy_m
            + np.max(np.abs(w)) / dz_m
        )
    )


def numerical_diffusion(
    speed_m_s: float,
    spacing_m: float,
    courant: float,
) -> float:
    """
    Artificial diffusivity from first-order upwind: 0.5*u*dx*(1-Cr), m^2/s.

    Report it next to the physical K. When the two are comparable, the plume
    is spread by the scheme as much as by the atmosphere.
    """

    if not 0.0 <= courant <= 1.0:
        raise ValueError("courant must be in [0, 1]")

    return 0.5 * abs(speed_m_s) * spacing_m * (1.0 - courant)


def total_mass(
    concentration: np.ndarray,
    *,
    dz_m: float,
    dy_m: float,
    dx_m: float,
) -> float:
    """Total pollutant mass in the domain, kg. Used by the conservation check."""

    return float(np.sum(concentration) * dz_m * dy_m * dx_m)
