"""Observable scientific contracts for the production mean-wake pipeline."""
import hashlib
import json
import subprocess
import sys
import uuid
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
import xarray as xr
import yaml

from src.fv_operator import SparseFVStepper
from src.solver import TRANSPORT, validate_manifest, wall_flux_max
from src.wind import project_mass_consistent
from src.wind.mixing import MixingSettings, mixing_diffusivity
from src.wind.wake import MODEL, WakeSettings, initialize_wake


def test_default_candidate_preserves_frozen_transfer_strength():
    """The shipped candidate must match the external validation setting."""
    assert WakeSettings.parse({}).cavity_strength == .75

ROOT = Path(__file__).resolve().parents[1]


def block_case():
    shape = (12, 16, 40)
    solid = np.zeros(shape, bool)
    solid[:4, 6:10, 12:16] = True
    u = np.where(solid, 0, 2.)
    zero = np.zeros(shape)
    return u, zero, zero.copy(), solid


def seed(case, **kwargs):
    return initialize_wake(*case, dx=1, dy=1, dz=1,
                           settings=WakeSettings(**kwargs))


@pytest.fixture(scope="module")
def projected():
    case = block_case()
    u, v, w, info = seed(case)
    solid = case[-1]
    wind = project_mass_consistent(u, v, w, solid, dx=1, dy=1, dz=1,
                                  method="cg", tolerance=1e-9)
    return wind, solid, info


def test_reverse_flow_survives_projection_and_walls_are_impermeable(projected):
    wind, solid, info = projected
    assert info["cavity_cells"] > 0 and info["wake_cells"] > 0
    assert np.min(wind.u[:3, 7:9, 16:20]) < -.01
    assert np.max(np.abs(wind.divergence_after[~solid])) < 1e-8
    assert wall_flux_max(wind, solid) == 0
    assert np.all(wind.u[solid] == 0)


def test_normal_initialization_applies_wake_without_flags_and_does_not_mutate():
    case = block_case()
    original = [a.copy() for a in case]
    result = initialize_wake(*case, dx=1, dy=1, dz=1)
    for a, b in zip(case, original):
        np.testing.assert_array_equal(a, b)
    assert result[3]["model"] == MODEL
    assert np.min(result[0][~case[-1]]) < 0


def test_rotation_swaps_velocity_and_array_axes():
    u, v, w, solid = block_case()
    x = seed((u, v, w, solid))
    y = seed((v.swapaxes(1, 2), u.swapaxes(1, 2), w.swapaxes(1, 2), solid.swapaxes(1, 2)))
    np.testing.assert_allclose(x[0], y[1].swapaxes(1, 2), atol=1e-12)
    np.testing.assert_allclose(x[1], y[0].swapaxes(1, 2), atol=1e-12)
    assert x[3]["cavity_cells"] == y[3]["cavity_cells"]


@pytest.mark.parametrize("angle", [25, 110, 205, 290])
def test_oblique_inlet_and_non_square_cells_are_finite(angle):
    u, v, w, solid = block_case()
    r = np.deg2rad(angle)
    result = initialize_wake(u * np.cos(r), u * np.sin(r), w, solid,
        dx=2, dy=1.5, dz=.7, settings=WakeSettings())
    assert all(np.isfinite(a).all() for a in result[:3])
    assert result[3]["cavity_cells"] > 0
    along = result[0] * np.cos(r) + result[1] * np.sin(r)
    assert np.min(along[~solid]) < 0


def test_calm_and_empty_scene_do_not_invent_wind():
    u, v, w, solid = block_case()
    calm = seed((v, w, w.copy(), solid))
    assert calm[3]["calm"] and np.count_nonzero(calm[0]) == 0
    solid[:] = False
    u[:] = 2
    no_building = seed((u, v, w, solid))
    np.testing.assert_array_equal(no_building[0], u)


def test_overlapping_and_boundary_blocks_are_bounded_and_deterministic():
    u, v, w, solid = block_case()
    solid[:6, 4:8, 21:25] = True
    solid[:3, 9:13, -2:] = True
    u[solid] = 0
    a, b = seed((u, v, w, solid)), seed((u, v, w, solid))
    assert a[3]["blocks"] == 3
    assert a[0].min() >= -2 and a[0].max() <= 2
    np.testing.assert_array_equal(a[0], b[0])


def test_underresolved_block_is_reported_without_a_fake_cavity():
    solid = np.zeros((4, 5, 8), bool)
    solid[0, 2, 3] = True
    u = np.where(solid, 0, 1.)
    out = seed((u, np.zeros_like(u), np.zeros_like(u), solid))
    assert out[3]["unresolved_blocks"] == 1
    assert out[3]["cavity_cells"] == 0


def test_irregular_facade_does_not_fill_an_open_footprint_gap():
    # A U-shaped block opens downwind. At the middle ray, the real rear wall
    # ends at x=8, not at the far end of either wing (x=15).
    solid = np.zeros((12, 18, 35), bool)
    solid[:6, 4:12, 5:8] = True
    solid[:6, 4:5, 8:15] = True
    solid[:6, 11:12, 8:15] = True
    u = np.where(solid, 0, 2.)
    result = seed((u, np.zeros_like(u), np.zeros_like(u), solid))
    assert not solid[1, 7, 10]
    assert result[0][1, 7, 10] < 0


def test_wake_refuses_a_nonparallel_inlet_instead_of_choosing_an_arbitrary_direction():
    u, v, w, solid = block_case()
    v[:, :, 20:] = .3
    with pytest.raises(ValueError, match="one horizontal direction"):
        seed((u, v, w, solid))


@pytest.mark.parametrize("bad", [dict(mode="unknown"), dict(cavity_strength=-1),
    dict(cavity_strength=True), dict(wake_length_factor=np.nan), dict(unused=1)])
def test_bad_wake_settings_rejected(bad):
    with pytest.raises((ValueError, TypeError)):
        WakeSettings.parse(bad)


def test_non_ground_connected_and_nonfinite_inputs_rejected():
    u, v, w, solid = block_case()
    solid[0, 6, 12] = False
    with pytest.raises(ValueError, match="ground-connected"):
        seed((u, v, w, solid))
    solid[:] = False
    u[0, 0, 0] = np.nan
    with pytest.raises(ValueError, match="finite"):
        seed((u, v, w, solid))


def test_shear_mixing_matches_analytic_form_and_cap():
    shape = (8, 5, 6)
    dz, dy, dx = 2., 3., 4.
    slope = .4
    u = np.broadcast_to((np.arange(8) * dz * slope)[:, None, None], shape)
    wind = SimpleNamespace(u=u, v=np.zeros(shape), w=np.zeros(shape))
    settings = MixingSettings(max_addition_m2_s=100)
    k = mixing_diffusivity(wind, np.zeros(shape, bool), (dz, dy, dx), settings)
    expected = (settings.cs * (dx * dy * dz) ** (1 / 3)) ** 2 * slope / settings.schmidt
    np.testing.assert_allclose(k, expected, rtol=1e-12)
    capped = mixing_diffusivity(wind, np.zeros(shape, bool), (dz, dy, dx), replace(settings, max_addition_m2_s=.001))
    assert capped.max() == .001


def test_solid_zero_is_not_a_spurious_velocity_gradient():
    u, v, w, solid = block_case()
    k = mixing_diffusivity(SimpleNamespace(u=u, v=v, w=w), solid, (1, 1, 1), MixingSettings())
    assert np.count_nonzero(k) == 0
    tiny = SimpleNamespace(u=np.ones((1, 1, 1)), v=np.zeros((1, 1, 1)), w=np.zeros((1, 1, 1)))
    assert mixing_diffusivity(tiny, np.zeros((1, 1, 1), bool), (1, 1, 1), MixingSettings()).item() == 0


@pytest.mark.parametrize("bad", [dict(mode="bad"), dict(cs=-1), dict(schmidt=0),
    dict(max_addition_m2_s=float("inf")), dict(cs=True)])
def test_invalid_mixing_rejected(bad):
    with pytest.raises(ValueError):
        MixingSettings.parse(bad)


def test_variable_diffusion_two_cell_exchange_is_conservative():
    c = np.array([[[1., 0.]]])
    faces = (np.zeros((1, 1, 3)), np.zeros((1, 2, 2)), np.zeros((2, 1, 2)))
    k = np.array([[[1., 3.]]])
    out = TRANSPORT.transport_step_faces(c, faces, np.zeros_like(c), (0, 0, k), .1, dx_m=1, dy_m=1, dz_m=1)
    np.testing.assert_allclose(out, [[[.8, .2]]])
    assert out.sum() == pytest.approx(1.)


def test_variable_mixing_faces_and_sparse_match_with_positive_mass_budget(projected):
    wind, solid, _ = projected
    faces = wind.uf, wind.vf, wind.wf
    rng = np.random.default_rng(823)
    k = tuple(rng.uniform(.02, .8, size=solid.shape) for _ in range(3))
    c = rng.uniform(0, 1e-10, solid.shape)
    c[solid] = 0
    initial_mass = float(c.sum())
    source = np.zeros_like(c)
    source[0, 7, 4] = 1e-12
    sparse = SparseFVStepper(faces, source, k, solid, (1, 1, 1), TRANSPORT)
    dt = TRANSPORT.cfl_time_step_faces(faces, k, dz_m=1, dy_m=1, dx_m=1, courant=1)
    b = c.copy()
    la, lb = {}, {}
    for _ in range(30):
        c = TRANSPORT.transport_step_faces(c, faces, source, k, dt, dz_m=1, dy_m=1, dx_m=1, solid=solid, ledger=la)
        b = sparse.step(b, dt, lb)
    np.testing.assert_allclose(c, b, rtol=1e-12, atol=1e-24)
    assert c.min() >= 0
    assert abs(initial_mass + la["emitted_kg"] - c.sum() - la["escaped_kg"]) < initial_mass * 1e-12
    assert lb["escaped_kg"] == pytest.approx(la["escaped_kg"], rel=1e-12)


@pytest.mark.parametrize("bad", [-1, np.nan, np.zeros((3, 3))])
def test_invalid_variable_diffusivity_cannot_reach_flux_assembly(bad):
    shape = (2, 2, 2)
    faces = np.zeros((2, 2, 3)), np.zeros((2, 3, 2)), np.zeros((3, 2, 2))
    with pytest.raises(ValueError, match="diffusivity"):
        TRANSPORT.cfl_time_step_faces(faces, (bad, 1, 1), dz_m=1, dy_m=1, dx_m=1)


def make_cli_config(tmp_path, implementation):
    run_id = str(uuid.uuid4())
    out = tmp_path / run_id
    out.mkdir()
    scene = tmp_path / "scene"
    scene.mkdir(exist_ok=True)
    grid = dict(origin_x_m=0., origin_y_m=0., dx_m=1., dy_m=1., dz_m=1., nx=40, ny=16, nz=12)
    rows = [dict(i=i, j=j, solid_from_k=0 if 12 <= i < 16 and 6 <= j < 10 else None,
                 solid_to_k=3 if 12 <= i < 16 and 6 <= j < 10 else None, wkt="POLYGON EMPTY")
            for j in range(16) for i in range(40)]
    cells = scene / "grid_cells.csv"
    pd.DataFrame(rows).to_csv(cells, index=False)
    (scene / "scene_manifest.json").write_text(json.dumps(dict(schema_version="1.0",
        study_area=dict(name="wake-smoke", srid=32648), grid=grid,
        files={"grid_cells.csv": hashlib.sha256(cells.read_bytes()).hexdigest()})))
    source = np.zeros((12, 16, 40))
    source[0, 7, 5] = 1e-12
    source_path = tmp_path / "source.nc"
    xr.Dataset({"S": (("z", "y", "x"), source, {"units": "kg m-3 s-1"})}).to_netcdf(source_path)
    config = yaml.safe_load((ROOT / "config/project.yaml").read_text(encoding="utf-8"))
    config["paths"].update(scene_package_dir=str(scene), emission_source_transport_netcdf=str(source_path))
    config["wind"].update(poisson_method="cg", sor_tolerance=1e-8)
    config["meteorology"]["scenarios"]["dry_nov_apr"].update(direction_from_deg=270, speed_m_s=2.)
    config["transport"].update(stopping_criterion="fixed_time",
                               max_simulated_s=5., implementation=implementation)
    config["run"] = dict(run_id=run_id, scenario_id="dry_nov_apr", model="fv")
    path = out / "config.yaml"
    path.write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8")
    return config, path, out, run_id


def cli(path, out, run_id):
    return subprocess.run([sys.executable, "-m", "src.solver", "run", "--run-id", run_id,
        "--config", str(path), "--out", str(out)], cwd=ROOT, capture_output=True, text=True, timeout=120)


@pytest.mark.parametrize("implementation", ["faces", "sparse"])
def test_real_cli_exports_new_model_provenance_and_validates_gates(tmp_path, implementation):
    config, path, out, run_id = make_cli_config(tmp_path, implementation)
    result = cli(path, out, run_id)
    assert result.returncode == 0, result.stderr
    manifest = json.loads((out / "manifest.json").read_text())
    validate_manifest(manifest)
    assert manifest["verification"]["status"] == "pass"
    assert any("Parameterized mean building wake" in text for text in manifest["warnings"])
    metrics = json.loads((out / "metrics.json").read_text())
    assert metrics["building_effects"]["model"] == MODEL
    assert metrics["building_effects"]["reversed_air_cells_after_projection"] > 0
    assert metrics["mixing"]["actual_max_addition_m2_s"] > 0
    with xr.open_dataset(out / "wind.nc") as wind:
        assert json.loads(wind.attrs["building_effects"])["model"] == MODEL
    with xr.open_dataset(out / "concentration.nc") as concentration:
        assert np.nanmin(concentration["C"].values) >= 0
    # Scientific coefficient changes remain bound to the snapshot input hash.
    old_hash = manifest["input_hash"]
    config["wind"]["wake"]["cavity_strength"] = .5
    other = tmp_path / "changed-coefficient"
    other.mkdir()
    new_path = other / "config.yaml"
    new_path.write_text(yaml.safe_dump(config), encoding="utf-8")
    assert cli(new_path, other, run_id).returncode == 0
    assert json.loads((other / "manifest.json").read_text())["input_hash"] != old_hash


@pytest.mark.parametrize("failure,expected", [("invalid", 2), ("nonconvergence", 3)])
def test_cli_rejects_bad_settings_and_failed_projection(tmp_path, failure, expected):
    config, path, out, run_id = make_cli_config(tmp_path, "sparse")
    if failure == "invalid":
        config["wind"]["wake"]["cavity_strength"] = -1
    else:
        config["wind"].update(max_iter=1, sor_tolerance=1e-20)
    path.write_text(yaml.safe_dump(config), encoding="utf-8")
    result = cli(path, out, run_id)
    assert result.returncode == expected, result.stderr
    if expected == 3:
        assert json.loads((out / "manifest.json").read_text())["verification"]["status"] == "fail"
    else:
        assert not (out / "manifest.json").exists()


@pytest.mark.parametrize("settings", [WakeSettings, MixingSettings])
def test_removed_toggle_cannot_silently_disable_production_model(settings):
    with pytest.raises(ValueError):
        settings.parse({"mode": "off"})


def test_exported_vectors_retain_solved_reverse_flow(projected, tmp_path):
    from src.wind.web_vectors import export_vectors
    wind, solid, _ = projected
    nz, ny, nx = solid.shape
    grid = dict(nx=nx, ny=ny, nz=nz, dx_m=1., dy_m=1., dz_m=1., origin_x_m=680000., origin_y_m=1190000.)
    path = tmp_path / "vectors.json"
    export_vectors(path, wind, solid, grid, "EPSG:32648", "checked-run", stride=2)
    artifact = json.loads(path.read_text())
    assert artifact["run_id"] == "checked-run"
    rows = artifact["layers"][0]["vectors"]
    assert any(row[4] < -.01 for row in rows)
    for i, j, _, _, u, v, w in rows:
        assert not solid[0, j, i]
        assert u == pytest.approx(.5 * (wind.uf[0, j, i] + wind.uf[0, j, i+1]))
        assert v == pytest.approx(.5 * (wind.vf[0, j, i] + wind.vf[0, j+1, i]))
        assert w == pytest.approx(.5 * (wind.wf[0, j, i] + wind.wf[1, j, i]))
