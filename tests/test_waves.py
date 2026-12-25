"""The mesh against the wavelength (ADR 0111): `puzzle.waves` before meshing, at a
solve's start and after an eigenmode solve, the Advisor's step and its fix."""

import numpy as np
import pytest

from puzzle import waves
from puzzle.advisor import advise
from puzzle.mesh.mesh import CellBlock, Group, Mesh
from puzzle.model import (
    Component,
    Geometry,
    Material,
    MaterialAssignment,
    MeshRecipe,
    PartInstance,
    Physics,
    Project,
    Quantity,
    SolveStep,
    Study,
)
from puzzle.model.schema import SizeControl
from puzzle.results.model import Results, StepResult

C0 = 299792458.0


def _project(size_mm: float, step: SolveStep, order=None, controls=()):
    p = Project(name="waves")
    air = p.add(Material(name="Air", properties={"relative_permittivity": Quantity(value=1.0)}))
    glass = p.add(Material(name="Glass", properties={
        "relative_permittivity": Quantity(value=4.0)}))  # fmt: skip
    recipe = p.add(MeshRecipe(name="Tets", global_size=Quantity(value=size_mm, unit="mm"),
                              controls=list(controls)))  # fmt: skip
    geo = p.add(Geometry(name="Guide", source="guide.step"))  # never read here
    comp = p.add(Component(
        name="Guide", mesh=recipe.id, parts=[PartInstance(name="Guide", geometry=geo.id)],
        materials=[MaterialAssignment(material=air.id, selection="Guide/Air"),
                   MaterialAssignment(material=glass.id, selection="Guide/Glass")],
        physics=[Physics(type="electromagnetic_waves")]))  # fmt: skip
    settings = {} if order is None else {"palace": {"order": order}}
    study = p.add(Study(name="Sweep", component=comp.id, solver="palace", steps=[step],
                        solver_settings=settings))  # fmt: skip
    return p, comp, study


def _sweep(top: float = 10e9) -> SolveStep:
    return SolveStep(type="frequency_domain", settings={"frequencies": f"1e9, {top:g}"})


def test_the_top_frequency_of_a_sweep_and_a_pulse():
    _, _, study = _project(5, _sweep(12e9))
    assert waves.frequency(study) == pytest.approx(12e9)
    pulse = SolveStep(type="transient", settings={
        "time_step": 1e-12, "end_time": 1e-9, "excitation": "modulated_gaussian",
        "excitation_frequency": 5e9, "excitation_width": 1e-10})  # fmt: skip
    _, _, study = _project(5, pulse)
    # the carrier plus 3 / (2 pi tau), where the Gaussian is down to about 1 %
    assert waves.frequency(study) == pytest.approx(5e9 + 3 / (2 * np.pi * 1e-10))
    _, _, study = _project(5, SolveStep(type="modal", settings={"modes": 4}))
    assert waves.frequency(study) == 0.0  # known only once solved


def test_each_body_needs_its_own_wavelength_over_the_order():
    # 10 GHz: air's wavelength 30 mm, glass's (eps_r 4) 15 mm; order 2 needs 4 per wavelength
    p, _, study = _project(5, _sweep())
    need = waves.sizes(p, study)
    assert need["Guide/Air"] == pytest.approx(C0 / 10e9 / 4)
    assert need["Guide/Glass"] == pytest.approx(C0 / 10e9 / 2 / 4)
    p, _, study = _project(5, _sweep(), order=3)
    assert waves.sizes(p, study)["Guide/Glass"] == pytest.approx(C0 / 10e9 / 2 / 2)
    p, _, study = _project(5, _sweep(), order=1)
    assert waves.sizes(p, study)["Guide/Air"] == pytest.approx(C0 / 10e9 / 40)


def test_a_coarse_recipe_is_warned_and_the_advisor_offers_the_fix():
    p, comp, study = _project(5, _sweep())  # 5 mm: fine for air (7.5), not glass (3.7)
    (w,) = waves.warnings(p)
    assert w.code == "wavelength" and w.object == "Sweep" and "Guide/Glass" in w.message
    found = {a.step: a for a in advise(p, component=comp, study=study)}
    assert found["wavelength"].action == f"wavelength:{study.id}"
    (edit,) = waves.size_commands(p, study)
    (op,) = edit.ops
    assert op.op == "append" and op.value["selection"] == "Guide/Glass"
    assert op.value["size"] == {"value": 3.75, "unit": "mm"}
    p, _, study = _project(3, _sweep())
    assert waves.warnings(p) == [] and waves.size_commands(p, study) == []


def test_a_size_control_already_on_the_body_is_tightened_not_doubled():
    control = SizeControl(selection="Guide/Glass", size=Quantity(value=6.0, unit="mm"))
    p, _, study = _project(3, _sweep(), controls=[control])
    (edit,) = waves.size_commands(p, study)
    (op,) = edit.ops
    assert op.op == "set" and op.path == "controls.0.size"
    assert op.value["value"] == pytest.approx(3.75)


def _cubes(edge: float) -> Mesh:
    """Two single-tet bodies, Air and Glass, each of edges about `edge`."""
    corner = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1]], float) * edge
    coords = np.vstack([corner, corner + [2 * edge, 0, 0]])
    mesh = Mesh(node_ids=np.arange(1, 9, dtype=np.int64), coords=coords)
    mesh.blocks = [
        CellBlock("tet4", 3, (3, 1), np.array([1]), np.array([[1, 2, 3, 4]])),
        CellBlock("tet4", 3, (3, 2), np.array([2]), np.array([[5, 6, 7, 8]])),
    ]
    mesh.groups = {
        "Guide/Air": Group("Guide/Air", 3, [(3, 1)], np.arange(1, 5)),
        "Guide/Glass": Group("Guide/Glass", 3, [(3, 2)], np.arange(5, 9)),
    }
    return mesh  # fmt: skip


def test_the_elements_meshed_are_checked_at_a_solve_start():
    p, _, study = _project(5, _sweep())
    found = waves.mesh_warnings(p, study, _cubes(0.005))  # median edge 5 mm
    assert [w.message.split(":")[0] for w in found] == ["Guide/Glass"]
    assert "under the 4 needed" in found[0].message
    assert waves.mesh_warnings(p, study, _cubes(0.003)) == []


def test_a_floquet_port_is_warned_of_palaces_mesh_fault():
    """Palace issue 1368: some meshes of a periodic cell give a Floquet port a wrong S
    with nothing to show it, so a study with one is told to check a second mesh."""
    from puzzle.model import Feature

    p, comp, study = _project(3, _sweep())
    assert waves.floquet_warnings(p, study) == []
    comp.physics[0].features.append(Feature(type="floquet_port", selection="Guide/Top"))
    found = waves.floquet_warnings(p, study)
    assert [w.code for w in found] == ["floquet_mesh"]
    assert "issue 1368" in found[0].message
    assert [w.code for w in waves.mesh_warnings(p, study, _cubes(0.003))] == ["floquet_mesh"]


def test_an_eigenmode_study_is_checked_against_its_highest_mode():
    p, _, study = _project(5, SolveStep(type="modal", settings={"modes": 2}))
    low = Results("palace", [StepResult(1, "modal", 2e9, mode=1),
                             StepResult(1, "modal", 3e9, mode=2)])  # fmt: skip
    assert waves.mode_warnings(p, study, _cubes(0.005), low) == []
    high = Results("palace", [StepResult(1, "modal", 2e9, mode=1),
                              StepResult(1, "modal", 12e9, mode=2)])  # fmt: skip
    found = waves.mode_warnings(p, study, _cubes(0.005), high)
    assert {w.message.split(":")[0] for w in found} == {"Guide/Glass"}
    assert "the highest mode found" in found[0].message
