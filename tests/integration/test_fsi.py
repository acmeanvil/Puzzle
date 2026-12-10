"""Fluid–structure interaction and flow in time on MOOSE (ADR 0111: `adapters/moose/fsi.py`,
MOOSE's finite-element Navier–Stokes on a moving mesh), against closed forms.

The piston: an elastic bar (1 m along x, 0.1 x 0.1 m, E 1 MPa, nu 0, rho_s 1000 kg/m³)
held at x = -L and pushing at x = 0 on a column of liquid (1 m, rho_f 1000 kg/m³, mu
1 mPa s) whose far end (x = L) is an outlet at p0 = 1 kPa; rollers and symmetry planes on
the sides, so every section moves as one. Steady, the bar is shortened by p0 L / E. Put
on at once, the liquid moves as a slug: an end mass M = rho_f L A on the bar, the
added mass of fluid–structure interaction. With beta_n L tan(beta_n L) = rho_s A L / M,
omega_n = beta_n c (c² = E / rho_s), the modes sin(beta_n s) from the held end and their
masses m_n = rho_s A (L/2 - sin(2 beta_n L) / (4 beta_n)) + M sin²(beta_n L), the
interface moves by

    u(t) = -p0 A sum sin²(beta_n L) / (m_n omega_n²) (1 - cos omega_n t),

the first period 0.231 s (0.199 s without the liquid).

The start-up of plane Poiseuille flow (flow in time alone): a liquid (rho 1000, mu 1 Pa s)
between walls h = 0.1 m apart, at rest, driven from t = 0 by a pressure drop G = 100 Pa/m
(pressure outlets at both ends, symmetry planes across), against the series

    u(y, t) = G y (h - y) / (2 mu) - sum_(n odd) 4 G h² / (mu pi³ n³) sin(n pi y / h)
              exp(-n² pi² nu t / h²).

Measured 2026-12-10 (MOOSE's image of 2026-08-15): the steady piston exact to 1e-6, the
piston in time within 0.60 % of the static shortening, the start-up within 0.27 % of the
steady peak (each test says more).
"""

import gmsh
import numpy as np
import pytest
from fsi_piston import P0, E, L, piston, piston_series, q
from solvers import over

from puzzle.geometry import gmsh_session, import_step
from puzzle.model import (
    Component,
    Feature,
    Geometry,
    MaterialAssignment,
    MeshRecipe,
    NamedSelection,
    PartInstance,
    Physics,
    Project,
    SolveStep,
    Study,
)
from puzzle.model.schema import Material
from puzzle.solve import run_study


def _interface(run):
    """Each step's time and the bar's mean displacement along x at the interface."""
    out = []
    for s in run.results.steps:
        d = s.fields["displacement"]
        at = np.abs(run.mesh.node_coords(d.ids)[:, 0]) < 1e-9
        out.append((s.value, float(d.values[at, 0].mean())))
    return np.array(out)


def test_the_series_is_the_static_shortening_at_rest():
    """The series' mean is the static answer: its terms' weights sum to L / (E A)."""
    t = np.linspace(0, 50, 200001)
    assert piston_series(t).mean() == pytest.approx(-P0 * L / E, rel=2e-3)


@over("moose")
def test_a_steady_liquid_presses_the_bar_by_its_outlet_pressure(solver, tmp_path):
    """Steady: the outlet's pressure fills the liquid and shortens the bar by p0 L / E."""
    p, study = piston(tmp_path, SolveStep(type="stationary"))
    run = run_study(p, study.id, tmp_path, tmp_path / "run", timeout_s=3600)
    u = _interface(run)[-1, 1]
    assert u == pytest.approx(-P0 * L / E, rel=1e-6)
    pressure = run.results.steps[-1].fields["pressure"].values[:, 0]
    assert np.allclose(pressure, P0, rtol=1e-6)


@over("moose")
def test_the_liquid_column_is_an_added_mass_on_the_bar(solver, tmp_path):
    """In time: the bar vibrates with the liquid's mass at its end, as the series.

    Measured: the interface off the series by at most 0.0060 of the static shortening
    over 0.3 s (1.3 periods), deepest -1.973 mm against -2 mm; 461 s here."""
    step = SolveStep(type="transient", settings={
        "time_step": q(1, "ms"), "end_time": q(0.3, "s"), "time_scheme": "bdf2"})  # fmt: skip
    p, study = piston(tmp_path, step)
    run = run_study(p, study.id, tmp_path, tmp_path / "run", timeout_s=3600)
    history = _interface(run)
    error = np.abs(history[:, 1] - piston_series(history[:, 0])) / (P0 * L / E)
    print("max error / static", error.max(), "min u", history[:, 1].min())
    assert error.max() < 0.007


H, DEPTH, LENGTH = 0.1, 0.01, 0.1  # the gap, the slab across it, its length along the flow
RHO, VISCOSITY, G = 1000.0, 1.0, 100.0  # kg/m³, Pa s, the pressure drop per length (Pa/m)


def startup_series(y, t, terms=200):
    """Plane Poiseuille flow started from rest by a sudden pressure gradient G."""
    nu = VISCOSITY / RHO
    u = G * y * (H - y) / (2 * VISCOSITY)
    for n in range(1, 2 * terms, 2):
        u -= (4 * G * H**2 / (VISCOSITY * np.pi**3 * n**3) * np.sin(n * np.pi * y / H)
              * np.exp(-(n**2) * np.pi**2 * nu * t / H**2))  # fmt: skip
    return u


def _channel(tmp_path, step):
    tmp_path.mkdir(parents=True, exist_ok=True)
    path = tmp_path / "slab.step"
    with gmsh_session("slab"):
        gmsh.model.occ.addBox(0, 0, 0, LENGTH, H, DEPTH)
        gmsh.model.occ.synchronize()
        gmsh.write(str(path))
    m = import_step(path)
    p = Project(name="start-up")
    geo = p.add(Geometry(name="Slab", source=path.name, selections=[
        NamedSelection(name="Liquid", entity="body", members=["body-1"]),
        NamedSelection(name="Inlet", entity="face", members=m.faces_on_plane("x", 0.0)),
        NamedSelection(name="Outlet", entity="face", members=m.faces_on_plane("x", LENGTH)),
        NamedSelection(name="Walls", entity="face",
                       members=m.faces_on_plane("y", 0.0) + m.faces_on_plane("y", H)),
        NamedSelection(name="Sides", entity="face",
                       members=m.faces_on_plane("z", 0.0) + m.faces_on_plane("z", DEPTH)),
    ]))  # fmt: skip
    oil = p.add(Material(name="Oil", info={"type": "Fluid"}, properties={
        "density": q(RHO, "kg/m^3"), "dynamic_viscosity": q(VISCOSITY, "Pa*s")}))  # fmt: skip
    mesh = p.add(MeshRecipe(name="Hexahedra", global_size=q(5, "mm"), element_order=1,
                            element_shape="hexahedra"))  # fmt: skip
    flow = Physics(type="fluid_flow", features=[
        Feature(type="pressure_outlet", selection="Slab/Inlet",
                values={"p": q(G * LENGTH, "Pa")}),
        Feature(type="pressure_outlet", selection="Slab/Outlet", values={"p": q(0, "Pa")}),
        Feature(type="wall", selection="Slab/Walls"),
        Feature(type="symmetry", selection="Slab/Sides")])  # fmt: skip
    comp = p.add(Component(name="Slab", parts=[PartInstance(name="Slab", geometry=geo.id)],
                           mesh=mesh.id, physics=[flow],
                           materials=[MaterialAssignment(material=oil.id,
                                                         selection="Slab/Liquid")]))  # fmt: skip
    study = p.add(Study(name="Start-up", component=comp.id, solver="moose", steps=[step]))
    return p, study


@over("moose")
def test_plane_poiseuille_flow_starts_up_as_the_series(solver, tmp_path):
    """Flow in time alone: the velocity across the gap against the series as it grows.

    Measured: 0.00203, 0.00225 and 0.00266 of the steady peak at 0.1, 0.3 and 1 s,
    velocity across the flow about 0.001 of it; 207 s here."""
    step = SolveStep(type="transient", settings={
        "time_step": q(10, "ms"), "end_time": q(1, "s"), "time_scheme": "bdf2"})  # fmt: skip
    p, study = _channel(tmp_path, step)
    run = run_study(p, study.id, tmp_path, tmp_path / "run", timeout_s=3600)
    peak = G * H**2 / (8 * VISCOSITY)
    worst = {}
    for s in run.results.steps:
        t = round(s.value, 6)
        if t not in (0.1, 0.3, 1.0):
            continue
        u = s.fields["velocity"]
        y = run.mesh.node_coords(u.ids)[:, 1]
        worst[t] = np.abs(u.values[:, 0] - startup_series(y, t)).max() / peak
        across = np.abs(u.values[:, 1:]).max() / peak
        print(f"t {t}: u off the series by {worst[t]:.3g} of the steady peak; v, w "
              f"{across:.3g}")  # fmt: skip
    assert len(worst) == 3
    assert max(worst.values()) < 0.003
