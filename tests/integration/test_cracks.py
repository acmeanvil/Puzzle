"""Cracks' G and K along their fronts (ADR 0111) against closed forms, on Code_Aster:
quarter-point tet10 at the front, CALC_G's theta method on two rings."""

from __future__ import annotations

import math

import numpy as np
from crack_cases import SIGMA, edge_crack, half_penny, inclined_crack, tada
from solvers import over

from puzzle.model.schema import Material
from puzzle.solve import run_study


def _front(run):
    f = run.results.last("crack_front")
    return {c: f.values[:, i] for i, c in enumerate(f.components)}


def _elastic(project):
    steel = next(iter(project.of_type(Material)))
    return steel.properties["youngs_modulus"].to_si(), steel.properties["poissons_ratio"].to_si()


@over("code_aster")
def test_an_edge_crack_against_tada(tmp_path, solver):
    """A single-edge crack a = 0.3 W in a plate 6 W tall, plane strain, pulled at σ:
    K_I = σ √(πa) F(a/W), Tada's F within 0.5 %. Measured (front a/10): K_I +0.477 % mean
    [−0.238, +1.490] along the front, G +0.961 %, the outer ring's G +0.008 % of the
    inner's, K_II/K_I 8.2e-3."""
    a, W = 0.03, 0.1
    project, comp, study = edge_crack(tmp_path, solver, a=a, width=W)
    run = run_study(project, study.id, tmp_path, tmp_path / "w", timeout_s=900)
    E, nu = _elastic(project)
    exact = SIGMA * math.sqrt(math.pi * a) * tada(a, W)
    f = _front(run)
    k1 = f["K_I"] / exact - 1
    g = f["G"] / (exact**2 * (1 - nu**2) / E) - 1
    print(f"K_I {100 * k1.mean():+.3f} % [{100 * k1.min():+.3f}, {100 * k1.max():+.3f}], "
          f"G {100 * g.mean():+.3f} %, "
          f"outer ring G {100 * (f['G_outer'] / f['G'] - 1).mean():+.3f} %, "
          f"K_II/K_I {np.abs(f['K_II'] / f['K_I']).max():.2e}, points {len(k1)}")  # fmt: skip
    assert abs(k1.mean()) < 0.006 and abs(g.mean()) < 0.012
    assert abs((f["G_outer"] / f["G"] - 1).mean()) < 0.001
    assert np.abs(f["K_II"] / f["K_I"]).max() < 0.012


@over("code_aster")
def test_an_inclined_centre_crack_in_mixed_mode(tmp_path, solver):
    """A centre crack 2a long at β = 30° to x in a plate 20a wide, pulled along y:
    K_I = σ √(πa) cos²β and K_II = σ √(πa) sin β cos β at both ends (an infinite plate's;
    the width's sec^(1/2)(πa/2W) adds 0.62 %). Code_Aster's K_II takes the sign of each
    front's own frame (e1 ahead of it), so the two ends' are opposite. Measured: K_I +0.308 %
    and +0.391 %, |K_II| −0.279 % and −0.422 %, the two ends."""
    a, beta = 0.02, 30.0
    project, comp, study = inclined_crack(tmp_path, solver, a=a, beta=beta)
    run = run_study(project, study.id, tmp_path, tmp_path / "w", timeout_s=900)
    t = math.radians(beta)
    k0 = SIGMA * math.sqrt(math.pi * a) * math.sqrt(1 / math.cos(math.pi * a / (2 * 0.2)))
    f = _front(run)
    for k in (1, 2):
        mine = f["front"] == k
        k1 = f["K_I"][mine] / (k0 * math.cos(t) ** 2) - 1
        k2 = np.abs(f["K_II"][mine]) / (k0 * math.sin(t) * math.cos(t)) - 1
        print(f"front {k}: K_I {100 * k1.mean():+.3f} % [{100 * k1.min():+.3f}, "
              f"{100 * k1.max():+.3f}], |K_II| {100 * k2.mean():+.3f} % [{100 * k2.min():+.3f}, "
              f"{100 * k2.max():+.3f}], sign {np.sign(f['K_II'][mine]).mean():+.0f}")  # fmt: skip
        assert abs(k1.mean()) < 0.005 and abs(k2.mean()) < 0.006
    signs = [np.sign(f["K_II"][f["front"] == k]).mean() for k in (1, 2)]
    assert sorted(signs) == [-1, 1]


@over("code_aster")
def test_a_half_penny_crack_against_sneddon(tmp_path, solver):
    """Half a penny crack of radius a, cut by a symmetry plane, in a block 16a on a side
    pulled at σ: K_I = 2σ√(a/π) along the front (Sneddon), K_II and K_III nil. Measured
    (front a/10, 65 points): K_I −0.064 % mean [−0.585, +1.570], G −0.126 %, the outer
    ring's G +0.023 %, |K_II|/K_I 1.1e-2, |K_III|/K_I 6.5e-3."""
    a = 0.01
    project, comp, study = half_penny(tmp_path, solver, a=a, front=a / 10)
    run = run_study(project, study.id, tmp_path, tmp_path / "w", timeout_s=1800)
    E, nu = _elastic(project)
    exact = 2 * SIGMA * math.sqrt(a / math.pi)
    f = _front(run)
    k1 = f["K_I"] / exact - 1
    g = f["G"] / (exact**2 * (1 - nu**2) / E) - 1
    print(f"K_I {100 * k1.mean():+.3f} % [{100 * k1.min():+.3f}, {100 * k1.max():+.3f}], "
          f"G {100 * g.mean():+.3f} %, "
          f"outer ring G {100 * (f['G_outer'] / f['G'] - 1).mean():+.3f} %, "
          f"|K_II|, |K_III| / K_I {np.abs(f['K_II'] / f['K_I']).max():.2e}, "
          f"{np.abs(f['K_III'] / f['K_I']).max():.2e}, points {len(k1)}")  # fmt: skip
    assert abs(k1.mean()) < 0.002 and abs(g.mean()) < 0.002
    assert abs((f["G_outer"] / f["G"] - 1).mean()) < 0.001
    assert np.abs(f["K_II"] / f["K_I"]).max() < 0.015
    assert np.abs(f["K_III"] / f["K_I"]).max() < 0.01
