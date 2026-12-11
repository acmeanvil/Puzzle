"""A heat study and a structure study solved together on MOOSE (ADR 0111, MultiApps:
`coupled.thermal_stress`, `adapters/moose/multiapp.py`): test_gap_conductance.py's
pressed stack (an aluminium cap on a steel base, 10 mm cubes meshed apart, 20 MPa on
top, 100 °C on the cap's top and 20 °C under the base, a contact whose conductance is
h0 + a p), its heat and its structure each its own study on the one component. The
structure takes the heat's temperature through each body (its thermal expansion), the
heat the structure's contact pressure (its conductance).

- Without expansion the pressure is 20 MPa everywhere, so the jump at the contact is
  q/h exactly, q = 80 K / (L/k_s + L/k_a + 1/(h0 + a p)).
- With expansion the cap, held at its foot by the base, bends: the pressure, so h, varies
  over the face. The same project solved as one input (heat and structure together, the
  thermal_expansion coupling) is the reference.
- In time (`coupled.paced`): a transient heat study and a static structure study, the
  structure solved at each of the heat's times. A bar on rollers grows by exactly
  alpha (integral of (T - TREF) dV) / A at every time; the stack (no expansion) gives the
  heat alone across a constant h0 + a p at every time.

Measured 2026-12-10 (MOOSE's image of 2026-08-15): see each test.
"""

import numpy as np
import pytest
from coupled_cases import by_physics
from solvers import over
from test_gap_conductance import H0, SLOPE, jump_of, pressed_project
from written_or_refused import _Stopped, no_solver

from puzzle import coupled
from puzzle.solve import run_study
from puzzle.transfer import map_field


def _pair(tmp_path, expand=False):
    project, study, k = pressed_project(tmp_path, "moose", expand=expand)
    pair, heat, structure = by_physics(project, study)
    return project, study, pair, heat, structure, k


def test_what_moose_is_given(tmp_path):
    project, _one, pair, heat, structure, _k = _pair(tmp_path)
    fields = sorted(e.field for e in pair.exchanges)
    assert fields == ["body_temperature", "body_temperature", "contact_pressure"]
    assert pair.studies[0] == heat.id  # the heat leads
    work = tmp_path / "run"
    with no_solver(), pytest.raises(_Stopped):
        run_study(project, heat.id, tmp_path, work)
    lead = (work / "job.i").read_text(encoding="utf-8")
    other = (work / coupled.PARTNER / "job.i").read_text(encoding="utf-8")
    # the heat's temperature into the structure's bodies, its expansion driven by it
    assert "ShapeEvaluation" not in lead  # a shared face's node took the other body's
    assert lead.count("MultiAppGeneralFieldNearestLocationTransfer") == 3
    assert "ComputeThermalExpansionEigenstrain" in other and "  [temperature]" in other
    assert "HeatConduction" not in other and "disp_x" not in lead
    # the structure's contact multiplier into the heat's gap block, feeding h0's flag and
    # the pressure's part
    assert (
        "source_variable = c1_normal_lm" in lead and "from_blocks = c1_secondary_subdomain" in lead
    )
    assert "contact_pressure = in3" in lead and "coupled_variables = in3" in lead
    assert pair.relaxation == 1.0 and "relaxation_factor" not in lead  # a weak coupling
    assert coupled.make(project, structure, "", heat, "")["studies"][0] == str(heat.id)


def test_what_cant_be_passed_is_refused(tmp_path):
    from puzzle.adapters.common import InputError

    project, _one, pair, heat, structure, _k = _pair(tmp_path)
    step = structure.steps[0]
    project.objects[structure.id] = structure.model_copy(update={"steps": [step.model_copy(
        update={"settings": {**step.settings, "geometric_nonlinearity": True}})]})  # fmt: skip
    with no_solver(), pytest.raises(InputError) as raised:
        run_study(project, heat.id, tmp_path, tmp_path / "run")
    assert "under small strain so far" in str(raised.value)


@over("moose")
def test_the_conductance_follows_the_pressure_across_studies(solver, tmp_path):
    """No expansion: the pressure 20 MPa everywhere, the jump q/h. Measured: +1.4e-5,
    as the one input (its multiplier scatters 0.998..1.005 of p node to node, and h with
    it); two passes (the second finds nothing changed)."""
    from test_contact import PRESSURE, SIDE

    project, _one, _pair_, heat, structure, k = _pair(tmp_path)
    run = run_study(project, heat.id, tmp_path, tmp_path / "run", timeout_s=3600)
    step = run.results.steps[-1]
    jump = jump_of(run, step)
    h = H0 + SLOPE * PRESSURE
    q = 80.0 / (SIDE / k["steel"] + SIDE / k["aluminium"] + 1 / h)
    other = run.partners[structure.id].results.steps[-1]
    p = other.fields["contact_pressure"].values[:, 0]
    print(f"jump {jump:.6f} K (q/h {q / h:.6f}, {jump / (q / h) - 1:+.1e}), "
          f"pressure {p.min():.5g}..{p.max():.5g} Pa")  # fmt: skip
    assert jump == pytest.approx(q / h, rel=1e-4)


LX, LY, LZ = 0.05, 0.01, 0.01  # the paced bar, m
TREF = 293.15  # K: the structure's reference temperature (20 °C) and the bar's start


def _paced_bar(tmp_path):
    """A steel bar 50 x 10 x 10 mm at 20 °C, its cold end stepped to 120 °C at t = 0 and
    insulated elsewhere (a transient heat study, 2 s steps to 20 s), on rollers on x = 0,
    y = 0 and z = 0 (a static structure study taking the heat's temperature)."""
    import gmsh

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
    from puzzle.model.schema import CoupledStudy

    path = tmp_path / "bar.step"
    with gmsh_session("bar"):
        gmsh.model.occ.addBox(0, 0, 0, LX, LY, LZ)
        gmsh.model.occ.synchronize()
        gmsh.write(str(path))
    model = import_step(path)
    p = Project(name="paced bar")
    geo = p.add(Geometry(name="Bar", source="bar.step", selections=[
        NamedSelection(name="Body", entity="body", members=["body-1"]),
        NamedSelection(name="Cold", entity="face", members=model.faces_on_plane("x", 0.0)),
        NamedSelection(name="Far", entity="face", members=model.faces_on_plane("x", LX)),
        NamedSelection(name="Side", entity="face", members=model.faces_on_plane("y", 0.0)),
        NamedSelection(name="Bottom", entity="face", members=model.faces_on_plane("z", 0.0)),
    ]))  # fmt: skip
    steel = add_library_material(p, "structural_steel")
    mesh = p.add(MeshRecipe(name="Tets", element_order=1,
                            global_size=Quantity(value=2.5, unit="mm")))  # fmt: skip

    def at(selection, **axes):
        return Feature(type="displacement", selection=selection,
                       values={a: Quantity(value=0.0, unit="m") for a in axes})  # fmt: skip

    plain = {"temperature_dependent_materials": False}
    comp = p.add(Component(
        name="Bar", parts=[PartInstance(name="Bar", geometry=geo.id)], mesh=mesh.id,
        materials=[MaterialAssignment(material=steel.id, selection="Bar/Body")],
        physics=[
            Physics(type="heat_transfer", settings=plain | {
                "initial_temperature": Quantity(value=TREF, unit="K")}, features=[
                Feature(type="temperature", selection="Bar/Cold",
                        values={"T": Quantity(value=TREF + 100.0, unit="K")})]),
            Physics(type="solid_mechanics", settings=plain, features=[
                at("Bar/Cold", x=0), at("Bar/Side", y=0), at("Bar/Bottom", z=0)]),
        ]))  # fmt: skip
    heat = p.add(Study(name="Heat", component=comp.id, solver="moose", steps=[SolveStep(
        type="transient", physics=["heat_transfer"],
        settings={"time_step": 2.0, "end_time": 20.0})]))  # fmt: skip
    structure = p.add(Study(name="Structure", component=comp.id, solver="moose",
                            steps=[SolveStep(type="stationary",
                                             physics=["solid_mechanics"])]))  # fmt: skip
    pair = p.add(CoupledStudy(**coupled.make(p, structure, "", heat, "")))
    return p, pair, heat, structure, steel


def test_a_static_structure_follows_a_transient_heat_study(tmp_path):
    p, pair, heat, structure, _steel = _paced_bar(tmp_path)
    assert coupled.paced(p, heat, structure)
    assert coupled.check(p, pair, {"moose": _moose_caps()}) == []
    work = tmp_path / "run"
    with no_solver(), pytest.raises(_Stopped):
        run_study(p, heat.id, tmp_path, work)
    lead = (work / "job.i").read_text(encoding="utf-8")
    other = (work / coupled.PARTNER / "job.i").read_text(encoding="utf-8")
    assert "TransientMultiApp" in lead
    # the structure steps in time with the heat, each time a static solve: no inertia
    assert "type = Transient" in other and "dt = 2" in other and "end_time = 20" in other
    assert "Dynamic" not in other and "QuasiStatic" in other
    # a structure in time (dynamics) is refused beside the heat
    step = structure.steps[0]
    times = {"time_step": 2.0, "end_time": 20.0}
    dynamic = step.model_copy(update={"type": "transient", "settings": times})
    p.objects[structure.id] = structure.model_copy(update={"steps": [dynamic]})
    from puzzle.adapters.common import InputError

    with no_solver(), pytest.raises(InputError) as raised:
        run_study(p, heat.id, tmp_path, tmp_path / "again")
    assert "quasi-static" in str(raised.value)


def _moose_caps():
    from puzzle.adapters.moose import MooseAdapter

    return MooseAdapter().capabilities


def _integral(mesh, t) -> float:
    """The integral of (T - TREF) dV over linear tetrahedra: their corners' mean."""
    at = dict(zip(t.ids.tolist(), t.values[:, 0], strict=True))
    total = 0.0
    for b in (b for b in mesh.blocks if b.dim == 3):
        c = b.connectivity[:, :4]
        xyz = mesh.node_coords(c.ravel()).reshape(-1, 4, 3)
        v = np.abs(np.linalg.det(xyz[:, 1:] - xyz[:, :1])) / 6
        total += float((v * (np.vectorize(at.__getitem__)(c).mean(axis=1) - TREF)).sum())
    return total


def _far_mean(mesh, u) -> float:
    """The far face's area-weighted mean displacement along x."""
    at = dict(zip(u.ids.tolist(), u.values[:, 0], strict=True))
    total = area = 0.0
    for b in mesh.groups["Bar/Far"].blocks(mesh):
        tri = b.connectivity[:, :3]
        xyz = mesh.node_coords(tri.ravel()).reshape(-1, 3, 3)
        a = 0.5 * np.linalg.norm(np.cross(xyz[:, 1] - xyz[:, 0], xyz[:, 2] - xyz[:, 0]), axis=1)
        total += float((a * np.vectorize(at.__getitem__)(tri).mean(axis=1)).sum())
        area += float(a.sum())
    return total / area


@over("moose")
def test_the_bar_grows_as_its_heat_says_at_every_time(solver, tmp_path):
    """On rollers on x = 0, y = 0 and z = 0, x e_x, y e_y and z e_z are admissible virtual
    displacements, so each normal stress integrates to zero over the bar and the far face
    moves out on average by exactly alpha (integral of (T - TREF) dV) / A, whatever T is
    (test_cardinal.py's check): here at each of the heat's times, T the heat study's own.
    Measured: within 7.8e-15 at each of the ten times (1.1e-16 to 7.8e-15), the
    structure's times the heat's."""
    p, _pair, heat, structure, steel = _paced_bar(tmp_path)
    run = run_study(p, heat.id, tmp_path, tmp_path / "run", timeout_s=3600)
    other = run.partners[structure.id]
    hot, cold = run.results.steps, other.results.steps
    assert [s.value for s in cold] == pytest.approx([s.value for s in hot])
    assert len(hot) == 10 and hot[-1].value == pytest.approx(20.0)
    alpha = steel.properties["thermal_expansion"].to_si()
    worst = 0.0
    for h, s in zip(hot, cold, strict=True):
        want = alpha * _integral(run.mesh, h.fields["temperature"]) / (LY * LZ)
        got = _far_mean(other.mesh, s.fields["displacement"])
        worst = max(worst, abs(got / want - 1))
        print(f"t {h.value:5.1f} s: far face {got * 1e9:.4f} nm, alpha int / A "
              f"{want * 1e9:.4f} nm ({got / want - 1:+.2e})")  # fmt: skip
    assert worst < 1e-12


def _stack_in_time(tmp_path, constant=False):
    """The pressed stack (no expansion) starting at 20 °C, its cap's top stepped to 100 °C
    at t = 0, 0.5 s steps to 5 s: heat in time, the structure static. `constant`: the
    contact's conductance h0 + a p at 20 MPa as a constant, heat alone (the reference)."""
    from test_contact import PRESSURE

    from puzzle.model import Quantity, SolveStep, Study
    from puzzle.model.schema import CoupledStudy

    tmp_path.mkdir(parents=True, exist_ok=True)
    project, one, _k = pressed_project(tmp_path, "moose")
    comp = project.objects[one.component]
    heat_physics = next(ph for ph in comp.physics if ph.type == "heat_transfer")
    heat_physics.settings["initial_temperature"] = Quantity(value=20.0, unit="degC")
    in_time = SolveStep(type="transient", physics=["heat_transfer"],
                        settings={"time_step": 0.5, "end_time": 5.0})  # fmt: skip
    heat = project.add(Study(name="Heat", component=comp.id, solver="moose", steps=[in_time]))
    if constant:
        c = comp.contacts[0]
        comp.contacts[0] = c.model_copy(update={"conductance_per_pressure": None,
            "conductance": Quantity(value=H0 + SLOPE * PRESSURE, unit="W/(m^2*K)")})  # fmt: skip
        return project, heat, None
    structure = project.add(Study(name="Structure", component=comp.id, solver="moose",
                                  steps=[SolveStep(type="stationary",
                                                   physics=["solid_mechanics"])]))  # fmt: skip
    project.add(CoupledStudy(**coupled.make(project, heat, "", structure, "")))
    return project, heat, structure


@over("moose")
def test_the_pressure_reaches_the_heat_at_every_time(solver, tmp_path):
    """Two ways in time: without expansion the pressure is 20 MPa throughout, so the pair
    must give the heat alone across a constant h0 + a p, at every time. Measured: the
    temperatures within 4.5e-5 of the 80 K rise at every time, the jump +1.3e-5 (the
    multiplier's scatter node to node, as steady); two minutes."""
    project, heat, structure = _stack_in_time(tmp_path / "pair")
    run = run_study(project, heat.id, tmp_path / "pair", tmp_path / "pair" / "run",
                    timeout_s=3600)  # fmt: skip
    ref_project, ref_heat, _ = _stack_in_time(tmp_path / "ref", constant=True)
    ref = run_study(ref_project, ref_heat.id, tmp_path / "ref", tmp_path / "ref" / "run",
                    timeout_s=3600)  # fmt: skip
    mine, theirs = run.results.steps, ref.results.steps
    assert [s.value for s in mine] == pytest.approx([s.value for s in theirs])
    assert [s.value for s in run.partners[structure.id].results.steps] == pytest.approx(
        [s.value for s in mine])  # fmt: skip
    worst = 0.0
    for a, b in zip(mine, theirs, strict=True):
        ta = a.fields["temperature"].at(run.mesh.node_ids)[:, 0]
        tb = b.fields["temperature"].at(run.mesh.node_ids)[:, 0]
        off = float(np.abs(ta - tb).max() / 80.0)
        worst = max(worst, off)
        print(f"t {a.value:4.1f} s: jump {jump_of(run, a):.5f} K against "
              f"{jump_of(ref, b):.5f} K; temperatures within {off:.2e} of the rise")  # fmt: skip
    assert worst < 1e-4


@over("moose")
def test_thermal_stress_across_studies_matches_one_input(solver, tmp_path):
    """With expansion: against the same project solved as one input. Measured: the
    temperature within 3.8e-8 of the 80 K rise, the displacement 2.4e-8 of its largest,
    the jumps 35.802673 K both; five passes at relaxation 1."""
    project, one, _pair_, heat, structure, _k = _pair(tmp_path, expand=True)
    run = run_study(project, heat.id, tmp_path, tmp_path / "run", timeout_s=3600)
    ref = run_study(project, one.id, tmp_path, tmp_path / "one", timeout_s=3600)
    theirs = ref.results.steps[-1]
    mine = {"temperature": run.results.steps[-1],
            "displacement": run.partners[structure.id].results.steps[-1]}  # fmt: skip
    rise = 80.0
    t_mine = mine["temperature"].fields["temperature"].at(run.mesh.node_ids)[:, 0]
    t_ref = theirs.fields["temperature"].at(run.mesh.node_ids)[:, 0]
    t_off = float(np.abs(t_mine - t_ref).max() / rise)
    s_run = run.partners[structure.id]
    u_mine = mine["displacement"].fields["displacement"].at(s_run.mesh.node_ids)
    u_ref = map_field(theirs.fields["displacement"], ref.mesh, s_run.mesh).at(s_run.mesh.node_ids)
    u_off = float(np.abs(u_mine - u_ref).max() / np.abs(u_ref).max())
    print(f"temperature off by {t_off:.3g} of the rise, displacement {u_off:.3g} of its "
          f"largest; jumps {jump_of(run, mine['temperature']):.6f} against "
          f"{jump_of(ref, theirs):.6f} K")  # fmt: skip
    assert t_off < 1e-6 and u_off < 1e-6
