"""Palace's Floquet ports (ADR 0111): a plane wave onto a periodic unit cell.

The cell is a x a (10 mm) across and L (40 mm) along z, periodic in x and y (the
component's two periodic pairs), with a Floquet port on each end and a slab of eps_r 4
from z = D0 to D1 filling the cell: an infinite dielectric sheet. A plane wave from
the near end at theta from the normal (phi = 0: in the xz plane, along the first pair's
direction) meets it as a line section: with k_t = k_air sin(theta) the same everywhere,
kz_i = sqrt(eps_i k0^2 - k_t^2), and the wave impedances' ratio Z_i ~ 1/kz_i (TE) or
kz_i / eps_i (TM),

    g = (Z_slab - Z_air) / (Z_slab + Z_air),  p = exp(-j kz_slab d),
    r = g (1 - p^2) / (1 - g^2 p^2),  t = (1 - g^2) p / (1 - g^2 p^2),

and at the ports S11 = r exp(-2j kz_air D0), S21 = t exp(-j kz_air (D0 + L - D1)).
Below c / a (30 GHz) only the specular order (0, 0) propagates. The air is the generic
library's (eps_r 1.0006), and the incidence is in it.

Palace's TE vector on a port is k_t x n (n that port's normal), so seen from the far
port, whose normal is the other way, a TE wave's S21 is -t; TM's is t. Normal incidence
is written a hair off the normal (`config.NORMAL_TILT`) so that this holds there too:
at k_t = 0 Palace takes TE from round-off in each port's normal, and the two ends came
out 90° apart (all of S21 in the far port's TM).

Measured 2026-12-06 (Puzzle's image of Palace v0.20.0, Docker on Windows; 2.5 mm tets,
order 2, about 10 s a run): normal incidence S11 within 4.8e-5 and 1.7e-4 at 5 and 8
GHz, S21 within 4.2e-5 and 3.2e-4, both 1.9e-3 at 12 GHz (five order-2 elements per
wavelength in the slab), S22 equal to S11 to 1.8e-3 and S12 to S21; at 30°, TE and TM
within 4e-5 at 5 GHz, 3e-4 at 8 GHz and 1.6e-3 at 12 GHz, the power in the specular
orders 1 to five digits, the cross-polarized order below 6e-5.

GitHub's Linux machines mesh the cell differently (1,507 tets against 1,571), and on
that mesh Palace loses the field lying along the first pair's faces: normal incidence
|S11| 0.14 against 0.54, TE at 30° as wrong, TM right (S11 2.04e-3 off at 12 GHz). It
follows the mesh, not the host (Windows' mesh read right in the same Linux run of
Palace), even in a cell of air alone: Palace's issue 1368, open, put down by its
maintainers to MFEM's periodic mesh identification (`waves.floquet_warnings` tells a
run so). Those cases are expected to fail off Windows until it is fixed.
"""

import cmath
import math
import sys

import gmsh
import numpy as np
import pytest
from solvers import over

from puzzle.geometry import gmsh_session, import_step
from puzzle.materials import add_library_material
from puzzle.model import (
    Component,
    Feature,
    Geometry,
    Material,
    MaterialAssignment,
    MeshRecipe,
    NamedSelection,
    PartInstance,
    Physics,
    Project,
    Quantity,
    SolveStep,
    Study,
)
from puzzle.model.schema import LinearPeriodicity
from puzzle.solve import run_study

C0 = 299792458.0
AIR, SLAB = 1.0006, 4.0
A, L = 0.01, 0.04  # m: the cell's side and length
D0, D1 = 0.015, 0.025  # the slab, m
FREQUENCIES = [5e9, 8e9, 12e9]
POLARIZATION = {"TE": 1.0, "TM": 2.0}

palace = over("palace")


# Palace's issue 1368: wrong on Linux's mesh of the cell (see the docstring)
MESH_FAULT = pytest.mark.xfail(
    sys.platform != "win32", reason="Palace issue 1368 on this platform's mesh", strict=False
)


def _slab(f: float, theta: float, pol: str) -> tuple[complex, complex]:
    """S11 and S21 of the sheet, at the ports."""
    k0 = 2 * math.pi * f / C0
    kt = k0 * math.sqrt(AIR) * math.sin(math.radians(theta))
    kz0 = cmath.sqrt(AIR * k0**2 - kt**2)
    kz1 = cmath.sqrt(SLAB * k0**2 - kt**2)
    z0, z1 = (1 / kz0, 1 / kz1) if pol == "TE" else (kz0 / AIR, kz1 / SLAB)
    g = (z1 - z0) / (z1 + z0)
    p = cmath.exp(-1j * kz1 * (D1 - D0))
    r = g * (1 - p**2) / (1 - g**2 * p**2)
    t = (1 - g**2) * p / (1 - g**2 * p**2)
    return r * cmath.exp(-2j * kz0 * D0), t * cmath.exp(-1j * kz0 * (D0 + L - D1))


def _cell(tmp_path, solver, *, theta=0.0, pol="TE", both=False):
    step_file = tmp_path / "cell.step"
    with gmsh_session("cell"):
        occ = gmsh.model.occ
        boxes = [occ.addBox(0, 0, 0, A, A, D0), occ.addBox(0, 0, D0, A, A, D1 - D0),
                 occ.addBox(0, 0, D1, A, A, L - D1)]  # fmt: skip
        occ.fragment([(3, boxes[0])], [(3, boxes[1]), (3, boxes[2])])
        occ.synchronize()
        gmsh.write(str(step_file))
    model = import_step(step_file)
    inside = [e.name for e in model.of_dim(3) if D0 < e.center[2] < D1]
    p = Project(name="cell")
    selections = [
        NamedSelection(name="Air", entity="body",
                       members=[e.name for e in model.of_dim(3) if e.name not in inside]),
        NamedSelection(name="Slab", entity="body", members=inside),
        NamedSelection(name="Near end", entity="face", members=model.faces_on_plane("z", 0.0)),
        NamedSelection(name="Far end", entity="face", members=model.faces_on_plane("z", L)),
    ]  # fmt: skip
    for axis in "xy":
        selections += [
            NamedSelection(name=f"{axis} = 0", entity="face",
                           members=model.faces_on_plane(axis, 0.0)),
            NamedSelection(name=f"{axis} = a", entity="face",
                           members=model.faces_on_plane(axis, A)),
        ]  # fmt: skip
    geo = p.add(Geometry(name="Cell", source="cell.step", selections=selections))
    air = add_library_material(p, "air")
    sheet = p.add(Material(name="Sheet", properties={
        "relative_permittivity": Quantity(value=SLAB)}))  # fmt: skip
    materials = [MaterialAssignment(material=air.id, selection="Cell/Air"),
                 MaterialAssignment(material=sheet.id, selection="Cell/Slab")]  # fmt: skip
    mesh = p.add(MeshRecipe(name="Tets", global_size=Quantity(value=2.5, unit="mm")))

    def port(selection: str, excited: bool, angle: float) -> Feature:
        values = {"excited": Quantity(value=float(excited)),
                  "polarization": Quantity(value=POLARIZATION[pol]),
                  "theta": Quantity(value=angle, unit="deg")}  # fmt: skip
        return Feature(type="floquet_port", selection=f"Cell/{selection}", values=values)

    features = [port("Near end", True, theta), port("Far end", both, 0.0)]
    pairs = [LinearPeriodicity(source=f"Cell/{axis} = 0", target=f"Cell/{axis} = a",
                               translation=(A, 0, 0) if axis == "x" else (0, A, 0))
             for axis in "xy"]  # fmt: skip
    comp = p.add(Component(
        name="Cell", parts=[PartInstance(name="Cell", geometry=geo.id)], mesh=mesh.id,
        materials=materials, periodic=pairs,
        physics=[Physics(type="electromagnetic_waves", features=features)],
    ))  # fmt: skip
    step = SolveStep(type="frequency_domain", settings={
        "frequencies": ", ".join(f"{f:g}" for f in FREQUENCIES), "frames": 1})  # fmt: skip
    study = p.add(Study(name="Cell", component=comp.id, solver=solver, steps=[step]))
    return run_study(p, study.id, tmp_path, tmp_path / "run", timeout_s=1800)


def _s(fields, pair: str, key: str = "s_parameters") -> complex:
    phase = "s_phase" if key == "s_parameters" else "floquet_s_phase"
    k = fields[key].components.index(pair)
    return cmath.rect(fields[key].values[0, k], math.radians(fields[phase].values[0, k]))


@palace
@MESH_FAULT
def test_a_plane_wave_meets_a_dielectric_sheet_at_normal_incidence(tmp_path, solver):
    run = _cell(tmp_path, solver, both=True)
    steps = run.results.steps
    assert [s.value for s in steps] == pytest.approx(FREQUENCIES)
    for step in steps:
        s11, s21 = _slab(step.value, 0.0, "TE")
        s21 = -s21  # TE: k_t x n, n the far port's own
        got = {pair: _s(step.fields, pair) for pair in ("1-1", "2-1", "1-2", "2-2")}
        print(f"palace {step.value / 1e9:g} GHz: |S11| {abs(got['1-1']):.4f} (want "
              f"{abs(s11):.4f}), S11 off {abs(got['1-1'] - s11):.2e}, S21 off "
              f"{abs(got['2-1'] - s21):.2e}, S22 off {abs(got['2-2'] - s11):.2e}")  # fmt: skip
        coarse = step.value > 10e9  # five order-2 elements per wavelength in the slab
        assert abs(got["1-1"] - s11) < (2e-3 if coarse else 3e-4)
        assert abs(got["2-1"] - s21) < (3e-3 if coarse else 5e-4)
        assert abs(got["2-2"] - s11) < (2e-3 if coarse else 3e-4)  # the sheet's in the middle
        assert abs(got["1-2"] - got["2-1"]) < 1e-4  # reciprocal
    # every order Palace kept that propagates: below 30 GHz the specular one alone
    comps = steps[0].fields["floquet_s_parameters"].components
    assert {c.split("(")[1].split(")")[0] for c in comps} == {"0,0"}
    assert "electric_field" in steps[0].fields


@palace
@pytest.mark.parametrize("pol", [pytest.param("TE", marks=MESH_FAULT), "TM"])
def test_an_oblique_plane_wave_keeps_its_angle_over_the_sweep(tmp_path, solver, pol):
    """At 30° the tangential wave vector grows with frequency (Palace's reference
    frequency), so the angle of incidence holds at every frequency: the closed form at
    30° all through the sweep."""
    run = _cell(tmp_path, solver, theta=30.0, pol=pol)
    sign = -1 if pol == "TE" else 1  # Palace's TE basis follows each port's normal
    for step in run.results.steps:
        s11, s21 = _slab(step.value, 30.0, pol)
        got11, got21 = _s(step.fields, "1-1"), _s(step.fields, "2-1")
        f = step.fields["floquet_s_parameters"]
        power = float(np.sum(f.values[0] ** 2))
        cross = "TM" if pol == "TE" else "TE"
        leak = max(f.values[0, f.components.index(f"{i}(0,0){cross}-1")] for i in (1, 2))
        print(f"palace {pol} at 30°, {step.value / 1e9:g} GHz: |S11| {abs(got11):.4f} (want "
              f"{abs(s11):.4f}), S11 off {abs(got11 - s11):.2e}, S21 off "
              f"{abs(got21 - sign * s21):.2e}, power {power:.5f}, cross {leak:.1e}")  # fmt: skip
        coarse = step.value > 10e9
        assert abs(got11 - s11) < (2.5e-3 if coarse else 4e-4)  # TM on Linux: 2.04e-3
        assert abs(got21 - sign * s21) < (2e-3 if coarse else 5e-4)
        assert power == pytest.approx(1.0, abs=1e-4)  # lossless: all of it out again
        assert leak < 1e-3
