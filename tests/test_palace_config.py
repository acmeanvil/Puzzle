"""Palace's input (ADR 0111 step 5): a wave port's voltage path across its face, from
the face's triangles, without running Palace."""

import math

import numpy as np
import pytest

from puzzle.adapters.common import InputError
from puzzle.adapters.palace.config import voltage_path
from puzzle.mesh.mesh import CellBlock, Group, Mesh


def _face(points: np.ndarray, triangles: np.ndarray) -> Mesh:
    """A mesh holding one face selection "Port" of the given triangles."""
    ids = np.arange(1, len(points) + 1, dtype=np.int64)
    mesh = Mesh(node_ids=ids, coords=np.asarray(points, float))
    mesh.blocks = [CellBlock("tri3", 2, (2, 1), np.arange(1, len(triangles) + 1),
                             np.asarray(triangles) + 1)]  # fmt: skip
    mesh.groups = {"Port": Group("Port", 2, [(2, 1)], ids)}
    return mesh


def _rectangle(a: float, b: float, z: float = 0.0) -> Mesh:
    pts = [[0, 0, z], [a, 0, z], [a, b, z], [0, b, z]]
    return _face(np.array(pts, float), np.array([[0, 1, 2], [0, 2, 3]]))


def _annulus(inner: float, outer: float, n: int = 64) -> Mesh:
    t = np.linspace(0, 2 * np.pi, n, endpoint=False)
    ring = [np.column_stack([r * np.cos(t), r * np.sin(t), np.zeros(n)]) for r in (inner, outer)]
    tris = []
    for k in range(n):
        m = (k + 1) % n
        tris += [[k, m, n + k], [m, n + m, n + k]]
    return _face(np.vstack(ring), np.array(tris))


def test_a_rectangle_is_crossed_through_its_centre():
    path = voltage_path(_rectangle(0.02286, 0.01016), "Port", np.array([0.0, 1.0, 0.0]))
    assert np.array(path) == pytest.approx(np.array([[0.01143, 0, 0], [0.01143, 0.01016, 0]]))


def test_the_direction_sets_which_end_the_path_starts():
    path = voltage_path(_rectangle(0.02, 0.01), "Port", np.array([0.0, -2.0, 0.0]))
    assert path[0][1] == pytest.approx(0.01) and path[1][1] == pytest.approx(0.0)


def test_a_direction_out_of_the_face_is_turned_into_it():
    path = voltage_path(_rectangle(0.02, 0.01), "Port", np.array([0.0, 1.0, 1.0]))
    assert np.array(path) == pytest.approx(np.array([[0.01, 0.0, 0.0], [0.01, 0.01, 0.0]]))


def test_a_coax_runs_from_the_inner_conductor_to_the_outer():
    # the centroid lies in the hole: the path is the first stretch beyond it
    path = voltage_path(_annulus(0.001, 0.0035), "Port", np.array([1.0, 0.0, 0.0]))
    start, end = np.array(path)
    assert start == pytest.approx([0.001, 0.0, 0.0], abs=1e-9)
    assert end == pytest.approx([0.0035, 0.0, 0.0], abs=1e-9)
    # off an axis the polygon's flats cut it a little short of the circles
    tilted = np.array(voltage_path(_annulus(0.001, 0.0035), "Port",
                                   np.array([math.cos(0.3), math.sin(0.3), 0.0])))  # fmt: skip
    radii = np.linalg.norm(tilted, axis=1)
    assert radii == pytest.approx([0.001, 0.0035], rel=2e-3)


def test_a_direction_along_the_normal_is_refused():
    with pytest.raises(InputError, match="along the face's normal"):
        voltage_path(_rectangle(0.02, 0.01), "Port", np.array([0.0, 0.0, 1.0]))


def test_a_target_index_is_written_as_palaces_target():
    from puzzle.adapters.palace.config import wave_port
    from puzzle.model.schema import Feature, Project, Quantity

    def entry(**values):
        f = Feature(type="wave_port", selection="Port",
                    values={k: Quantity(value=v) for k, v in values.items()})  # fmt: skip
        return wave_port(Project(name="p"), f, 1, [3], _rectangle(0.02, 0.01))["entry"]

    assert "Target" not in entry(mode=1.0, target_index=0.0)  # Palace's own
    assert entry(mode=2.0, target_index=0.5) == {
        "Index": 1, "Attributes": [3], "Mode": 2, "Target": 0.5}  # fmt: skip
    with pytest.raises(InputError, match="effective index"):
        entry(target_index=-1.0)


def test_an_adaptive_sweep_is_written_only_when_asked():
    from puzzle.adapters.palace.config import adaptive

    assert adaptive({"adaptive_tolerance": 0.0, "adaptive_samples": 20}, 41) == {}
    assert adaptive({"adaptive_tolerance": 1e-6, "adaptive_samples": 30}, 41) == {
        "AdaptiveTol": 1e-6, "AdaptiveMaxSamples": 30}  # fmt: skip
    with pytest.raises(InputError, match="two frequencies"):
        adaptive({"adaptive_tolerance": 1e-6}, 1)


def test_an_adaptive_sweeps_samples_are_read_from_the_log():
    from puzzle.adapters.palace.output import adaptive_summary

    log = "\n".join([
        "Greedy iteration 11 (n = 24): error = 1.161e-07, memory = 2/2 (certified)",
        "Adaptive sampling converged with 13 frequency samples:",
        ' Sampled frequencies (GHz): 8.000e+00, 1.200e+01',
        'Adaptive sampling reached "AdaptiveMaxSamples" = 4 before converging to '
        '"AdaptiveTol" = 1.0e-06',
        "Adaptive sampling stopped with 4 frequency samples:",
    ])  # fmt: skip
    assert adaptive_summary(log) == ([13, 4], [True, False])


def test_an_adaptive_sweep_short_of_its_tolerance_is_warned():
    from puzzle import waves
    from puzzle.model.schema import Study
    from puzzle.results.model import Field, Results, StepResult

    def run(met):
        one = np.array([0])
        fields = {"adaptive_samples": Field("adaptive_samples", "global", ["1", "2"], one,
                                            np.array([[13.0, 4.0]])),
                  "adaptive_converged": Field("adaptive_converged", "global", ["1", "2"],
                                              one, np.array([met]))}  # fmt: skip
        return Results("palace", [StepResult(1, "frequency_domain", 8e9, fields=fields)])

    import uuid

    study = Study(name="s", component=uuid.uuid4(), solver="palace")
    assert waves.sweep_warnings(study, run([1.0, 1.0])) == []
    (w,) = waves.sweep_warnings(study, run([1.0, 0.0]))
    assert w.code == "adaptive_sweep" and "port 2 (4 solves)" in w.message


def test_a_bent_face_is_refused():
    pts = np.array([[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0.5]], float)
    with pytest.raises(InputError, match="flat"):
        voltage_path(_face(pts, np.array([[0, 1, 2], [0, 2, 3]])), "Port",
                     np.array([1.0, 0.0, 0.0]))  # fmt: skip
