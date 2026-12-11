"""Cardinal's adapter (ADR 0112 step 6): the run it writes, what it refuses, and how its
results come back on Puzzle's elements. The run itself: tests/integration/test_cardinal.py."""

from __future__ import annotations

import json

import numpy as np
import pytest
from conftest_geometry import bar_project, write_bar_step
from test_openmc_adapter import library  # noqa: F401 - the stand-in library fixture

from puzzle.adapters.cardinal import CardinalAdapter, output
from puzzle.adapters.common import InputError
from puzzle.geometry import import_step
from puzzle.mesh.generate import generate_mesh
from puzzle.model import Feature, Geometry, NamedSelection, Physics, Quantity, SolveStep, Study
from puzzle.model.schema import NuclearDataChoice
from puzzle.results.model import Field, Results, StepResult


def _bar(tmp_path, feedback=True, step=None):
    step_file = write_bar_step(tmp_path / "bar.step")
    model = import_step(step_file)
    corner = next(p.name for p in model.of_dim(0) if all(abs(c) < 1e-9 for c in p.bbox[:3]))
    source = Feature(
        type="point_source",
        selection="Bar/Corner",
        values={
            "spectrum": Quantity(value=0, unit="dimensionless"),
            "E": Quantity(value=14.1, unit="MeV"),
            "strength": Quantity(value=1e16, unit="1/s"),
        },
    )
    held = Feature(type="temperature", selection="Bar/Root",
                   values={"T": Quantity(value=300.0, unit="K")})  # fmt: skip
    project, comp = bar_project(step_file, [
        Physics(type="radiation_transport", features=[source]),
        Physics(type="heat_transfer", features=[held],
                settings={"temperature_dependent_materials": False})], mesh_size_mm=5)  # fmt: skip
    project.get(comp.parts[0].geometry, Geometry).selections.append(
        NamedSelection(name="Corner", entity="vertex", members=[corner]))  # fmt: skip
    comp.couplings = ["neutronics_feedback"]
    study = project.add(Study(
        name="Both", component=comp.id, solver="cardinal",
        steps=[step or SolveStep(type="stationary")],
        nuclear_data=NuclearDataChoice(library="fendl-3.2c"),
        solver_settings={"cardinal": {"temperature_feedback": feedback, "iterations": 3,
                                      "relaxation": 0.5}}))  # fmt: skip
    return project, comp, study


def _write(tmp_path, project, comp, study, monkeypatch):
    from puzzle.mesh import dagmc

    built = []
    monkeypatch.setattr(dagmc, "build_h5m", lambda folder, materials, **kw: built.append(
        (materials, kw)) or {})  # fmt: skip
    mesh = generate_mesh(project, comp.id, tmp_path, tmp_path / "mesh").mesh
    adapter = CardinalAdapter()
    adapter.assembly = tmp_path / "assembly"
    generate_mesh(project, comp.id, tmp_path, adapter.assembly, assembly_to=adapter.assembly)
    return adapter.write_input(project, study, mesh, tmp_path / "run"), built


def test_a_run_couples_openmc_to_the_heat(tmp_path, library, monkeypatch):  # noqa: F811
    project, comp, study = _bar(tmp_path)
    assert CardinalAdapter().check(project, study) == []
    run, built = _write(tmp_path, project, comp, study, monkeypatch)
    folder = run.parent
    assert len(built) == 1 and "void" not in built[0][0].values()
    main = (folder / "main.i").read_text(encoding="utf-8")
    assert "\r" not in main and "\r" not in run.read_text(encoding="utf-8")
    for words in ("type = OpenMCCellAverageProblem", "scaling = 100.0", "cell_level = 1",
                  "source_strength = 1e+16", "initial_properties = xml", "num_steps = 3",
                  "relaxation_factor = 0.5", "type = FullSolveMultiApp", "input_files = job.i",
                  "Kernels/nuclear_heating/type=CoupledForce", "Outputs/file_base=job_out",
                  "[temperature_from_heat]", "allow_renumbering = true"):  # fmt: skip
        assert words in main, words
    assert (folder / "job.i").is_file() and (folder / "spec.json").is_file()
    assert "openmc_job.py spec.json --xml" in run.read_text(encoding="utf-8")
    assert "cardinal-opt -i main.i" in run.read_text(encoding="utf-8")


def test_without_feedback_it_is_one_pass_one_way(tmp_path, library, monkeypatch):  # noqa: F811
    project, comp, study = _bar(tmp_path, feedback=False)
    run, _ = _write(tmp_path, project, comp, study, monkeypatch)
    main = (run.parent / "main.i").read_text(encoding="utf-8")
    assert "num_steps = 1" in main and "temperature_from_heat" not in main


def test_what_it_refuses(tmp_path, library, monkeypatch):  # noqa: F811
    project, comp, study = _bar(tmp_path)
    comp.couplings = []
    assert any("neutronics feedback coupling" in p for p in CardinalAdapter().check(project, study))
    comp.couplings = ["neutronics_feedback"]
    study.steps = [SolveStep(type="eigenvalue")]
    with pytest.raises(InputError, match="power above zero"):
        _write(tmp_path, project, comp, study, monkeypatch)


def test_the_structure_is_solved_with_the_heat(tmp_path, library, monkeypatch):  # noqa: F811
    project, comp, study = _bar(tmp_path)
    comp.physics.append(Physics(type="solid_mechanics", features=[
        Feature(type="fixed", selection="Bar/Root")],
        settings={"temperature_dependent_materials": False}))  # fmt: skip
    assert any("thermal expansion" in p for p in CardinalAdapter().check(project, study))
    comp.couplings = ["neutronics_feedback", "thermal_expansion"]
    assert CardinalAdapter().check(project, study) == []
    run, _ = _write(tmp_path, project, comp, study, monkeypatch)
    job = (run.parent / "job.i").read_text(encoding="utf-8")
    assert "[temperature]" in job and "disp_x" in job and "eigenstrain" in job.lower()
    record = json.loads((run.parent / "cardinal.json").read_text(encoding="utf-8"))
    assert record["sub"] == ["heat_transfer", "solid_mechanics"]


def test_results_put_the_heating_on_puzzles_elements(tmp_path, monkeypatch):
    from puzzle.adapters.moose import output as moose_output

    (tmp_path / "cardinal.json").write_text(json.dumps({"eigenvalue": True}), encoding="utf-8")
    (tmp_path / "main_out.csv").write_text(
        "time,heating,k,k_std_dev,max_cell_temperature,tally_rel_error\n"
        "0,0,0,0,0,0\n1,10,1.1,0.002,400,0.1\n2,10,1.05,0.001,420,0.1\n",
        encoding="utf-8",
    )
    np.savez(tmp_path / "elements.npz", ids=np.array([7, 9]),
             centroids=np.array([[0.1, 0, 0], [0.2, 0, 0]]))  # fmt: skip
    (tmp_path / "main_out_elements_0002.csv").write_text(
        "cell_temperature,heat_source,heat_source_std_dev,id,x,y,z\n"
        "420,5e6,5e5,0,0.2,0,0\n410,0,0,1,0.1,0,0\n",
        encoding="utf-8",
    )
    t = Field("temperature", "node", [""], np.array([1]), np.array([[400.0]]))
    monkeypatch.setattr(
        moose_output,
        "read",
        lambda folder: Results(
            "moose", [StepResult(1, "stationary", 0.0, fields={"temperature": t})]
        ),
    )
    res = output.read(tmp_path)
    f = res.steps[-1].fields
    q = f["nuclear_heating"]
    assert dict(zip(q.ids.tolist(), q.values[:, 0], strict=True)) == {9: 5e6, 7: 0.0}
    rel = dict(zip(q.ids.tolist(), f["nuclear_heating_rel_error"].values[:, 0], strict=True))
    assert rel == {9: pytest.approx(0.1), 7: 1.0}  # nothing scored: no estimate
    assert f["k_eff"].values[0, 0] == 1.05 and f["k_eff_std_dev"].values[0, 0] == 0.001
    assert "temperature" in f and res.solver == "cardinal"
    record = json.loads((tmp_path / "cardinal.json").read_text(encoding="utf-8"))
    assert [r["k"] for r in record["by_pass"]] == [1.1, 1.05]
