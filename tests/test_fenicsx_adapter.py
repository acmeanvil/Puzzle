import json
import os
from pathlib import Path

import numpy as np
import pytest
from conftest_geometry import bar_project, write_bar_step

from puzzle.adapters.common import InputError
from puzzle.adapters.fenicsx import FenicsxAdapter
from puzzle.adapters.fenicsx.case import fenicsx_python, read_results
from puzzle.mesh import generate_mesh
from puzzle.model import Feature, Physics, Quantity, SolveStep, Study


def _case(tmp_path, features, step, physics="solid_mechanics"):
    tmp_path.mkdir(parents=True, exist_ok=True)
    stepfile = write_bar_step(tmp_path / "bar.step")
    project, comp = bar_project(
        stepfile, [Physics(type=physics, features=features)], mesh_size_mm=5
    )
    study = project.add(Study(name="s", component=comp.id, solver="fenicsx", steps=[step]))
    mesh = generate_mesh(project, comp.id, tmp_path, tmp_path / "m").mesh
    return FenicsxAdapter().write_input(project, study, mesh, tmp_path / "case"), mesh


def test_case_files(tmp_path):
    fixed = Feature(type="fixed", selection="Bar/Root")
    force = Feature(type="force", selection="Bar/Tip", values={"y": Quantity(value=-100, unit="N")})
    script, _ = _case(tmp_path, [fixed, force], SolveStep(type="stationary"))
    work = script.parent
    assert script.name == "study.py" and (work / "mesh.msh").exists()
    case = json.loads((work / "case.json").read_text(encoding="utf-8"))
    assert case["physics"] == "solid_mechanics" and case["step"]["type"] == "stationary"
    assert case["materials"][0]["group"] == "Bar/Body"
    assert case["materials"][0]["properties"]["poissons_ratio"] == pytest.approx(0.3)
    tip = next(f for f in case["features"] if f["type"] == "force")
    assert tip["values"]["y"] == -100 and tip["area"] == pytest.approx(1e-4, rel=1e-9)


def test_heat_case(tmp_path):
    hot = Feature(
        type="temperature", selection="Bar/Root", values={"T": Quantity(value=100, unit="degC")}
    )
    script, _ = _case(tmp_path, [hot], SolveStep(type="stationary"), physics="heat_transfer")
    case = json.loads((script.parent / "case.json").read_text(encoding="utf-8"))
    assert case["physics"] == "heat_transfer"
    assert case["features"][0]["values"]["T"] == pytest.approx(373.15)
    tables = case["materials"][0]["tables"]
    assert [573.15, 44.01] in tables["thermal_conductivity"] and "specific_heat" in tables


def test_unsupported_steps_are_refused(tmp_path):
    with pytest.raises(InputError, match="transient"):
        _case(tmp_path, [Feature(type="fixed", selection="Bar/Root")], SolveStep(type="transient"))


def test_results_map_back_to_mesh_nodes(tmp_path):
    script, mesh = _case(
        tmp_path, [Feature(type="fixed", selection="Bar/Root")], SolveStep(type="stationary")
    )
    work = script.parent
    shuffle = np.random.default_rng(0).permutation(len(mesh.node_ids))
    coords = mesh.coords[shuffle]
    np.savez(
        work / "results.npz",
        coords=coords,
        displacement=coords * 2.0,
        stress=np.ones((len(coords), 6)),
    )
    (step,) = read_results(work).steps
    disp = step.fields["displacement"]
    assert np.array_equal(disp.ids, np.sort(mesh.node_ids))
    assert np.allclose(disp.values, 2.0 * mesh.node_coords(disp.ids))


def test_coincident_points_are_refused_by_position():
    """ADR 0090 COMMON-1: two reference points at one place gave both result points the
    last one's id ([10, 30, 30, 40]); position can't tell them apart, so it refuses."""
    from puzzle.adapters.common import match_points

    reference = np.array([[0, 0, 0], [1, 0, 0], [1, 0, 0], [2, 0, 0]], float)
    ids = np.array([10, 20, 30, 40])
    apart = np.array([[0, 0, 0], [1, 0, 0], [2, 0, 0]], float)
    assert match_points(apart, apart, np.array([1, 2, 3])).tolist() == [1, 2, 3]
    assert match_points(reference[[0, 3]], reference, ids).tolist() == [10, 40]
    with pytest.raises(InputError, match="2 mesh entities at one place") as info:
        match_points(reference + 1e-7, reference, ids)
    assert info.value.code == "unsupported"
    close = np.array([[0, 0, 0], [1e-6, 0, 0], [2, 0, 0]], float)  # near, not coincident
    assert match_points(close + 1e-9, close, np.array([1, 2, 3])).tolist() == [1, 2, 3]


def test_coincident_points_are_parted_by_their_bodies():
    """ADR 0111: two bodies touching keep their own nodes at one place (MOOSE's Hertz
    contact); each point's body picks its twin, and twins in one body still refuse."""
    from puzzle.adapters.common import match_points

    reference = np.array([[0, 0, 0], [1, 0, 0], [1, 0, 0], [2, 0, 0]], float)
    ids = np.array([10, 20, 30, 40])
    bodies = np.array([0, 0, 1, 1])
    points = reference[[3, 2, 1, 0]]
    got = match_points(points, reference, ids, labels=(np.array([1, 1, 0, 0]), bodies))
    assert got.tolist() == [40, 30, 20, 10]
    with pytest.raises(InputError, match="2 mesh entities"):
        match_points(points, reference, ids, labels=(np.zeros(4, int), np.zeros(4, int)))


def test_results_on_coincident_nodes_map_by_node_id(tmp_path):
    """study.py writes each point's mesh node: two nodes at one place keep their own
    values, which positions alone could not give them."""
    script, mesh = _case(
        tmp_path, [Feature(type="fixed", selection="Bar/Root")], SolveStep(type="stationary")
    )
    work = script.parent
    node_ids = np.loadtxt(work / "node-ids.txt", dtype=np.int64, ndmin=1)
    coords = np.load(work / "node-coords.npy")
    coords[1] = coords[0]  # a twin of node 0, as parts touching with no contact have
    np.save(work / "node-coords.npy", coords)
    values = np.arange(len(coords), dtype=float)[:, None] * np.ones(3)
    np.savez(work / "results.npz", coords=coords, node_ids=node_ids, displacement=values,
             stress=np.ones((len(coords), 6)))  # fmt: skip
    (step,) = read_results(work).steps
    disp = step.fields["displacement"]
    assert disp.at(node_ids[:2])[:, 0].tolist() == [0.0, 1.0]
    np.savez(work / "results.npz", coords=coords, displacement=values,
             stress=np.ones((len(coords), 6)))  # fmt: skip
    with pytest.raises(InputError, match="at one place"):
        read_results(work)  # no ids: refused, never a wrong value


def test_modes(tmp_path):
    script, mesh = _case(
        tmp_path, [Feature(type="fixed", selection="Bar/Root")], SolveStep(type="modal")
    )
    work = script.parent
    n = len(mesh.node_ids)
    np.savez(
        work / "results.npz",
        coords=mesh.coords,
        frequencies=np.array([10.0, 20.0]),
        modes=np.ones((2, n, 3)),
    )
    assert [(m.mode, m.value) for m in read_results(work).modes()] == [(1, 10.0), (2, 20.0)]


def test_python_discovery(tmp_path, monkeypatch):
    monkeypatch.delenv("PUZZLE_FENICSX_PYTHON", raising=False)
    env = tmp_path / "env"
    bindir = env / ("Scripts" if os.name == "nt" else "bin")
    bindir.mkdir(parents=True)
    python = bindir / "python"
    python.write_text("", encoding="utf-8")
    monkeypatch.setenv("PUZZLE_SOLVER_PATH", str(bindir))
    from puzzle.jobs import runtime

    monkeypatch.setattr(runtime, "pixi_solver_dirs", lambda: [])  # not this checkout's
    assert fenicsx_python() is None  # no dolfinx in that environment
    (env / "lib" / "python3.12" / "site-packages" / "dolfinx").mkdir(parents=True)
    if os.name != "nt":
        assert fenicsx_python() == python
    monkeypatch.setenv("PUZZLE_FENICSX_PYTHON", "/opt/x/python")
    assert fenicsx_python() == Path("/opt/x/python")


def test_electromagnetic_cases(tmp_path):
    live = Feature(
        type="electric_potential", selection="Bar/Tip", values={"V": Quantity(value=5, unit="kV")}
    )
    ground = Feature(type="ground", selection="Bar/Root")
    script, _ = _case(
        tmp_path / "e", [live, ground], SolveStep(type="stationary"), physics="electrostatics"
    )
    case = json.loads((script.parent / "case.json").read_text(encoding="utf-8"))
    assert case["physics"] == "electrostatics"
    assert {f["type"] for f in case["features"]} == {"electric_potential", "ground"}

    coil = [
        Feature(
            type="coil_current", selection="Bar/Body", values={"I": Quantity(value=1, unit="kA")}
        ),
        Feature(type="coil_start", selection="Bar/Root"),
        Feature(type="coil_end", selection="Bar/Tip"),
    ]
    script, _ = _case(tmp_path / "m", coil, SolveStep(type="stationary"), physics="magnetic_fields")
    case = json.loads((script.parent / "case.json").read_text(encoding="utf-8"))
    current = next(f for f in case["features"] if f["type"] == "coil_current")
    assert current["group"] == "Bar/Body" and current["values"]["I"] == pytest.approx(1000)

    with pytest.raises(InputError, match="one coil"):
        _case(tmp_path / "n", coil[1:], SolveStep(type="stationary"), physics="magnetic_fields")


def test_electromagnetic_results(tmp_path):
    script, mesh = _case(
        tmp_path,
        [Feature(type="ground", selection="Bar/Root")],
        SolveStep(type="stationary"),
        physics="electrostatics",
    )
    work = script.parent
    n = len(mesh.node_ids)
    np.savez(
        work / "results.npz",
        coords=mesh.coords,
        potential=np.zeros((n, 1)),
        magnetic_flux_density=np.ones((n, 3)),
        magnetic_energy=np.array(2.5e-5),
    )
    (step,) = read_results(work).steps
    assert step.fields["magnetic_flux_density"].components == ["x", "y", "z"]
    assert step.fields["electric_potential"].values.shape == (n, 1)
    energy = step.fields["magnetic_energy"]
    assert energy.location == "global" and energy.values[0, 0] == pytest.approx(2.5e-5)


def test_custom_pde_cases(tmp_path):
    from puzzle.model import CustomEquation, Unknown

    def case(equation, tmp):
        tmp.mkdir(parents=True, exist_ok=True)
        stepfile = write_bar_step(tmp / "bar.step")
        physics = Physics(
            type="custom_pde",
            equation=equation,
            features=[
                Feature(type="dirichlet", selection="Bar/Root", values={"u": Quantity(value=1.0)})
            ],
        )
        project, comp = bar_project(stepfile, [physics], mesh_size_mm=5)
        study = project.add(
            Study(
                name="s", component=comp.id, solver="fenicsx", steps=[SolveStep(type="stationary")]
            )
        )
        mesh = generate_mesh(project, comp.id, tmp, tmp / "m").mesh
        return FenicsxAdapter().write_input(project, study, mesh, tmp / "case")

    script = case(
        CustomEquation(
            unknowns=[Unknown(name="u")],
            weak_form="u * v_u * dx",
            coefficients={"k": Quantity(value=2, unit="kW/(m*K)")},
        ),
        tmp_path / "a",
    )
    written = json.loads((script.parent / "case.json").read_text(encoding="utf-8"))
    assert written["equation"]["weak_form"] == "u * v_u * dx"
    assert written["equation"]["coefficients"] == {"k": 2000.0}
    assert written["features"][0]["type"] == "dirichlet"

    two = CustomEquation(unknowns=[Unknown(name="u"), Unknown(name="p")], weak_form="0")
    with pytest.raises(InputError, match="one unknown"):
        case(two, tmp_path / "b")
    edge = CustomEquation(unknowns=[Unknown(name="E", family="N1curl")], weak_form="0")
    with pytest.raises(InputError, match="Lagrange"):
        case(edge, tmp_path / "c")
    # ADR 0090 to-check 6: a vector unknown's condition takes x, y, z; one value had
    # held nothing (dirichlet) or failed in UFL (neumann).
    vector = CustomEquation(unknowns=[Unknown(name="u", shape="vector")], weak_form="0")
    with pytest.raises(InputError, match="is a vector, so give its x, y or z") as info:
        case(vector, tmp_path / "d")
    assert info.value.code == "invalid_input"


def test_case_refuses_what_study_py_does_not_write_for_3d_solids():
    """ADR 0090 FENICS-4: case.py's SOLID_3D is what study.solve_solid has a branch for
    (it ends in a refusal, never a silent drop), so a run is refused before it starts."""
    import re

    from puzzle.adapters.fenicsx import case

    source = case.SCRIPT.read_text(encoding="utf-8")  # it imports dolfinx: read, not run
    body = source[source.index("def solve_solid(") : source.index("def solve_solid_mixed(")]
    named = set(re.findall(r'f\["type"\] == "(\w+)"', body))
    for group in re.findall(r'f\["type"\] in \(([^)]*)\)', body):
        named |= set(re.findall(r'"(\w+)"', group))
    loads = source[source.index("SOLID_LOADS = (") : source.index("def solve_solid(")]
    named |= set(re.findall(r'"(\w+)"', loads))
    assert named >= case.SOLID_3D
    assert "else:  # case.py refuses" in body


def test_finite_strain_is_written_for_large_deflection_and_rubber(tmp_path):
    """ADR 0111: a static step with large deflection, or a hyperelastic material, is
    study.solve_solid_large's: the increments asked for, the rubber's constants (C01 = 0
    for Neo-Hookean), displacement and pressure only when D1 = 0 on quadratic tets."""
    from puzzle.model.schema import Hyperelasticity, Material, MaterialModels

    fixed = Feature(type="fixed", selection="Bar/Root")
    pull = Feature(type="force", selection="Bar/Tip", values={"x": Quantity(value=10, unit="N")})
    large = SolveStep(type="stationary", settings={"geometric_nonlinearity": True,
                                                   "increments": 4})  # fmt: skip
    script, _ = _case(tmp_path / "a", [fixed, pull], large)
    case = json.loads((script.parent / "case.json").read_text(encoding="utf-8"))
    assert case["large"] == {"mixed": False, "increments": 4}
    assert "hyperelastic" not in case["materials"][0]

    def rubber(d1, order=2):
        work = tmp_path / f"r{d1}{order}"
        work.mkdir()
        stepfile = write_bar_step(work / "bar.step")
        structure = Physics(type="solid_mechanics", features=[fixed, pull])
        project, comp = bar_project(stepfile, [structure], mesh_size_mm=5)
        m = project.get(comp.materials[0].material, Material)
        m.models = MaterialModels(hyperelasticity=Hyperelasticity(c10=4e5, c01=1e5, d1=d1))
        project.objects[comp.mesh].element_order = order
        study = project.add(Study(name="s", component=comp.id, solver="fenicsx",
                                  steps=[SolveStep(type="stationary")]))  # fmt: skip
        mesh = generate_mesh(project, comp.id, work, work / "m").mesh
        FenicsxAdapter().write_input(project, study, mesh, work / "case")
        return json.loads((work / "case" / "case.json").read_text(encoding="utf-8"))

    case = rubber(1e-9)
    assert case["large"] == {"mixed": False, "increments": 10}
    assert case["materials"][0]["hyperelastic"] == {"c10": 4e5, "c01": 0.0, "d1": 1e-9}
    assert rubber(0.0)["large"]["mixed"] is True
    with pytest.raises(InputError, match="quadratic tetrahedra"):
        rubber(0.0, order=1)


def test_finite_strain_refuses_what_it_does_not_write(tmp_path):
    fixed = Feature(type="fixed", selection="Bar/Root")
    large = {"geometric_nonlinearity": True}
    with pytest.raises(InputError, match="static 3D steps"):
        _case(tmp_path / "a", [fixed], SolveStep(type="modal", settings=large))
    spring = Feature(type="elastic_support", selection="Bar/Tip",
                     values={"kn": Quantity(value=1e6, unit="N/m^3")})  # fmt: skip
    with pytest.raises(InputError, match="doesn't take elastic_support"):
        _case(tmp_path / "b", [fixed, spring], SolveStep(type="stationary", settings=large))
    with pytest.raises(InputError, match="remove the increments") as info:  # linear: void
        _case(tmp_path / "c", [fixed], SolveStep(type="stationary", settings={"increments": 5}))
    assert info.value.code == "unsupported"


def test_finite_strain_results_are_a_step_per_increment(tmp_path):
    large = SolveStep(type="stationary", settings={"geometric_nonlinearity": True})
    script, mesh = _case(tmp_path, [Feature(type="fixed", selection="Bar/Root")], large)
    work, n = script.parent, len(mesh.node_ids)
    series = np.stack([mesh.coords * t for t in (0.5, 1.0)])
    np.savez(work / "results.npz", coords=mesh.coords, large_times=np.array([0.5, 1.0]),
             displacement_series=series, stress_series=np.ones((2, n, 6)),
             reaction_series=series * 3, displacement=series[-1])  # fmt: skip
    steps = read_results(work).steps
    assert [s.value for s in steps] == [0.5, 1.0]
    last = steps[-1].fields
    assert set(last) == {"displacement", "stress", "reaction_force"}
    reaction = last["reaction_force"]
    assert np.allclose(reaction.values, 3 * mesh.node_coords(reaction.ids))


def test_finite_strain_takes_what_study_py_writes():
    """case.LARGE_FEATURES is what study.solve_solid_large has a branch for."""
    import re

    from puzzle.adapters.fenicsx import case

    source = case.SCRIPT.read_text(encoding="utf-8")
    body = source[source.index("def solve_solid_large(") : source.index("def _dofs_of(")]
    named = set(re.findall(r'f\["type"\] == "(\w+)"', body))
    for group in re.findall(r'f\["type"\] in \(([^)]*)\)', body):
        named |= set(re.findall(r'"(\w+)"', group))
    assert named == case.LARGE_FEATURES
    assert "else:  # case.LARGE_FEATURES" in body
