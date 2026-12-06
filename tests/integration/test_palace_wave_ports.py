"""Palace's wave ports (ADR 0111 step 5): a rectangular waveguide in its TE10 mode.

The guide is a wide and b high (WR-90's 22.86 x 10.16 mm), L long along z, with
perfectly conducting walls and a wave port on each end. In a material of eps_r the TE10
mode has

    beta = sqrt(k^2 - (pi / a)^2),  k = 2 pi f sqrt(eps_r) / c,   Z_TE = omega mu0 / beta,

and, along the voltage path across the middle (the way E points, y), the impedance
Palace calls Z_PV = V^2 / (2 P) = 2 b Z_TE / a. Air's eps_r is 1.0006 (the generic
library's), so the cut-off is 6.56 GHz; the sweep is 8, 10 and 12 GHz.

- An empty guide: S11 = 0, S21 = exp(-j beta L), the input impedance Z_PV.
- The reference planes moved in by an offset o at each end: S21 = exp(-j beta (L - 2 o)).
- A slab of eps_r 2.2 across the guide from z = D0 to D1: three sections of line whose
  impedances are their Z_TE, so with the slab's ABCD matrix [[cos t, j Z2 sin t],
  [j sin t / Z2, cos t]] (t = beta2 (D1 - D0)) and Z1 the air's,
  S11 = (A + B/Z1 - C Z1 - D) / Delta exp(-2j beta1 D0) and
  S21 = 2 / Delta exp(-j beta1 (D0 + L - D1)), Delta = A + B/Z1 + C Z1 + D.

Measured 2026-12-06 (Puzzle's image of Palace v0.20.0, Docker on Windows; 2.5 mm tets,
order 2, about 10 s a test): the empty guide's |S11| at most 2.7e-5 and S21 within
2.5e-4 of exp(-j beta L) (5.9e-5 at 8 GHz, growing with frequency as the mesh gets
coarser per wavelength), Z_PV within 6.4e-7 at both ports, the input impedance within
5.3e-5 of it; with 5 mm offsets S21 within 2.5e-4; the slab's S11 within 2.3e-4, S21
within 5.0e-4, S22 within 3.5e-4 (|S11| 0.5958, 0.2023 and 0.1644 against 0.5957,
0.2022 and 0.1642).
"""

import cmath
import math

import gmsh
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
from puzzle.post.em_results import touchstone
from puzzle.solve import run_study

MU0, C0 = 4e-7 * math.pi, 299792458.0
AIR, SLAB = 1.0006, 2.2
A, B, L = 0.02286, 0.01016, 0.04  # m: across (x), the E direction (y), along (z)
D0, D1 = 0.015, 0.025  # the slab, m
FREQUENCIES = [8e9, 10e9, 12e9]

palace = over("palace")


def _beta(f: float, eps_r: float) -> float:
    return math.sqrt((2 * math.pi * f * math.sqrt(eps_r) / C0) ** 2 - (math.pi / A) ** 2)


def _zte(f: float, eps_r: float) -> float:
    return 2 * math.pi * f * MU0 / _beta(f, eps_r)


def _slab(f: float) -> tuple[complex, complex]:
    """S11 and S21 of the guide with the slab, at the ports."""
    b1, z1, z2 = _beta(f, AIR), _zte(f, AIR), _zte(f, SLAB)
    t = _beta(f, SLAB) * (D1 - D0)
    a, b, c, d = math.cos(t), 1j * z2 * math.sin(t), 1j * math.sin(t) / z2, math.cos(t)
    delta = a + b / z1 + c * z1 + d
    return ((a + b / z1 - c * z1 - d) / delta * cmath.exp(-2j * b1 * D0),
            2 / delta * cmath.exp(-1j * b1 * (D0 + L - D1)))  # fmt: skip


def _guide(tmp_path, solver, *, slab=False, offset=0.0, path=True, both=False):
    step_file = tmp_path / "guide.step"
    with gmsh_session("guide"):
        occ = gmsh.model.occ
        if slab:
            boxes = [occ.addBox(0, 0, 0, A, B, D0), occ.addBox(0, 0, D0, A, B, D1 - D0),
                     occ.addBox(0, 0, D1, A, B, L - D1)]  # fmt: skip
            occ.fragment([(3, boxes[0])], [(3, boxes[1]), (3, boxes[2])])
        else:
            occ.addBox(0, 0, 0, A, B, L)
        occ.synchronize()
        gmsh.write(str(step_file))
    model = import_step(step_file)
    tol = 1e-6
    inside = [e.name for e in model.of_dim(3) if slab and D0 < e.center[2] < D1]
    walls = [e.name for e in model.of_dim(2) if e.bbox[5] - e.bbox[2] > tol]
    p = Project(name="guide")
    selections = [
        NamedSelection(name="Air", entity="body",
                       members=[e.name for e in model.of_dim(3) if e.name not in inside]),
        NamedSelection(name="Walls", entity="face", members=walls),
        NamedSelection(name="Near end", entity="face", members=model.faces_on_plane("z", 0.0)),
        NamedSelection(name="Far end", entity="face", members=model.faces_on_plane("z", L)),
    ]  # fmt: skip
    if slab:
        selections.append(NamedSelection(name="Slab", entity="body", members=inside))
    geo = p.add(Geometry(name="Guide", source="guide.step", selections=selections))
    air = add_library_material(p, "air")
    materials = [MaterialAssignment(material=air.id, selection="Guide/Air")]
    if slab:
        ptfe = p.add(Material(name="Slab", properties={
            "relative_permittivity": Quantity(value=SLAB)}))  # fmt: skip
        materials.append(MaterialAssignment(material=ptfe.id, selection="Guide/Slab"))
    mesh = p.add(MeshRecipe(name="Tets", global_size=Quantity(value=2.5, unit="mm")))

    def port(selection: str, excited: bool) -> Feature:
        values = {"excited": Quantity(value=float(excited)),
                  "offset": Quantity(value=offset * 1e3, unit="mm")}  # fmt: skip
        values |= {axis: Quantity(value=1.0 if path and axis == "y" else 0.0) for axis in "xyz"}
        return Feature(type="wave_port", selection=f"Guide/{selection}", values=values)

    features = [Feature(type="perfect_conductor", selection="Guide/Walls"),
                port("Near end", True), port("Far end", both)]  # fmt: skip
    comp = p.add(Component(
        name="Guide", parts=[PartInstance(name="Guide", geometry=geo.id)], mesh=mesh.id,
        materials=materials,
        physics=[Physics(type="electromagnetic_waves", features=features)],
    ))  # fmt: skip
    step = SolveStep(type="frequency_domain", settings={
        "frequencies": ", ".join(f"{f:g}" for f in FREQUENCIES), "frames": 1})  # fmt: skip
    study = p.add(Study(name="Guide", component=comp.id, solver=solver, steps=[step]))
    return run_study(p, study.id, tmp_path, tmp_path / "run", timeout_s=1800)


def _s(fields, pair: str) -> complex:
    k = fields["s_parameters"].components.index(pair)
    return cmath.rect(fields["s_parameters"].values[0, k],
                      math.radians(fields["s_phase"].values[0, k]))  # fmt: skip


@palace
def test_an_empty_guide_passes_its_mode_on(tmp_path, solver):
    run = _guide(tmp_path, solver)
    steps = run.results.steps
    assert [s.value for s in steps] == pytest.approx(FREQUENCIES)
    for step in steps:
        f = step.fields
        s11, s21 = _s(f, "1-1"), _s(f, "2-1")
        want = cmath.exp(-1j * _beta(step.value, AIR) * L)
        zpv = 2 * B / A * _zte(step.value, AIR)
        got = f["port_impedance"].values[0]
        z = complex(f["input_resistance"].values[0, 0], f["input_reactance"].values[0, 0])
        print(f"palace {step.value / 1e9:g} GHz: |S11| {abs(s11):.2e}, S21 off "
              f"{abs(s21 - want):.2e}, Z_PV {got[0] / zpv - 1:.2e} and {got[1] / zpv - 1:.2e}"
              f", Z_in {abs(z / zpv - 1):.2e}")  # fmt: skip
        assert f["port_impedance"].components == ["1", "2"]
        assert abs(s11) < 5e-5
        assert abs(s21 - want) < 3e-4  # the sign too: the voltage paths fix it
        assert got == pytest.approx([zpv, zpv], rel=1e-6)
        assert abs(z / zpv - 1) < 1e-4
        assert f["port_voltage"].components == ["1-1", "2-1"]
    assert "electric_field" in steps[0].fields


@palace
def test_an_offset_moves_the_reference_planes_in(tmp_path, solver):
    offset = 0.005
    run = _guide(tmp_path, solver, offset=offset, path=False)
    for step in run.results.steps:
        s21 = _s(step.fields, "2-1")
        want = cmath.exp(-1j * _beta(step.value, AIR) * (L - 2 * offset))
        print(f"palace {step.value / 1e9:g} GHz: S21 off {abs(s21 - want):.2e}")
        assert abs(s21 - want) < 3e-4
        # no direction, no voltage path: no impedance, no input impedance
        assert "port_impedance" not in step.fields and "input_resistance" not in step.fields


@palace
def test_a_dielectric_slab_reflects_as_a_line_section(tmp_path, solver):
    run = _guide(tmp_path, solver, slab=True, both=True)
    for step in run.results.steps:
        s11, s21 = _slab(step.value)
        got = {pair: _s(step.fields, pair) for pair in ("1-1", "2-1", "1-2", "2-2")}
        print(f"palace {step.value / 1e9:g} GHz: |S11| {abs(got['1-1']):.4f} (want "
              f"{abs(s11):.4f}), S11 off {abs(got['1-1'] - s11):.2e}, S21 off "
              f"{abs(got['2-1'] - s21):.2e}, S22 off {abs(got['2-2'] - s11):.2e}")  # fmt: skip
        assert abs(got["1-1"] - s11) < 3e-4
        assert abs(got["2-1"] - s21) < 6e-4
        assert abs(got["2-2"] - s11) < 4e-4  # the slab sits in the middle
        assert abs(got["1-2"] - got["2-1"]) < 1e-4  # reciprocal
    ports, text = touchstone(run.results)
    assert ports == 2 and "wave ports 1, 2" in text and "! Port impedance (ohm)" in text
    rows = [line.split() for line in text.splitlines() if line[:1].isdigit()]
    assert [float(r[0]) for r in rows] == pytest.approx(FREQUENCIES)
