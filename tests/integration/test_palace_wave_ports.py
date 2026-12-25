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
- Higher modes at 15 and 16 GHz, where TE10, TE20 and TE01 propagate (TE_mn's beta with
  (m pi / a)^2 + (n pi / b)^2 in place of (pi / a)^2): Palace ranks a port's modes by
  their distance to its target index n_eff = beta / k0, by default just above the
  air's, so mode 2 is TE20; a target of 0.5 makes TE20 mode 1, one of 0.2 TE01.
  S21 = exp(-j beta_mn L).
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
0.2022 and 0.1642). TE20 by mode 2 or a target of 0.5 (the same answers): |S11| at
most 2.6e-4, S21 within 1.8e-3; TE01 by a target of 0.2: |S11| 1.7e-3 and S21 within
7.9e-3 at 15 GHz (n_eff 0.18; 2.4e-3 and 9.0e-3 on GitHub's Linux, which meshes it
differently), 3.6e-4 and 4.5e-3 at 16 GHz; TE10's S21 would be 0.74 to
1.96 off. The adaptive sweep (tolerance 1e-6) over the slab at 41 frequencies, 8 to 12
GHz: 13 full solves for port 1's excitation and 6 for port 2's (82 without it), every
frequency as close to the ABCD solution as the full solve (S11 2.3e-4, S21 5.0e-4, S22
3.5e-4 at worst), within 7.0e-9 of full solves at 8.7, 9.6 and 11.1 GHz; 45 s against
143 s for the full sweep, container start included.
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


def _beta(f: float, eps_r: float, m: int = 1, n: int = 0) -> float:
    """TE_mn's propagation constant (TE10 by default)."""
    cut = (m * math.pi / A) ** 2 + (n * math.pi / B) ** 2
    return math.sqrt((2 * math.pi * f * math.sqrt(eps_r) / C0) ** 2 - cut)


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


def _guide(tmp_path, solver, *, slab=False, offset=0.0, path=True, both=False, size=2.5,
           seen=None, order=None, freqs=FREQUENCIES, mode=1, target=0.0,
           adaptive=None):  # fmt: skip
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
    mesh = p.add(MeshRecipe(name="Tets", global_size=Quantity(value=size, unit="mm")))

    def port(selection: str, excited: bool) -> Feature:
        values = {"excited": Quantity(value=float(excited)),
                  "offset": Quantity(value=offset * 1e3, unit="mm"),
                  "mode": Quantity(value=float(mode)),
                  "target_index": Quantity(value=target)}  # fmt: skip
        across = path if isinstance(path, str) else "y"  # the mode's E across the face
        values |= {axis: Quantity(value=1.0 if path and axis == across else 0.0)
                   for axis in "xyz"}  # fmt: skip
        return Feature(type="wave_port", selection=f"Guide/{selection}", values=values)

    features = [Feature(type="perfect_conductor", selection="Guide/Walls"),
                port("Near end", True), port("Far end", both)]  # fmt: skip
    comp = p.add(Component(
        name="Guide", parts=[PartInstance(name="Guide", geometry=geo.id)], mesh=mesh.id,
        materials=materials,
        physics=[Physics(type="electromagnetic_waves", features=features)],
    ))  # fmt: skip
    step = SolveStep(type="frequency_domain", settings={
        "frequencies": ", ".join(f"{f:g}" for f in freqs), "frames": 1})  # fmt: skip
    own = {} if order is None else {"order": order}
    if adaptive is not None:
        own["adaptive_tolerance"] = adaptive
    settings = {solver: own} if own else {}
    study = p.add(Study(name="Guide", component=comp.id, solver=solver, steps=[step],
                        solver_settings=settings))  # fmt: skip
    return run_study(p, study.id, tmp_path, tmp_path / "run", timeout_s=1800,
                     on_event=None if seen is None else seen.append)  # fmt: skip


def _warned(seen) -> list[str]:
    return [getattr(e, "text", "") for e in seen if getattr(e, "code", None) == "wavelength"]


def _s(fields, pair: str) -> complex:
    k = fields["s_parameters"].components.index(pair)
    return cmath.rect(fields["s_parameters"].values[0, k],
                      math.radians(fields["s_phase"].values[0, k]))  # fmt: skip


@palace
def test_an_empty_guide_passes_its_mode_on(tmp_path, solver):
    seen = []
    run = _guide(tmp_path, solver, seen=seen)
    assert _warned(seen) == []  # 2.5 mm: 10 per wavelength at 12 GHz, 4 needed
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


HIGH = [15e9, 16e9]  # TE10, TE20 and TE01 all propagate (cut-offs 6.56, 13.1, 14.8 GHz)


def _n_eff(f: float, m: int, n: int) -> float:
    return _beta(f, AIR, m, n) / (2 * math.pi * f / C0)


@palace
@pytest.mark.parametrize(("mode", "target", "te", "path", "tol"), [
    (2, 0.0, (2, 0), False, (3e-4, 2e-3)),  # the second fastest, by default
    (1, 0.5, (2, 0), False, (3e-4, 2e-3)),  # the nearest to n_eff 0.5: TE20 (0.49, 0.57)
    # TE01 (n_eff 0.18, 0.39): E across the long side; just above its cut-off at 15 GHz,
    # where the mesh's error in beta is magnified by (k_c / beta)^2
    (1, 0.2, (0, 1), "x", (3e-3, 1.2e-2)),  # Linux's mesh: 2.4e-3 and 9.0e-3
], ids=["second-mode", "target-te20", "target-te01"])  # fmt: skip
def test_a_target_index_picks_the_port_mode(tmp_path, solver, mode, target, te, path, tol):
    """Palace ranks a wave port's modes by their distance to its target index (n_eff =
    k/k0), by default just above the air's: TE10, TE20, TE01 at 15 GHz. Whichever way
    the mode is picked, S21 is that mode's exp(-j beta L), not TE10's."""
    run = _guide(tmp_path, solver, freqs=HIGH, mode=mode, target=target, path=path)
    for step in run.results.steps:
        s11, s21 = _s(step.fields, "1-1"), _s(step.fields, "2-1")
        want = cmath.exp(-1j * _beta(step.value, AIR, *te) * L)
        ten = cmath.exp(-1j * _beta(step.value, AIR) * L)
        print(f"palace {step.value / 1e9:g} GHz, mode {mode}, target {target}: n_eff "
              f"{_n_eff(step.value, *te):.4f}, |S11| {abs(s11):.2e}, S21 off "
              f"{abs(s21 - want):.2e} (TE10's would be {abs(s21 - ten):.2f} off)")  # fmt: skip
        assert abs(s11) < tol[0]
        assert abs(s21 - want) < tol[1]
        assert abs(s21 - ten) > 0.5  # not TE10


@palace
def test_a_mesh_too_coarse_for_the_wavelength_is_warned(tmp_path, solver):
    """Palace's order 1 needs 40 elements per wavelength (`puzzle.waves`); this thin guide
    meshes a 10 mm recipe at a 5.1 mm median edge, about 5 per wavelength at 12 GHz.
    Warned at the solve's start, and S21 really is off (order 2 on the same mesh would
    pass: it needs 4). Measured 2026-12-06: 4.87 per wavelength, S21 off by 0.184."""
    seen = []
    run = _guide(tmp_path, solver, size=10.0, seen=seen, order=1)
    (text,) = _warned(seen)
    assert text.startswith("Guide/Air: elements of") and "under the 40 needed" in text
    top = run.results.steps[-1]
    s21 = _s(top.fields, "2-1")
    off = abs(s21 - cmath.exp(-1j * _beta(top.value, AIR) * L))
    print(f"palace 12 GHz on 10 mm: S21 off {off:.2e}; {text}")
    assert off > 3e-3  # ten times the fine mesh's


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


DENSE = [8e9 + k * 0.1e9 for k in range(41)]  # 8 to 12 GHz every 100 MHz
BETWEEN = [8.7e9, 9.6e9, 11.1e9]  # in the sweep, away from where it sampled


@palace
def test_an_adaptive_sweep_gives_a_dense_band_from_a_few_solves(tmp_path, solver):
    """Palace's adaptive fast sweep: full solves where its greedy sampling puts them, a
    reduced model good to the tolerance, then S at all 41 frequencies. The slab's S11
    passes through a dip and S21 turns through its phase across the band, so a reduced
    model too small would show."""
    import time

    start = time.perf_counter()
    run = _guide(tmp_path, solver, slab=True, both=True, freqs=DENSE, adaptive=1e-6)
    took = time.perf_counter() - start
    steps = run.results.steps
    assert [s.value for s in steps] == pytest.approx(DENSE)
    worst = {"1-1": 0.0, "2-1": 0.0, "2-2": 0.0}
    for step in steps:
        s11, s21 = _slab(step.value)
        for pair, want in (("1-1", s11), ("2-1", s21), ("2-2", s11)):
            worst[pair] = max(worst[pair], abs(_s(step.fields, pair) - want))
    samples = step.fields["adaptive_samples"].values[0]
    print(f"palace adaptive, {len(DENSE)} frequencies in {took:.0f} s: worst S11 off "
          f"{worst['1-1']:.2e}, S21 {worst['2-1']:.2e}, S22 {worst['2-2']:.2e}; "
          f"full solves per port {samples}")  # fmt: skip
    assert worst["1-1"] < 3e-4 and worst["2-1"] < 6e-4 and worst["2-2"] < 4e-4
    assert max(samples) < len(DENSE) / 2
    assert list(step.fields["adaptive_converged"].values[0]) == [1.0, 1.0]
    # the reduced model against full solves on the same mesh, between its samples
    (tmp_path / "full").mkdir()
    full = _guide(tmp_path / "full", solver, slab=True, both=True, freqs=BETWEEN)
    by_f = {round(s.value): s for s in steps}
    rom = max(abs(_s(by_f[round(s.value)].fields, pair) - _s(s.fields, pair))
              for s in full.results.steps for pair in ("1-1", "2-1", "1-2", "2-2"))  # fmt: skip
    print(f"palace adaptive against full solves at {[f / 1e9 for f in BETWEEN]} GHz: {rom:.2e}")
    assert rom < 3e-8  # 7.0e-9 measured, at a tolerance of 1e-6
