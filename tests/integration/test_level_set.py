"""A level set on MOOSE (ADR 0111: `adapters/moose/levelset.py`, MOOSE's level_set
module): Olsson and Kreiss's conservative level set carried by a typed velocity or a
flow study's, on `level_set_cases`: slabs one element thick standing for 2D models,
first-order tetrahedra, Crank–Nicolson, the interface thickness the mean edge length.

- A disc translated 1 mm at 1 mm/s: it arrives whole where the velocity puts it.
- Olsson's vortex (LeVeque's reversing swirl): a disc stretched into a filament and
  brought back at T, compared with where it started.
- Dye pushed down a channel by a steady flow study's velocity (MOOSE's finite-volume
  Navier–Stokes, transferred): it grows by what flows in, its front at Poiseuille's
  peak speed.

Measured 2026-12-11 (MOOSE's image of 2026-08-15): the disc's centroid within 0.17 um
of U t over 1 mm, its volume within 0.07 % of its start; the vortex's centroid back
within 5.8 um, its shape 7.2 um from the disc's (the mesh's own start 4.4 um), volume
-2.8 %; the dye's volume +0.68 % of V0 + Q t, its front -2.3 % of 1.5 U.
"""

import numpy as np
import pytest
from level_set_cases import channel, q, slab
from solvers import over

from puzzle.adapters.common import InputError
from puzzle.adapters.moose import levelset
from puzzle.model import SolveStep
from puzzle.solve import StudyError, run_study


def _globals(run):
    """(time, volume, centroid x, centroid y, content) per output time."""
    rows = []
    for s in run.results.steps:
        f = s.fields
        c = f["level_set_centroid"].values[0]
        rows.append((s.value, f["level_set_volume"].values[0, 0], c[0], c[1],
                     f["level_set_content"].values[0, 0]))  # fmt: skip
    return np.array(rows)


def _transient(dt, end):
    settings = {"time_step": q(dt, "s"), "end_time": q(end, "s")}
    return SolveStep(type="transient", settings={**settings, "time_scheme": "crank_nicolson"})


@over("moose")
def test_a_typed_velocity_carries_a_disc(solver, tmp_path):
    """A disc of R 0.4 mm at 1 mm/s for 1 s on tetrahedra of 50 um: its centroid at
    x0 + U t, its volume and content kept.

    Measured: the centroid within 0.166 um of U t (0.3 % of an element) and 0.081 um
    across; the volume within 0.07 % of the first step's (-0.38 % of pi R² t, the meshed
    disc's facets); the content to 4.4e-5. Two minutes."""
    R, C, size = 0.4e-3, (0.75e-3, 0.75e-3), 5e-5
    p, study = slab(tmp_path / "p", _transient(0.02, 1.0), 3e-3, 1.5e-3, C, R, size,
                    velocity=("1e-3", "0", "0"))  # fmt: skip
    run = run_study(p, study.id, tmp_path / "p", tmp_path / "run", timeout_s=3600)
    h = _globals(run)
    off_x = np.abs(h[:, 2] - (C[0] + 1e-3 * h[:, 0])).max()
    off_y = np.abs(h[:, 3] - C[1]).max()
    kept = np.abs(h[:, 1] / h[0, 1] - 1).max()
    first = h[0, 1] / (np.pi * R**2 * size) - 1
    content = np.abs(h[:, 4] / h[0, 4] - 1).max()
    print(f"disc: x {off_x:.3g} m, y {off_y:.3g} m, volume {kept:.3g}, first {first:+.3g}, "
          f"content {content:.3g}")  # fmt: skip
    assert h[-1, 0] == pytest.approx(1.0)
    # 0.166 um here, 0.295 um on GitHub's Linux mesh (2026-12-25)
    assert np.abs(h[:, 2] - (C[0] + 1e-3 * h[:, 0])).max() < 0.35e-6
    assert off_y < 0.13e-6  # 0.081 um here, 0.119 um on GitHub's Linux mesh (2026-12-26)
    assert np.abs(h[:, 1] / h[0, 1] - 1).max() < 0.0008
    assert h[0, 1] / (np.pi * R**2 * size) == pytest.approx(1, abs=0.005)
    assert content < 7.6e-5  # 4.4e-5 here, 7.22e-5 on GitHub's Linux mesh
    phi = run.results.last("level_set")
    assert phi.location == "node" and phi.values.min() > -0.01 and phi.values.max() < 1.01


@over("moose")
def test_olssons_vortex_brings_the_disc_back(solver, tmp_path):
    """LeVeque's swirl in a 1 mm square, u = -U sin²(pi x) sin(2 pi y) cos(pi t/T),
    v = U sin(2 pi x) sin²(pi y) cos(pi t/T), U 1 mm/s, T 2 s: a disc of R 0.15 mm at
    (0.5, 0.75) mm is drawn into a filament and comes back at T. Tetrahedra of 1/64 mm,
    dt 0.01 s (Courant number under 0.64).

    Measured: the centroid back at (-1.86, -5.46) um; the area between where phi > 1/2
    and the disc, per length of its perimeter, 7.18 um (4.38 um at the start, the
    meshed disc's facets); the volume -2.81 % of pi R² t, the content to 1.07e-4 at most
    during the swirl. Before the typed velocity was taken at each step's midpoint
    (`levelset._midpoint`) the disc came back 9.4 um short in x, dt v0. Eighteen
    minutes."""
    L, U, T, R, C, size = 1e-3, 1e-3, 2.0, 0.15e-3, (0.5e-3, 0.75e-3), 1.5625e-5
    pi, k = "3.141592653589793", f"3.141592653589793/{L}"
    swing = f"cos({pi}*t/{T})"
    velocity = (f"-{U}*sin({k}*x)^2*sin(2*{k}*y)*{swing}",
                f"{U}*sin(2*{k}*x)*sin({k}*y)^2*{swing}", "0")  # fmt: skip
    p, study = slab(tmp_path / "p", _transient(0.01, T), L, L, C, R, size, velocity=velocity)
    run = run_study(p, study.id, tmp_path / "p", tmp_path / "run", timeout_s=7200)
    h = _globals(run)
    back = np.hypot(h[-1, 2] - C[0], h[-1, 3] - C[1])
    volume = h[-1, 1] / (np.pi * R**2 * size) - 1
    content = np.abs(h[:, 4] / h[0, 4] - 1).max()
    print(f"vortex: back {back:.3g} m, volume {volume:+.4f}, content {content:.3g}")
    assert h[-1, 0] == pytest.approx(T)
    assert np.hypot(h[-1, 2] - C[0], h[-1, 3] - C[1]) < 7.5e-6  # GitHub's Linux 6.68 um
    assert volume == pytest.approx(0, abs=0.031)  # -2.81 % here, -2.93 % on GitHub's Linux
    assert np.abs(h[:, 4] / h[0, 4] - 1).max() < 1.2e-4
    # the shape: where phi > 1/2 against the disc, per length of its perimeter
    mesh = run.mesh
    tets = levelset.tetrahedra(mesh)
    xyz = np.asarray(mesh.coords, float)
    vol = np.abs(np.linalg.det(xyz[tets][:, 1:] - xyz[tets][:, :1])) / 6
    phi = run.results.last("level_set").at(mesh.node_ids)[:, 0]
    disc = np.hypot(xyz[:, 0] - C[0], xyz[:, 1] - C[1]) < R
    error = (vol * np.abs((phi > 0.5) ^ disc)[tets].mean(axis=1)).sum() / (2 * np.pi * R * size)
    print(
        f"vortex: centroid ({(h[-1, 2] - C[0]) * 1e6:+.2f}, {(h[-1, 3] - C[1]) * 1e6:+.2f}) um,"
        f" shape {error * 1e6:.2f} um, volume {h[-1, 1] / (np.pi * R**2 * size) - 1:+.3%}"
    )
    assert error < 8.5e-6  # 7.18 um here, 8.08 um on GitHub's Linux mesh


@over("moose")
def test_a_flow_studys_velocity_pushes_dye_down_a_channel(solver, tmp_path):
    """A channel 10 by 2 mm, water in at 1 mm/s (Re 2), solved steady on MOOSE; its
    velocity transferred to a level set that starts in the first millimetre and is held
    at 1 on the inlet. The dye grows by what flows in, V0 + U H w t, and its front on
    the centreline runs at Poiseuille's peak, 1.5 U. Tetrahedra of 0.1 mm, dt 0.025 s
    to 4 s.

    Measured: the volume +0.68 % of V0 + U H w t at most, the content -0.17 %; the front
    from 1 to 4 s at 1.4658 mm/s, -2.3 % of 1.5 U (the transferred velocity there is
    +0.29 %: the tip rounds as it stretches). Ten minutes."""
    L, H, DYE, U, size = 10e-3, 2e-3, 1e-3, 1e-3, 1e-4
    p, study = channel(tmp_path / "p", _transient(0.025, 4.0), L, H, DYE, size, U)
    run = run_study(p, study.id, tmp_path / "p", tmp_path / "run", timeout_s=7200)
    h = _globals(run)
    exact = (DYE + U * h[:, 0]) * H * size
    assert np.abs(h[:, 1] / exact - 1).max() < 0.0075
    assert np.abs(h[:, 4] / exact - 1).max() < 0.0018
    xyz = np.asarray(run.mesh.coords, float)
    on = np.abs(xyz[:, 1] - H / 2) < 0.02 * H
    order = np.argsort(xyz[on, 0])
    xs = xyz[on, 0][order]

    def front(t):
        step = min(run.results.steps, key=lambda s: abs(s.value - t))
        phi = step.fields["level_set"].at(run.mesh.node_ids)[on, 0][order]
        j = np.flatnonzero((phi[:-1] >= 0.5) & (phi[1:] < 0.5))[-1]
        return xs[j] + (0.5 - phi[j]) / (phi[j + 1] - phi[j]) * (xs[j + 1] - xs[j])

    speed = (front(4.0) - front(1.0)) / 3.0
    worst = np.abs(h[:, 1] / exact - 1).max()
    print(f"dye: volume {worst:.3%}, front {speed / (1.5 * U) - 1:+.3%}")
    assert speed == pytest.approx(1.5 * U, rel=0.025)


@over("moose")
def test_what_a_level_set_refuses(solver, tmp_path):
    """A steady step, a typed velocity beside a transferred one, no starting body."""
    size = 1e-4
    steady = SolveStep(type="stationary")
    p, study = slab(tmp_path / "a", steady, 2e-3, 1e-3, (1e-3, 0.5e-3), 0.3e-3, size,
                    velocity=("1e-3", "0", "0"))  # fmt: skip
    with pytest.raises((InputError, StudyError), match="stationary level_set"):
        run_study(p, study.id, tmp_path / "a", tmp_path / "ra")
    p, study = channel(tmp_path / "b", _transient(0.05, 0.1), 4e-3, 1e-3, 1e-3, size, 1e-3)
    tracked = next(ph for ph in p.objects[study.component].physics if ph.type == "level_set")
    tracked.settings["velocity_x"] = "1e-3"
    with pytest.raises((InputError, StudyError), match="not both"):
        run_study(p, study.id, tmp_path / "b", tmp_path / "rb")
    p, study = slab(tmp_path / "c", _transient(0.05, 0.1), 2e-3, 1e-3, (1e-3, 0.5e-3),
                    0.3e-3, size, velocity=("1e-3", "0", "0"))  # fmt: skip
    p.objects[study.component].physics[0].features.clear()
    with pytest.raises((InputError, StudyError), match="initially inside"):
        run_study(p, study.id, tmp_path / "c", tmp_path / "rc")
