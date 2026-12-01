"""Compare projection-only and production mean wake on AIJ Case B (CC BY 4.0).

Data: https://zenodo.org/records/15401456
Frame/sign convention: https://aij.eddy3d.com/cases/case-b/data/
No parameter fitting occurs in this benchmark.
"""
import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
from scipy.interpolate import RegularGridInterpolator

from src.wind import project_mass_consistent
from src.wind.wake import WakeSettings, initialize_wake

DIGESTS = {
    "AF_caseB.csv": "3e142dc63e25886c5a23ea1a61c19f48",
    "RS_caseB.csv": "b04a32ce517d01bbb936fe95f6e2893a",
}


def evaluate(data: Path, out: Path, strength: float, refine_depth: bool = False):
    settings = WakeSettings.parse({"cavity_strength": strength})
    for name, expected in DIGESTS.items():
        if hashlib.md5((data / name).read_bytes()).hexdigest() != expected:
            raise ValueError(f"Published checksum does not match {name}")
    approach = np.genfromtxt(data / "AF_caseB.csv", delimiter=",", skip_header=1)
    raw = np.genfromtxt(data / "RS_caseB.csv", delimiter=",", skip_header=1)
    points = raw[:, 1:4] / 1000
    truth = raw[:, 4:7].copy()
    # Raw V is positive toward -y. Preserve coordinates and normalize V only.
    truth[:, 1] *= -1
    if not np.isfinite(points).all() or not np.isfinite(truth).all():
        raise ValueError("Reference coordinates and velocities must be finite")
    dx, dy, dz = (.005 if refine_depth else .01), .01, .005
    nx = 240 if refine_depth else 120
    x = -.405 + (np.arange(nx) + .5) * dx
    y = -.5 + (np.arange(100) + .5) * dy
    z = (np.arange(100) + .5) * dz
    zz, yy, xx = np.ix_(z, y, x)
    solid = (abs(xx) < .025 - 1e-10) & (abs(yy) < .1 - 1e-10) & (zz < .2)
    u = np.broadcast_to(np.interp(z, approach[:, 0], approach[:, 1])[:, None, None], solid.shape).copy()
    zero = np.zeros_like(u)
    predictions, diagnostics = {}, {}
    for name in ("baseline", "candidate"):
        initial = (u, zero, zero, {"model": "projection-only"})
        if name == "candidate":
            initial = initialize_wake(u, zero, zero, solid, dx=dx, dy=dy, dz=dz, settings=settings)
        a, b, c, info = initial
        wind = project_mass_consistent(a, b, c, solid, dx=dx, dy=dy, dz=dz, method="cg", tolerance=1e-4)
        predictions[name] = np.column_stack([
            RegularGridInterpolator((z, y, x), np.where(solid, np.nan, field), bounds_error=False)(points[:, [2, 1, 0]])
            for field in (wind.u, wind.v, wind.w)
        ])
        diagnostics[name] = {**info, "face_divergence_max_s_1": float(np.max(abs(wind.divergence_after[~solid])))}
        print("completed", name, flush=True)
    valid = np.isfinite(predictions["baseline"]).all(axis=1)
    if not np.array_equal(valid, np.isfinite(predictions["candidate"]).all(axis=1)):
        raise ValueError("Variants must use identical observation support")
    wake = (points[:, 0] > .025) & (abs(points[:, 1]) < .1) & (points[:, 2] < .2)
    scores = {}
    for name, predicted in predictions.items():
        scores[name] = {}
        for region, mask in (("all", valid), ("wake", valid & wake), ("outside", valid & ~wake)):
            if not mask.any():
                raise ValueError(f"No comparable probes in {region}")
            delta = (predicted[mask] - truth[mask]) / 5.133
            scores[name][region] = {
                "n": int(mask.sum()),
                "vector_rmse": float(np.sqrt(np.mean(np.sum(delta ** 2, axis=1)))),
                "component_rmse": np.sqrt(np.mean(delta ** 2, axis=0)).tolist(),
            }
    passed = all(scores["candidate"][r]["vector_rmse"] <= scores["baseline"][r]["vector_rmse"]
                 for r in ("all", "wake", "outside"))
    result = dict(dataset="https://zenodo.org/records/15401456", license="CC BY 4.0",
                  strength=strength, coordinates="raw mm / 1000", lateral_sign=-1,
                  grid=[nx, 100, 100], spacing=[dx, dy, dz], scores=scores,
                  passed=passed, diagnostics=diagnostics,
                  input_md5=DIGESTS, excluded_points=int((~valid).sum()))
    out.mkdir(parents=True, exist_ok=False)
    (out / "comparison.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    for name, predicted in predictions.items():
        np.savetxt(out / (name + "-points.csv"), np.column_stack([points, truth, predicted, valid]),
                   delimiter=",", header="x_m,y_m,z_m,u_measured,v_measured,w_measured,u_predicted,v_predicted,w_predicted,comparable", comments="")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--strength", type=float, default=WakeSettings().cavity_strength)
    parser.add_argument("--refine-depth", action="store_true", help="Halve along-wind cell width with the same physical bounds")
    args = parser.parse_args()
    result = evaluate(args.data, args.out, args.strength, args.refine_depth)
    print(json.dumps(result, indent=2), flush=True)
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
