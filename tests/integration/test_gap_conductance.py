"""Heat across a contact at its conductance (ADR 0111): q = h ΔT at the interface.

The 200 x 10 x 10 mm steel bar is two halves meshed apart (2.5 and 1.6 mm), the left end
at 100 °C, the right at 20 °C, the sides insulated. In series, the flux is
q = 80 K / (2 L/k + 1/h) and the temperature jumps by q/h at x = 100 mm, linear on each
side: exact on any mesh, so the tolerances are the solvers' printed digits.
"""

import numpy as np
import pytest
from conftest_geometry import split_bar_project
from solvers import over

from puzzle.adapters.common import InputError
from puzzle.errors import PuzzleError
from puzzle.materials import library_material
from puzzle.model import Contact, Feature, Quantity
from puzzle.solve import run_study

HALF = 0.1  # m
H = 600.0  # W/(m²·K): 1/h about half the bar's own resistance
K = library_material("structural_steel").properties["thermal_conductivity"].to_si()


def _bar(tmp_path, solver, kind, conductance=H):
    contact = Contact(
        name="Joint",
        type=kind,
        source="Right/Start",
        target="Left/End",
        conductance=None if conductance is None else Quantity(value=conductance, unit="W/(m^2*K)"),
    )
    ends = [
        Feature(type="temperature", selection=where, values={"T": Quantity(value=t, unit="degC")})
        for where, t in (("Left/Start", 100), ("Right/End", 20))
    ]
    return split_bar_project(tmp_path, solver, ends, contact, physics="heat_transfer",
                             settings={"temperature_dependent_materials": False})  # fmt: skip


def _solved(tmp_path, project, study):
    run = run_study(project, study.id, tmp_path, tmp_path / "run", timeout_s=1800)
    T = run.results.last("temperature")
    return run.mesh.node_coords(T.ids)[:, 0], T.values[:, 0]


@over("calculix", "moose")
@pytest.mark.parametrize("kind", ["frictionless", "bonded"])
def test_the_temperature_jumps_by_q_over_h(tmp_path, solver, kind):
    project, study = _bar(tmp_path, solver, kind)
    x, T = _solved(tmp_path, project, study)
    q = 80.0 / (2 * HALF / K + 1 / H)
    at = np.abs(x - HALF) < 1e-9
    jump = T[at].max() - T[at].min()
    exact = np.where(x < HALF - 1e-9, 373.15 - q * x / K, 293.15 + q * (2 * HALF - x) / K)
    off = np.abs(T[~at] - exact[~at]).max()
    print(f"{solver} {kind}: jump {jump:.6f} K (q/h {q / H:.6f}), profile off by {off:.1e} K")
    # measured: MOOSE 24.614320 K and 5.7e-8 K; CalculiX 24.614 K and 5.9e-4 K, its .frd
    # printing five digits
    assert jump == pytest.approx(q / H, abs=2e-3)
    assert off < 1e-3
    # each face at one temperature: the jump is the same everywhere on the interface
    face = T[at]
    assert np.minimum(np.abs(face - face.max()), np.abs(face - face.min())).max() < 1e-3


@over("calculix", "moose")
def test_a_contact_without_a_conductance_passes_no_heat(tmp_path, solver):
    project, study = _bar(tmp_path, solver, "frictionless", conductance=None)
    x, T = _solved(tmp_path, project, study)
    print(f"{solver}: left half down to {T[x < HALF - 1e-9].min() - 273.15:.6f} °C, "
          f"right half up to {T[x > HALF + 1e-9].max() - 273.15:.6f} °C")  # fmt: skip
    # each half takes its own end's temperature throughout (x = 100 mm is on both)
    assert np.abs(T[x < HALF - 1e-9] - 373.15).max() < 1e-3
    assert np.abs(T[x > HALF + 1e-9] - 293.15).max() < 1e-3


# --- conductance following the contact pressure: heat and structure solved together -------

H0, SLOPE = 2000.0, 1.5e-4  # W/(m²·K), W/(m²·K·Pa): h = 5000 at 20 MPa


def _pressed(tmp_path, solver, h0=H0, slope=SLOPE, open_gap=False, friction=None,
             expand=False, order=2, alike=False):  # fmt: skip
    """`pressed_project` solved: the joint's temperature jump (the faces' means), the
    conductivities, the last step and the run."""
    project, study, k = pressed_project(tmp_path, solver, h0, slope, open_gap, friction,
                                        expand, order, alike)  # fmt: skip
    run = run_study(project, study.id, tmp_path, tmp_path / "run", timeout_s=3600)
    run.component = project.objects[study.component]
    step = run.results.steps[-1]
    return jump_of(run, step), k, step, run


def jump_of(run, step) -> float:
    """The cap's contact face's mean temperature less the base's."""
    T = step.fields["temperature"]
    values = dict(zip(T.ids.tolist(), T.values[:, 0], strict=True))
    cap = np.mean([values[n] for n in run.mesh.groups["Cap/Bottom"].node_ids])
    base = np.mean([values[n] for n in run.mesh.groups["Base/Top"].node_ids])
    return cap - base


def pressed_project(tmp_path, solver, h0=H0, slope=SLOPE, open_gap=False, friction=None,
                    expand=False, order=2, alike=False):  # fmt: skip
    """test_contact.py's stack (aluminium cap on a steel base, 10 mm cubes meshed apart)
    pressed at 20 MPa, 100 °C on the cap's top and 20 °C under the base, solved as heat and
    structure together. Both materials expand by nothing here unless `expand`: held at its
    foot, a block with a temperature gradient would bend against the hold, and the contact
    pressure, so h, would vary over the face; without it the pressure is p everywhere, so
    q = 80 K / (L/k_s + L/k_a + 1/(h0 + a p)). `open_gap`: the cap held 10 µm off the base;
    `friction`: a frictional contact of that mu (written in mm and MPa on MOOSE)."""
    from test_contact import _stack

    from puzzle.model import Material, Physics

    contact = Contact(
        name="Interface", type="frictional" if friction else "frictionless",
        friction=friction, source="Cap/Bottom", target="Base/Top",
        conductance=Quantity(value=h0, unit="W/(m^2*K)") if h0 else None,
        conductance_per_pressure=Quantity(value=slope, unit="W/(m^2*K*Pa)") if slope else None,
    )  # fmt: skip
    project, study = _stack(tmp_path, solver, contact, order=order)
    comp = project.objects[study.component]
    k = {}
    for m in project.objects.values():
        if isinstance(m, Material):
            if not expand:
                m.properties["thermal_expansion"] = Quantity(value=0.0, unit="1/K")
            m.tables.pop("thermal_expansion", None)
            k["steel" if "steel" in m.name.lower() else "aluminium"] = m.properties[
                "thermal_conductivity"
            ].to_si()
    ends = [
        Feature(type="temperature", selection=where, values={"T": Quantity(value=t, unit="degC")})
        for where, t in (("Cap/Top", 100), ("Base/Bottom", 20))
    ]
    comp.physics.append(Physics(type="heat_transfer", features=ends,
                                settings={"temperature_dependent_materials": False}))  # fmt: skip
    comp.couplings = ["thermal_expansion"]
    if friction:  # the cap held sideways by friction alone: MOOSE can't also hold its
        # contact face's nodes (`inputfile._check_held_sources`)
        solid = next(ph for ph in comp.physics if ph.type == "solid_mechanics")
        solid.features = [f for f in solid.features if not f.selection.startswith("Cap/Sym")]
        study.weak_springs = "never"  # sticking holds it; on both solvers alike
    if alike:  # the cap's ν/E the base's: both faces spread alike under p, so friction
        # carries nothing and the pressure is p everywhere, as in the frictionless stack
        metals = {("steel" if "steel" in m.name.lower() else "aluminium"): m
                  for m in project.objects.values() if isinstance(m, Material)}  # fmt: skip
        e = {n: m.properties["youngs_modulus"].to_si() for n, m in metals.items()}
        nu = metals["steel"].properties["poissons_ratio"].value * e["aluminium"] / e["steel"]
        metals["aluminium"].properties["poissons_ratio"] = Quantity(value=nu, unit="")
    if open_gap:
        solid = next(ph for ph in comp.physics if ph.type == "solid_mechanics")
        held = Feature(type="displacement", selection="Cap/Top",
                       values={"z": Quantity(value=0, unit="m")})  # fmt: skip
        solid.features = [f for f in solid.features if f.type != "pressure"] + [held]
        comp.contacts[0] = contact.model_copy(
            update={"interface": "offset", "offset": Quantity(value=0.01, unit="mm")})  # fmt: skip
    return project, study, k


@over("calculix", "moose")
@pytest.mark.parametrize("h0", [H0, None])
def test_the_conductance_follows_the_contact_pressure(tmp_path, solver, h0):
    from test_contact import PRESSURE, SIDE

    jump, k, step, _run = _pressed(tmp_path, solver, h0=h0)
    h = (h0 or 0.0) + SLOPE * PRESSURE
    q = 80.0 / (SIDE / k["steel"] + SIDE / k["aluminium"] + 1 / h)
    p = step.fields["contact_pressure"].values[:, 0]
    print(f"{solver} h0={h0}: jump {jump:.6f} K (q/h {q / h:.6f}, {jump / (q / h) - 1:+.1e}), "
          f"pressure {p.min():.5g}..{p.max():.5g} Pa")  # fmt: skip
    # measured (faces' mean temperatures): both terms, MOOSE +1.4e-5 (its multiplier
    # scatters 0.998..1.005 of p node to node, and h with it), CalculiX +5.1e-6 (its .frd's
    # digits); a p alone MOOSE +1.9e-5 (h0 alone exact, 3.5e-9), CalculiX +9.0e-6
    assert jump == pytest.approx(q / h, rel=1e-4)


@over("calculix", "moose")
def test_an_open_interface(tmp_path, solver):
    """The faces held 10 µm apart with the structure solved: no contact pressure, so h0
    passes nothing; heat crosses only where the faces touch (ADR 0111). CalculiX's *GAP
    CONDUCTANCE acts on closed contact only; MOOSE's h0 is fed a flag set where the
    contact pressure is positive. Both measured 80 K, the whole drop at the gap."""
    jump, _k, _step, _run = _pressed(tmp_path, solver, slope=None, open_gap=True)
    print(f"{solver}: jump across the open gap {jump:.6f} K")
    assert jump == pytest.approx(80.0, abs=1e-3)


@over("moose")
def test_heat_crosses_a_frictional_contact(tmp_path, solver):
    """The pressure conductance above across a frictional contact (mu 0.3, the metals
    spreading alike so nothing slides): MOOSE writes the whole model in mm, MPa and N
    then, the heat in mJ, mW and tonnes (`inputfile.Units`), so this checks the heat
    terms' scaling and the closed flag's threshold in MPa."""
    from test_contact import PRESSURE, SIDE

    jump, k, step, _run = _pressed(tmp_path, solver, friction=0.3, order=1, alike=True)
    h = H0 + SLOPE * PRESSURE
    q = 80.0 / (SIDE / k["steel"] + SIDE / k["aluminium"] + 1 / h)
    p = step.fields["contact_pressure"].values[:, 0]
    print(f"{solver}: jump {jump:.6f} K (q/h {q / h:.6f}, {jump / (q / h) - 1:+.1e}), "
          f"pressure {p.min():.5g}..{p.max():.5g} Pa")  # fmt: skip
    # measured 2026-12-06 on tet4: +1.9e-5 (frictionless on tet10 +1.4e-5), p uniform
    assert jump == pytest.approx(q / h, rel=1e-4)


@over("moose")
def test_friction_holds_against_thermal_expansion(tmp_path, solver):
    """The stack heated as above with each metal's expansion: the hotter aluminium cap
    grows more than the steel base, and friction (mu 0.3) at 20 MPa holds it back where it
    can. Compared with CalculiX on the same first-order mesh: the cap's spread at its top
    and the force friction carries. Measured 2026-12-06: spread 2.979 µm against 3.001
    (−0.73 %), friction 599.7 N against 600.2 (−0.08 %; μ × 1999 N, the face sliding),
    the temperature jump −1.6e-4. MOOSE needs automatic scaling here (`_executioner`)."""
    from puzzle.post.contact import contact_results

    found = {}
    for name in (solver, "calculix"):
        (tmp_path / name).mkdir()
        jump, _k, step, run = _pressed(tmp_path / name, name, friction=0.3, expand=True,
                                       order=1)  # fmt: skip
        u = step.fields["displacement"]
        at = dict(zip(u.ids.tolist(), u.values[:, 0], strict=True))
        spread = np.mean([at[n] for n in run.mesh.groups["Cap/Top"].node_ids])
        [r] = contact_results(step, run.component, run.mesh)
        found[name] = (spread, r.tangential_force, jump)
        print(f"{name}: cap top spread {spread:.6g} m, frictional {r.tangential_force:.5g} N "
              f"(normal {r.normal_force:.5g}), sticking {r.sticking_share:.3f}, "
              f"jump {jump:.6f} K")  # fmt: skip
    ours, theirs = found[solver], found["calculix"]
    assert ours[0] == pytest.approx(theirs[0], rel=0.015)
    assert ours[1] == pytest.approx(theirs[1], rel=0.005)
    assert ours[2] == pytest.approx(theirs[2], rel=5e-4)


def test_a_pressure_conductance_needs_the_structure(tmp_path):
    from puzzle.adapters import available_adapters

    project, study = _bar(tmp_path, "moose", "frictionless")
    comp = next(iter(c for c in project.objects.values() if hasattr(c, "contacts")))
    comp.contacts[0] = comp.contacts[0].model_copy(update={
        "conductance_per_pressure": Quantity(value=1e-4, unit="W/(m^2*K*Pa)")})  # fmt: skip
    for solver in ("moose", "calculix"):
        study.solver = solver
        with pytest.raises(PuzzleError, match="structure solved with the heat"):
            run_study(project, study.id, tmp_path, tmp_path / f"run_{solver}", timeout_s=600)
    assert "pressure" not in available_adapters()["code_aster"].capabilities.contact_conductance


def test_a_solver_without_it_refuses_a_conductance(tmp_path):
    from puzzle.adapters import available_adapters
    from puzzle.adapters.common import refuse_conductance
    from puzzle.model import Component

    project, study = _bar(tmp_path, "code_aster", "frictionless")
    problems = available_adapters()["code_aster"]().check(project, study)
    assert any("conductance" in p for p in problems), problems
    with pytest.raises(InputError, match="conductance") as caught:  # its writer too
        refuse_conductance(project.get(study.component, Component), study, "Code_Aster")
    assert caught.value.code == "unsupported"
    assert not available_adapters()["moose"]().check(project, study)
