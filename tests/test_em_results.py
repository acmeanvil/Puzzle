"""Modes and matrices (ADR 0111): `post.em_results` read back from a stored run, as the
Modes and matrices panel and MCP `em_results` read them."""

from datetime import UTC, datetime

import numpy as np

from puzzle.mesh.mesh import CellBlock, Group, Mesh
from puzzle.post.em_results import matrices, modes, summary
from puzzle.results.model import Field, Results, StepResult
from puzzle.results.store import ResultStore


def _mesh() -> Mesh:
    ids = np.arange(1, 5, dtype=np.int64)
    mesh = Mesh(node_ids=ids, coords=np.array([[0.0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1]]))
    mesh.blocks = [CellBlock("tet4", 3, (3, 1), np.array([1]), np.array([[1, 2, 3, 4]]))]
    mesh.groups = {"Body": Group("Body", 3, [(3, 1)], ids)}
    return mesh


def _stored(tmp_path, results: Results) -> Results:
    store = ResultStore(tmp_path / "results")
    run = store.write_run(run_key="k", study_id="s", study_name="S", solver=results.solver,
                          runtime="native", mesh=_mesh(), results=results,
                          started_at=datetime(2026, 12, 4, tzinfo=UTC), duration_s=1.0)  # fmt: skip
    return store.read_results(run)


def _global(name, components, values) -> Field:
    return Field(name, "global", components, np.array([0]), np.array([values], float))


def test_modes_give_frequency_and_quality_factor(tmp_path):
    found = [(2.4e9, 17208.3), (3.35e9, 12000.0)]
    steps = [StepResult(1, "modal", f, mode=k,
                        fields={"quality_factor": _global("quality_factor", [""], [q])})
             for k, (f, q) in enumerate(found, start=1)]  # fmt: skip
    got = modes(_stored(tmp_path, Results("palace", steps)))
    assert got == [
        {"mode": 1, "frequency_hz": 2.4e9, "quality_factor": 17208.3},
        {"mode": 2, "frequency_hz": 3.35e9, "quality_factor": 12000.0},
    ]


def test_a_structural_mode_has_no_quality_factor():
    results = Results("calculix", [StepResult(1, "modal", 123.4, mode=1)])
    assert modes(results) == [{"mode": 1, "frequency_hz": 123.4, "quality_factor": None}]


def test_the_capacitance_matrix_comes_back_by_terminal(tmp_path):
    c = [[5.0e-12, -1.0e-12], [-1.0e-12, 4.0e-12]]
    field = _global("capacitance", ["1-1", "1-2", "2-1", "2-2"], [x for row in c for x in row])
    step = StepResult(1, "stationary", 1.0, fields={"capacitance": field})
    results = _stored(tmp_path, Results("palace", [step]))
    assert matrices(results) == {"capacitance": {"unit": "F", "rows": c}}
    assert summary(results)["modes"] == []
