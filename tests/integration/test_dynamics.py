"""Structural dynamics (ADR 0041): a cantilever's tip in time, against its modes.

The 200 x 10 x 10 mm steel bar, clamped at one end, gets a 100 N tip load. Its tip moves
as the sum of its Euler-Bernoulli modes (β L = 1.875, 4.694, 7.855, ...; the first at
209 Hz), each a single-degree-of-freedom oscillator loaded by P φ(L) = 2P:

- **suddenly applied, undamped:** u = Σ s_n (1 - cos ω_n t), s_n = 4 P / (ρ A L ω_n²);
- **with Rayleigh mass damping** a = 2 ζ ω_1 (ζ = 5 % in the first mode, ζ_n = a / 2 ω_n):
  u = Σ s_n (1 - e^(-ζ_n ω_n t) (cos ω_dn t + ζ_n / √(1 - ζ_n²) sin ω_dn t));
- **ramped up over one period** by an amplitude (a load that follows a curve in time):
  u = Σ s_n (t/T_r - sin(ω_n t)/(ω_n T_r)), then the same less its value at t - T_r.

Newmark's average acceleration (no numerical damping), 60 steps a period (200 undamped,
so the second mode is followed). The history is checked to 4 % of the largest
deflection and the peak to 2 %; CalculiX, Code_Aster and FEniCSx give the same history.
Elmer starts from zero acceleration (its Bossak scheme takes no initial one), so after a
sudden load its first step moves half as far and its history lags early: 3.5 % at
t = 0.22 T1 with 5 % damping, 1.3 % on average. MOOSE (ADR 0111) is given M a = F(0)
by a first step of 1e-6 dt and reads as CalculiX; HHT and stiffness damping, which no
closed form here covers, are checked against CalculiX on the same mesh.
"""

import numpy as np
import pytest
from conftest_geometry import BAR, bar_project, write_bar_step
from solvers import over

from puzzle.jobs import runtime_for
from puzzle.model.schema import Amplitude, Feature, Physics, Quantity, SolveStep, Study
from puzzle.solve import run_study

P, E, RHO = 100.0, 210e9, 7850.0
L, B = BAR[0], BAR[1]
I, A = B**4 / 12, B * B  # noqa: E741
BETAS = [1.875104069, 4.694091133, 7.854757438, 10.99554073, 14.13716839]
W = np.array([b**2 * np.sqrt(E * I / (RHO * A * L**4)) for b in BETAS])
S = 4 * P / (RHO * A * L * W**2)  # each mode's static share of the tip deflection
T1 = 2 * np.pi / W[0]
ZETA = 0.05


def sudden(t, zeta=None):
    t = np.asarray(t)[:, None]
    if zeta is None:
        return -(S * (1 - np.cos(W * t))).sum(axis=1)
    z = zeta  # per mode
    wd = W * np.sqrt(1 - z**2)
    decay = np.exp(-z * W * t) * (np.cos(wd * t) + z / np.sqrt(1 - z**2) * np.sin(wd * t))
    return -(S * (1 - decay)).sum(axis=1)


def ramped(t, tr):
    def up(t):
        t = np.clip(t, 0, None)[:, None]
        return (S * (t / tr - np.sin(W * t) / (W * tr))).sum(axis=1)

    t = np.asarray(t)
    return -(up(t) - up(t - tr))


def _run(tmp_path, solver, end, settings=None, amplitude=None, per_period=60):
    force = Feature(type="force", selection="Bar/Tip", values={"y": Quantity(value=-P, unit="N")})
    physics = Physics(
        type="solid_mechanics",
        features=[Feature(type="fixed", selection="Bar/Root"), force],
        settings={"temperature_dependent_materials": False},
    )
    project, comp = bar_project(write_bar_step(tmp_path / "bar.step"), [physics], mesh_size_mm=5.0)
    if amplitude is not None:
        amp = project.add(Amplitude(name="Ramp", points=amplitude))
        force.amplitude = amp.id
    step = SolveStep(
        type="transient",
        physics=["solid_mechanics"],
        settings={"time_step": T1 / per_period, "end_time": end, **(settings or {})},
    )
    study = project.add(Study(name="Dynamics", component=comp.id, solver=solver, steps=[step]))
    run = run_study(project, study.id, tmp_path, tmp_path / "run", timeout_s=900)
    tip = run.mesh.groups["Bar/Tip"].node_ids
    pts = [
        (s.value, s.fields["displacement"].at(tip)[:, 1].mean())
        for s in run.results.steps
        if "displacement" in s.fields and s.value > 0
    ]
    return np.array(pts).T


def _check(name, solver, t, u, ref):
    peak = np.max(np.abs(ref))
    worst = float(np.max(np.abs(u - ref)) / peak)
    print(f"{solver} {name}: {len(t)} steps, largest error {100 * worst:.2f} % of the peak, "
          f"peak {np.min(u):.5g} m against {np.min(ref):.5g} m")  # fmt: skip
    assert worst < 4e-2
    assert np.min(u) == pytest.approx(np.min(ref), rel=2e-2)


@over("calculix", "code_aster", "fenicsx", "elmer", "moose")
def test_sudden_load(tmp_path, solver):
    pytest.importorskip("OCP")
    # Undamped, the second mode (2.5 % of the deflection) must be followed too: with 60
    # steps a period Newmark stretches its period by 3.6 % and the peak reads 2.5 % low.
    t, u = _run(tmp_path, solver, 1.5 * T1, per_period=200)
    _check("sudden load, undamped", solver, t, u, sudden(t))


@over("calculix", "code_aster", "fenicsx", "elmer", "moose")
def test_rayleigh_damping(tmp_path, solver):
    pytest.importorskip("OCP")
    a = 2 * ZETA * W[0]  # mass-proportional: 5 % in the first mode
    t, u = _run(tmp_path, solver, 3 * T1, {"rayleigh_alpha": a})
    _check("sudden load, 5 % damping", solver, t, u, sudden(t, a / (2 * W)))
    late = t > 2 * T1  # the oscillation has died down towards the static deflection
    assert np.ptp(u[late]) < 0.75 * np.ptp(sudden(t[late]))


@over("calculix", "code_aster", "fenicsx", "elmer", "moose")
def test_ramped_load_follows_its_amplitude(tmp_path, solver):
    pytest.importorskip("OCP")
    t, u = _run(tmp_path, solver, 2 * T1, amplitude=[(0.0, 0.0), (T1, 1.0), (3 * T1, 1.0)])
    _check("load ramped over one period", solver, t, u, ramped(t, T1))


@over("calculix", "code_aster", "fenicsx", "elmer", "moose")
def test_ramped_pressure_follows_its_amplitude(tmp_path, solver):
    """A pressure following an amplitude (ADR 0090: claimed on four solvers with no
    benchmark): p = P / A on the tip face, ramped over one bending period T1, which is
    30 of the bar's axial periods, so the tip moves quasi-statically along the bar:
    u_x = -p L / E · f(t), within 2 % of the largest."""
    pytest.importorskip("OCP")
    pressure = Feature(type="pressure", selection="Bar/Tip",
                       values={"p": Quantity(value=P / A, unit="Pa")})  # fmt: skip
    physics = Physics(
        type="solid_mechanics",
        settings={"temperature_dependent_materials": False},
        features=[Feature(type="fixed", selection="Bar/Root"), pressure],
    )
    project, comp = bar_project(write_bar_step(tmp_path / "bar.step"), [physics], mesh_size_mm=5.0)
    ramp = project.add(Amplitude(name="Ramp", points=[(0.0, 0.0), (T1, 1.0), (3 * T1, 1.0)]))
    pressure.amplitude = ramp.id
    step = SolveStep(type="transient", physics=["solid_mechanics"],
                     settings={"time_step": T1 / 60, "end_time": 2 * T1})  # fmt: skip
    study = project.add(Study(name="Dynamics", component=comp.id, solver=solver, steps=[step]))
    run = run_study(project, study.id, tmp_path, tmp_path / "run", timeout_s=900)
    tip = run.mesh.groups["Bar/Tip"].node_ids
    t, u = np.array([(s.value, s.fields["displacement"].at(tip)[:, 0].mean())
                     for s in run.results.steps if "displacement" in s.fields
                     and s.value > 0]).T  # fmt: skip
    from puzzle.materials import library_material

    steel_e = library_material("structural_steel").properties["youngs_modulus"].to_si()
    ref = -P / A * L / steel_e * np.array([ramp.at(x) for x in t])
    worst = float(np.max(np.abs(u - ref)) / np.max(np.abs(ref)))
    print(
        f"{solver} pressure ramped over T1: {len(t)} steps, end {u[-1]:.5g} m "
        f"({ref[-1]:.5g}), largest error {100 * worst:.2f} % of the largest"
    )
    assert worst < 2e-2


def harmonic(f, zeta=None):
    """The tip's complex displacement under a 100 N tip force (-y) at f Hz."""
    r = 2 * np.pi * f / W
    z = np.zeros_like(W) if zeta is None else zeta
    return -(S / (1 - r**2 + 2j * z * r)).sum()


@over("calculix", "code_aster", "fenicsx", "elmer")
@pytest.mark.parametrize(
    "damped", [False, True, "both"], ids=["undamped", "damped", "mass_and_stiffness"]
)
def test_harmonic_response(tmp_path, solver, damped):
    """Below and above the first mode, undamped, with 5 % Rayleigh mass damping in the
    first mode, and with both terms (ADR 0090 to-check 1: alpha multiplies M and beta K,
    zeta_n = alpha / 2 w_n + beta w_n / 2; 3 % and 2 % in the first mode, swapped they
    would give it 0.3 % and 50 %): the tip's amplitude within 1 % and its phase within
    2 degrees. Code_Aster and FEniCSx solve the full system; CalculiX superposes its
    first 20 modes."""
    pytest.importorskip("OCP")
    force = Feature(type="force", selection="Bar/Tip", values={"y": Quantity(value=-P, unit="N")})
    physics = Physics(
        type="solid_mechanics",
        features=[Feature(type="fixed", selection="Bar/Root"), force],
        settings={"temperature_dependent_materials": False},
    )
    project, comp = bar_project(write_bar_step(tmp_path / "bar.step"), [physics], mesh_size_mm=5.0)
    a = 2 * ZETA * W[0]
    b = 0.0
    settings = {"frequencies": "100, 150, 300, 600"}
    if damped == "both":
        a, b = 2 * 0.03 * W[0], 2 * 0.02 / W[0]
        settings["rayleigh_beta"] = b
    if damped:
        settings["rayleigh_alpha"] = a
    step = SolveStep(type="frequency_domain", physics=["solid_mechanics"], settings=settings)
    study = project.add(Study(name="Harmonic", component=comp.id, solver=solver, steps=[step]))
    run = run_study(project, study.id, tmp_path, tmp_path / "run", timeout_s=900)
    tip = run.mesh.groups["Bar/Tip"].node_ids
    assert [s.kind for s in run.results.steps] == ["frequency_domain"] * 4
    for s in run.results.steps:
        expected = harmonic(s.value, a / (2 * W) + b * W / 2 if damped else None)
        amp = s.fields["displacement_amplitude"].at(tip)[:, 1].mean()
        phase = s.fields["displacement_phase"].at(tip)[:, 1].mean()
        want = np.degrees(np.angle(expected))
        print(f"{solver} {s.label()}: amplitude {amp:.5g} m (theory {abs(expected):.5g}), "
              f"phase {phase:.1f}° (theory {want:.1f}°)")  # fmt: skip
        assert amp == pytest.approx(abs(expected), rel=1e-2)
        assert abs((phase - want + 180) % 360 - 180) < 2.0


@over("calculix")
def test_modal_superposition_transient(tmp_path, solver):
    """The sudden load by superposing the first 20 modes (method modal) instead of
    solving the whole system: the same history."""
    pytest.importorskip("OCP")
    t, u = _run(tmp_path, solver, 1.5 * T1, {"method": "modal", "modes": 20}, per_period=200)
    _check("sudden load, modal superposition", solver, t, u, sudden(t))


@over("moose")
def test_hht_and_stiffness_damping_match_calculix(tmp_path, solver):
    """HHT's numerical damping and Rayleigh stiffness damping, which no closed form here
    covers (HHT damps by the step's share of each period), against CalculiX on the same
    mesh (ADR 0111: MOOSE's β and γ written from α as CalculiX's *DYNAMIC takes them):
    α = -0.1, 3 % mass and 2 % stiffness damping in the first mode, 60 steps a period."""
    pytest.importorskip("OCP")
    if not runtime_for("calculix").available("ccx"):
        pytest.skip("needs CalculiX")
    settings = {"hht_alpha": -0.1, "rayleigh_alpha": 2 * 0.03 * W[0],
                "rayleigh_beta": 2 * 0.02 / W[0]}  # fmt: skip
    (tmp_path / "ccx").mkdir()
    (tmp_path / "other").mkdir()
    t0, u0 = _run(tmp_path / "ccx", "calculix", 2 * T1, settings)
    t, u = _run(tmp_path / "other", solver, 2 * T1, settings)
    assert t == pytest.approx(t0, rel=1e-5)  # CalculiX's .frd prints six digits of time
    worst = float(np.max(np.abs(u - u0)) / np.max(np.abs(u0)))
    print(f"{solver} HHT and stiffness damping: {len(t)} steps, largest difference "
          f"from CalculiX {100 * worst:.3f} % of its peak, end {u[-1]:.6g} m "
          f"({u0[-1]:.6g})")  # fmt: skip
    assert worst < 4e-3  # measured 0.352 % (2026-12-07)


def test_what_a_solver_cannot_do_is_refused(tmp_path):
    """A damping ratio without modes, modal transients on Code_Aster, FEniCSx and Elmer,
    and HHT on Elmer, are refused."""
    pytest.importorskip("OCP")
    from puzzle.adapters.calculix.inp import write_inp
    from puzzle.adapters.code_aster.comm import write_case
    from puzzle.errors import PuzzleError
    from puzzle.mesh import generate_mesh

    physics = Physics(
        type="solid_mechanics", features=[Feature(type="fixed", selection="Bar/Root")]
    )
    project, comp = bar_project(write_bar_step(tmp_path / "bar.step"), [physics], mesh_size_mm=10.0)
    mesh = generate_mesh(project, comp.id, tmp_path, tmp_path / "m").mesh
    timing = {"time_step": 1e-4, "end_time": 1e-3}
    ratio = SolveStep(
        type="transient", physics=["solid_mechanics"], settings=timing | {"damping_ratio": 0.02}
    )
    study = project.add(Study(name="R", component=comp.id, solver="calculix", steps=[ratio]))
    with pytest.raises(PuzzleError, match="modal damping ratio needs modal superposition"):
        write_inp(project, study, mesh)
    modal = SolveStep(
        type="transient", physics=["solid_mechanics"], settings=timing | {"method": "modal"}
    )
    study.steps = [modal]
    with pytest.raises(PuzzleError, match="Code_Aster solves transients directly"):
        write_case(project, study, mesh, tmp_path / "ca")
    from puzzle.adapters.fenicsx.case import write_case as write_fenicsx

    study.solver = "fenicsx"
    with pytest.raises(PuzzleError, match="FEniCSx solves structural dynamics directly"):
        write_fenicsx(project, study, mesh, tmp_path / "fx")
    from puzzle.adapters.elmer.sif import write_case as write_elmer

    study.solver = "elmer"
    with pytest.raises(PuzzleError, match="Elmer solves structural dynamics directly"):
        write_elmer(project, study, mesh, tmp_path / "el")
    study.steps = [
        SolveStep(
            type="transient", physics=["solid_mechanics"], settings=timing | {"hht_alpha": -0.1}
        )
    ]
    with pytest.raises(PuzzleError, match="HHT numerical damping"):
        write_elmer(project, study, mesh, tmp_path / "el2")
