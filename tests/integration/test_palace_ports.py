"""Palace's driven and transient solves through lumped ports (ADR 0111 step 5).

A parallel-plate line: plates h apart and w wide, length l along x, filled with air
(eps_r 1.0006). The plates are perfect conductors and the two open sides are left to
Palace's natural boundary, a perfect magnetic wall, so the line carries an exact TEM wave
with no fringing:

    Z0 = eta h / w,   eta = sqrt(mu0 / (eps0 eps_r)),   beta = 2 pi f sqrt(eps_r) / c.

A lumped port across each open end, from plate to plate (along z), closed by R:

- matched (R = Z0 at both ends): S11 = 0 and S21 = exp(-j beta l), the input impedance Z0;
- shorted (a perfect conductor at the far end): S11 = -exp(-2j beta l), |S11| = 1;
- a pulse in time on the matched line: the far port's voltage is the near one's l/v
  later, v = c / sqrt(eps_r);
- eigenmodes of the line shorted at the far end, the near port a resistor R: the round
  trip Gamma (-1) exp(-2j k l) = 1, Gamma = (R - Z0)/(R + Z0), has exact roots, quarter
  waves f_n = (2n - 1) v / 4l with Q = pi (n - 1/2) / ln(1/Gamma) when R > Z0, half waves
  f_n = n v / 2l with Q = pi n / ln(1/|Gamma|) when R < Z0.

Measured 2026-12-06 (Puzzle's image of Palace v0.20.0, Docker on Windows; 1 mm tets,
order 2, about 2 s a solve): matched |S11| -129 to -164 dB, |S21| 0 dB within 7e-8 dB,
its phase within 1.3e-6 degrees of -beta l at 2, 5 and 8 GHz, the input impedance within
7e-7 of Z0; shorted |S11| 0 dB within 4e-8 dB, its phase within 8.5e-6 degrees; the
pulse at the far port equal to the near one's delayed by l/v within 1.5e-3 of its peak
(2 ps steps); the loaded line's first three modes at R = 5000 and 1 ohm, f within 2.3e-7,
Q within 4.6e-5, the port's external Q within 2.8e-6 of the closed form (on GitHub's
Linux, whose Gmsh meshes the line differently, 2026-12-25: f within 7.6e-7, the shorted
circuit below within 1.85e-6). The equivalent circuit from an adaptive sweep (tolerance
1e-6, 1 to 8 GHz), reduced onto its ports: shorted, 15 nodes, within 3.9e-7 of
j Z0 tan(beta l); both ends to ports, 24 nodes, the Y matrix within 3.7e-7 (away from
the half and quarter waves, where Y or Z passes through zero); its SPICE netlist read
back within 1.5e-12. Run once in ngspice 41 (2026-12-06, an AC analysis driving port 1
with 1 A): Z11 and Z21 within 1e-9 to 6e-7 of the line's from 1.5 to 8.5 GHz.
"""

import cmath
import math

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

MU0, EPS0, C0 = 4e-7 * math.pi, 8.8541878128e-12, 299792458.0
EPS_R = 1.0006  # the generic library's air
LENGTH, WIDTH, GAP = 0.03, 0.005, 0.001  # m
ETA = math.sqrt(MU0 / (EPS0 * EPS_R))
Z0 = ETA * GAP / WIDTH
FREQUENCIES = [2e9, 5e9, 8e9]

palace = over("palace")


def _beta(f: float) -> float:
    return 2 * math.pi * f * math.sqrt(EPS_R) / C0


def _line(tmp_path, solver, end: str, step: SolveStep, r: float = Z0, settings=None):
    path = tmp_path / "line.step"
    with gmsh_session("line"):
        gmsh.model.occ.addBox(0, 0, 0, LENGTH, WIDTH, GAP)
        gmsh.model.occ.synchronize()
        gmsh.write(str(path))
    model = import_step(path)
    plates = model.faces_on_plane("z", 0.0) + model.faces_on_plane("z", GAP)
    p = Project(name="line")
    geo = p.add(Geometry(name="Line", source="line.step", selections=[
        NamedSelection(name="Air", entity="body", members=["body-1"]),
        NamedSelection(name="Plates", entity="face", members=plates),
        NamedSelection(name="Near end", entity="face", members=model.faces_on_plane("x", 0.0)),
        NamedSelection(name="Far end", entity="face",
                       members=model.faces_on_plane("x", LENGTH)),
    ]))  # fmt: skip
    air = add_library_material(p, "air")
    mesh = p.add(MeshRecipe(name="Tets", global_size=Quantity(value=1.0, unit="mm")))

    def port(selection: str, excited: bool) -> Feature:
        values = {"R": Quantity(value=r, unit="ohm"), "excited": Quantity(value=float(excited))}
        values |= {axis: Quantity(value=1.0 if axis == "z" else 0.0) for axis in "xyz"}
        return Feature(type="lumped_port", selection=f"Line/{selection}", values=values)

    features = [Feature(type="perfect_conductor", selection="Line/Plates"),
                port("Near end", True)]  # fmt: skip
    if end == "short":
        features.append(Feature(type="perfect_conductor", selection="Line/Far end"))
    else:
        features.append(port("Far end", end == "both"))
    comp = p.add(Component(
        name="Line", parts=[PartInstance(name="Line", geometry=geo.id)], mesh=mesh.id,
        materials=[MaterialAssignment(material=air.id, selection="Line/Air")],
        physics=[Physics(type="electromagnetic_waves", features=features)],
    ))  # fmt: skip
    study = p.add(Study(name="Ports", component=comp.id, solver=solver, steps=[step],
                        solver_settings={solver: settings} if settings else {}))  # fmt: skip
    return run_study(p, study.id, tmp_path, tmp_path / "run", timeout_s=1800)


def _driven() -> SolveStep:
    return SolveStep(type="frequency_domain", settings={
        "frequencies": ", ".join(f"{f:g}" for f in FREQUENCIES), "frames": 1})  # fmt: skip


def _s(fields, pair: str) -> complex:
    k = fields["s_parameters"].components.index(pair)
    return cmath.rect(fields["s_parameters"].values[0, k],
                      math.radians(fields["s_phase"].values[0, k]))  # fmt: skip


def _degrees(a: complex, b: complex) -> float:
    return abs(math.degrees(cmath.phase(a / b)))


@palace
def test_a_matched_line_passes_the_wave_on(tmp_path, solver):
    run = _line(tmp_path, solver, "matched", _driven())
    steps = run.results.steps
    assert [s.value for s in steps] == pytest.approx(FREQUENCIES)
    for step in steps:
        f = step.fields
        s11, s21 = _s(f, "1-1"), _s(f, "2-1")
        want = cmath.exp(-1j * _beta(step.value) * LENGTH)
        z = complex(f["input_resistance"].values[0, 0], f["input_reactance"].values[0, 0])
        print(f"palace {step.value / 1e9:g} GHz: |S11| {20 * math.log10(abs(s11)):.1f} dB, "
              f"|S21| {20 * math.log10(abs(s21)):.2e} dB, phase off {_degrees(s21, want):.2e} "
              f"deg, Z {z / Z0 - 1:.2e} from Z0")  # fmt: skip
        assert abs(s11) < 1e-6  # -120 dB
        assert abs(s21) == pytest.approx(1.0, abs=1e-7)
        assert _degrees(s21, want) < 1e-3
        assert z.real == pytest.approx(Z0, rel=1e-5) and abs(z.imag) < 1e-5 * Z0
    # the fields were kept at the first frequency: E across the plates, B across the line
    first = steps[0].fields
    assert "electric_field" in first and "magnetic_flux_density" in first
    e = first["electric_field"].values
    assert np.median(np.abs(e[:, 2])) > 100 * np.median(np.abs(e[:, :2]))


@palace
def test_a_shorted_line_sends_it_all_back(tmp_path, solver):
    run = _line(tmp_path, solver, "short", _driven())
    for step in run.results.steps:
        s11 = _s(step.fields, "1-1")
        want = -cmath.exp(-2j * _beta(step.value) * LENGTH)
        print(f"palace {step.value / 1e9:g} GHz: |S11| {20 * math.log10(abs(s11)):.2e} dB, "
              f"phase off {_degrees(s11, want):.2e} deg")  # fmt: skip
        assert abs(s11) == pytest.approx(1.0, abs=1e-7)
        assert _degrees(s11, want) < 1e-3


@palace
def test_both_ports_excited_give_the_whole_matrix(tmp_path, solver):
    run = _line(tmp_path, solver, "both", _driven())
    for step in run.results.steps:
        s = {pair: _s(step.fields, pair) for pair in ("1-1", "2-1", "1-2", "2-2")}
        assert abs(s["1-1"]) < 1e-4 and abs(s["2-2"]) < 1e-4
        assert abs(s["1-2"] - s["2-1"]) < 1e-5  # reciprocal
        assert step.fields["input_resistance"].components == ["1", "2"]
    ports, text = touchstone(run.results)  # the whole matrix: a Touchstone file
    rows = [line.split() for line in text.splitlines() if line[:1].isdigit()]
    assert ports == 2 and [float(r[0]) for r in rows] == pytest.approx(FREQUENCIES)
    assert float(rows[1][3]) == pytest.approx(1.0, abs=1e-7)  # |S21| at 5 GHz


@palace
def test_a_pulse_arrives_a_line_length_later(tmp_path, solver):
    step = SolveStep(type="transient", settings={
        "time_step": 2e-12, "end_time": 1e-9, "excitation": "modulated_gaussian",
        "excitation_frequency": 5e9, "excitation_width": 1e-10, "frames": 4})  # fmt: skip
    run = _line(tmp_path, solver, "matched", step)
    steps = run.results.steps
    t = np.array([s.value for s in steps])
    v = np.array([s.fields["port_voltage"].values[0] for s in steps])
    assert steps[0].fields["port_voltage"].components == ["1", "2"]
    delay = LENGTH * math.sqrt(EPS_R) / C0
    later = np.interp(t - delay, t, v[:, 0], left=0.0)
    peak = np.abs(v[:, 0]).max()
    off = np.abs(v[:, 1] - later).max() / peak
    print(f"palace: peak {peak:.4g} V at the near port, {np.abs(v[:, 1]).max():.4g} V at the "
          f"far one; arrival off by {off:.2e} of the peak")  # fmt: skip
    assert peak > 1.0  # the pulse was sent and passed within the end time
    assert np.abs(v[:, 1] - later).max() < 2e-3 * peak
    assert sum("electric_field" in s.fields for s in steps) >= 4


def _loaded(r: float, n: int) -> tuple[float, float]:
    """The exact n-th mode (Hz) and Q of the line shorted at x = l and closed by R at
    x = 0: the round trip Gamma (-1) exp(-2j k l) = 1, Gamma = (R - Z0) / (R + Z0)."""
    gamma = (r - Z0) / (r + Z0)
    v = C0 / math.sqrt(EPS_R)
    if gamma > 0:  # nearly open: quarter waves
        return (2 * n - 1) * v / (4 * LENGTH), math.pi * (n - 0.5) / math.log(1 / gamma)
    return n * v / (2 * LENGTH), math.pi * n / math.log(1 / abs(gamma))  # nearly shorted


@palace
@pytest.mark.parametrize("r", [5000.0, 1.0], ids=["nearly-open", "nearly-shorted"])
def test_a_port_loads_the_modes_of_a_resonant_line(tmp_path, solver, r):
    # the near port is a resistor in an eigenmode study (its excited flag is let be);
    # the walls are perfect, so the port's external Q is the whole Q
    step = SolveStep(type="modal", settings={"modes": 3, "lowest_frequency": 1e9})
    run = _line(tmp_path, solver, "short", step, r=r)
    steps = run.results.steps
    assert len(steps) == 3
    for n, s in enumerate(steps, start=1):
        f, q = _loaded(r, n)
        got_q = s.fields["quality_factor"].values[0, 0]
        port_q = s.fields["port_quality_factor"]
        print(f"palace R {r:g}, mode {n}: f {s.value / f - 1:.2e}, Q {got_q / q - 1:.2e}, "
              f"port Q {port_q.values[0, 0] / q - 1:.2e} from the closed form")  # fmt: skip
        assert s.value == pytest.approx(f, rel=1e-6)  # Linux's mesh: -7.6e-7 at mode 3
        assert got_q == pytest.approx(q, rel=1e-4)
        assert port_q.components == ["1"]
        assert port_q.values[0, 0] == pytest.approx(q, rel=5e-6)


BAND = [1e9 + k * 0.25e9 for k in range(29)]  # 1 to 8 GHz


def _from_netlist(text: str, nodes: list[str]) -> dict:
    """The nodal matrices a SPICE netlist's C, R and L branches make (a reader for the
    writer's own output: two nodes and a value per line)."""
    n = len(nodes)
    index = {v: k for k, v in enumerate(nodes)}
    mats = {"C": np.zeros((n, n)), "G": np.zeros((n, n)), "Linv": np.zeros((n, n))}
    for line in text.splitlines():
        if not line or line[0] not in "CRL":
            continue
        name, a, b, value = line.split()
        key, y = {"C": ("C", float(value)), "R": ("G", 1 / float(value)),
                  "L": ("Linv", 1 / float(value))}[name[0]]  # fmt: skip
        i, j = index[a], index.get(b)
        mats[key][i, i] += y
        if j is not None:
            mats[key][j, j] += y
            mats[key][i, j] -= y
            mats[key][j, i] -= y
    return mats | {"ports": [int(v[1:]) for v in nodes if v.startswith("p")]}


@palace
@pytest.mark.parametrize("end", ["short", "both"])
def test_an_equivalent_circuit_has_the_lines_admittance(tmp_path, solver, end):
    """Palace's circuit from the adaptive sweep's reduced model, its port loads taken
    out: eliminating the internal nodes gives the structure's admittance between its
    ports, which for the line is exact. Shorted at the far end, Z_in = j Z0 tan(beta l);
    open at both ends to their ports, Y11 = Y22 = -j cot(beta l) / Z0 and
    Y12 = Y21 = j csc(beta l) / Z0. The SPICE netlist read back gives the same."""
    from puzzle.post.em_results import circuit, circuit_admittance, spice

    step = SolveStep(type="frequency_domain", settings={
        "frequencies": ", ".join(f"{f:g}" for f in BAND), "frames": 0})  # fmt: skip
    run = _line(tmp_path, solver, end, step,
                settings={"adaptive_tolerance": 1e-6, "circuit_synthesis": True})  # fmt: skip
    circ = circuit(run.results)
    assert circ["ports"] == ([1] if end == "short" else [1, 2]) and circ["growing"] == 0
    count, text = spice(circ)
    back = _from_netlist(text, circ["nodes"])
    worst = worst_netlist = 0.0
    for f in BAND:
        t = _beta(f) * LENGTH
        if abs(math.sin(t)) < 0.05 or abs(math.cos(t)) < 0.05:
            continue  # by a half or quarter wave Y or Z passes through zero
        if end == "short":
            want = np.array([[1 / (1j * Z0 * math.tan(t))]])
        else:
            y11, y12 = -1j / (Z0 * math.tan(t)), 1j / (Z0 * math.sin(t))
            want = np.array([[y11, y12], [y12, y11]])
        got = circuit_admittance(circ, f)
        worst = max(worst, float(np.max(np.abs(got - want)) / np.max(np.abs(want))))
        netlist = circuit_admittance(back, f)
        worst_netlist = max(worst_netlist,
                            float(np.max(np.abs(netlist - got)) / np.max(np.abs(got))))  # fmt: skip
    print(
        f"palace circuit, {end}: {len(circ['nodes'])} nodes, {count} elements; admittance "
        f"within {worst:.2e} of the line's, the netlist within {worst_netlist:.2e}"
    )
    assert worst < 3e-6  # 3.9e-7 on Windows' mesh, 1.85e-6 on Linux's (shorted)
    assert worst_netlist < 5e-12
