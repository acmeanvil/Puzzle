"""Palace's input (ADR 0111 step 5): a wave port's voltage path across its face, from
the face's triangles, without running Palace."""

import math
import uuid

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


def test_an_equivalent_circuit_needs_the_adaptive_sweep():
    from puzzle.adapters.palace.config import adaptive

    on = {"adaptive_tolerance": 1e-6, "adaptive_samples": 20, "circuit_synthesis": True}
    assert adaptive(on, 41)["AdaptiveCircuitSynthesis"] is True
    with pytest.raises(InputError, match="adaptive sweep tolerance above 0"):
        adaptive(on | {"adaptive_tolerance": 0.0}, 41)


def _rom(path, names, matrix):
    rows = [",".join(f"{n:>20}" for n in names)]
    rows += [",".join(f"{v:+.17e}" for v in row) for row in matrix]
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")


def test_the_circuit_is_read_with_its_ports_first_and_their_loads_out(tmp_path):
    """Palace's R⁻¹ holds each port's resistor (its `rom-portload-*`); the circuit kept
    is the structure alone, ports first in their numbering, `p<k>` and `n<k>`."""
    from puzzle.adapters.palace.output import circuit_fields

    names = ["port_2_re", "sample_e1_s0_re", "port_1_re"]
    c = np.diag([1.0, 2.0, 3.0])
    _rom(tmp_path / "rom-C-re.csv", names, c)
    _rom(tmp_path / "rom-Linv-re.csv", names, np.diag([4.0, 5.0, 6.0]))
    _rom(tmp_path / "rom-Rinv-re.csv", names, np.diag([0.02, 0.0, 0.01]))
    _rom(tmp_path / "rom-portload-port_1_re-Rinv-re.csv", names, np.diag([0.0, 0.0, 0.01]))
    _rom(tmp_path / "rom-portload-port_2_re-Rinv-re.csv", names, np.diag([0.02, 0.0, 0.0]))
    log = "Warning!\n3 of 9 synthesized-system eigenvalue estimates have Im{f} < 0, down to"
    fields = circuit_fields(tmp_path, log)
    cap = fields["circuit_capacitance"]
    assert cap.components[:3] == ["p1-p1", "p1-p2", "p1-n1"]
    assert list(cap.values[0]) == [3, 0, 0, 0, 1, 0, 0, 0, 2]  # port 1, port 2, internal
    assert not fields["circuit_conductance"].values.any()  # the loads taken out
    assert fields["circuit_growing"].values[0, 0] == 3


def test_an_equivalent_circuit_with_wave_ports_is_refused():
    from puzzle.adapters.palace.config import _ports_solve
    from puzzle.model.schema import SolveStep

    step = SolveStep(type="frequency_domain", settings={"frequencies": "8e9, 9e9"})
    port = {"selection": "Port", "kind": "wave", "R": None, "excited": True,
            "entry": {"Index": 1, "Attributes": [3], "Excitation": 1}}  # fmt: skip
    on = {"adaptive_tolerance": 1e-6, "adaptive_samples": 20, "circuit_synthesis": True}
    with pytest.raises(InputError, match="lumped ports only"):
        _ports_solve("Driven", step, [port], {}, on)
    assert (
        "AdaptiveCircuitSynthesis"
        not in _ports_solve("Driven", step, [port], {}, on | {"circuit_synthesis": False})["Driven"]
    )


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


def _cell(theta=0.0, phi=0.0, excited=True, pairs=2):
    """A 10 mm unit cell's mesh (two tets' worth is enough: faces and bodies), its
    component and a Floquet port on its z = 0 face."""
    from puzzle.mesh.mesh import CellBlock, Group
    from puzzle.model.schema import (
        Component,
        Feature,
        LinearPeriodicity,
        Material,
        MaterialAssignment,
        PartInstance,
        Physics,
        Project,
        Quantity,
    )

    a = 0.01
    pts = np.array([[0, 0, 0], [a, 0, 0], [a, a, 0], [0, a, 0], [0, 0, a]], float)
    ids = np.arange(1, 6)
    mesh = Mesh(node_ids=ids, coords=pts)
    mesh.blocks = [CellBlock("tri3", 2, (2, 1), np.array([1, 2]), np.array([[1, 2, 3], [1, 3, 4]])),
                   CellBlock("tet4", 3, (3, 1), np.array([3, 4]),
                             np.array([[1, 2, 3, 5], [1, 3, 4, 5]]))]  # fmt: skip
    mesh.groups = {"C/Port": Group("C/Port", 2, [(2, 1)], np.array([1, 2, 3, 4])),
                   "C/Air": Group("C/Air", 3, [(3, 1)], ids)}  # fmt: skip
    p = Project(name="p")
    air = p.add(Material(name="Glass", properties={
        "relative_permittivity": Quantity(value=2.25)}))  # fmt: skip
    port = Feature(type="floquet_port", selection="C/Port", values={
        "excited": Quantity(value=float(excited)), "theta": Quantity(value=theta, unit="deg"),
        "phi": Quantity(value=phi, unit="deg")})  # fmt: skip
    cell = [
        LinearPeriodicity(source="C/x0", target="C/x1", translation=(a, 0, 0)),
        LinearPeriodicity(source="C/y0", target="C/y1", translation=(0, a, 0)),
    ][:pairs]
    comp = Component(name="C", parts=[PartInstance(name="C", geometry=uuid.uuid4())],
                     mesh=uuid.uuid4(),
                     materials=[MaterialAssignment(material=air.id,
                                                             selection="C/Air")],
                     periodic=cell or None,
                     physics=[Physics(type="electromagnetic_waves", features=[port])])  # fmt: skip
    return p, comp, mesh, port


def test_a_floquet_incidence_is_the_wave_vector_along_the_face():
    """k_t = k n sin(theta) (cos(phi) u + sin(phi) v): u the first pair's direction, v =
    n × u with n into the cell (+z here), k in the medium the port faces (n = 1.5)."""
    from puzzle.adapters.palace.config import floquet_wave_vector

    p, comp, mesh, port = _cell(theta=30.0, phi=90.0)
    got = floquet_wave_vector(p, comp, mesh, [port], 6e9)
    k = 2 * math.pi * 6e9 / 299792458.0 * 1.5
    assert got["FloquetReferenceFrequency"] == pytest.approx(6.0)
    assert got["FloquetWaveVector"] == pytest.approx([0.0, k * 0.5, 0.0], abs=1e-9 * k)


def test_normal_incidence_is_written_a_hair_off_the_normal():
    """Palace's TE at k_t = 0 comes from round-off in each port's normal; a tilt of 1e-7
    rad along phi keeps its k_t × n everywhere."""
    from puzzle.adapters.palace.config import NORMAL_TILT, floquet_wave_vector

    p, comp, mesh, port = _cell()
    kt = floquet_wave_vector(p, comp, mesh, [port], 6e9)["FloquetWaveVector"]
    k = 2 * math.pi * 6e9 / 299792458.0 * 1.5
    assert kt == pytest.approx([k * NORMAL_TILT, 0.0, 0.0], rel=1e-6)


def test_a_floquet_port_needs_a_cell_and_an_excited_angle():
    from puzzle.adapters.palace.config import floquet_wave_vector

    p, comp, mesh, port = _cell(pairs=1)
    with pytest.raises(InputError, match="two periodic pairs"):
        floquet_wave_vector(p, comp, mesh, [port], 6e9)
    p, comp, mesh, port = _cell(theta=10.0, excited=False)
    with pytest.raises(InputError, match="must be excited"):
        floquet_wave_vector(p, comp, mesh, [port], 6e9)
    p, comp, mesh, port = _cell(theta=90.0)
    with pytest.raises(InputError, match="below 90"):
        floquet_wave_vector(p, comp, mesh, [port], 6e9)


def test_a_floquet_ports_entry_names_its_polarization():
    from puzzle.adapters.palace.config import floquet_port
    from puzzle.model.schema import Feature, Quantity

    def entry(**values):
        f = Feature(type="floquet_port", selection="P",
                    values={k: Quantity(value=v) for k, v in values.items()})  # fmt: skip
        return floquet_port(f, 2, [7])

    assert entry(excited=1.0, polarization=2.0, max_order=1.0)["entry"] == {
        "Index": 2, "Attributes": [7], "IncidentPolarization": "TM", "MaxOrder": 1,
        "Excitation": 2}  # fmt: skip
    assert entry()["entry"]["IncidentPolarization"] == "TE"
    with pytest.raises(InputError, match="polarization is 1"):
        entry(polarization=5.0)


def test_floquet_s_is_read_by_order_and_the_specular_one_as_plain_s(tmp_path):
    """Palace's `port-floquet-S.csv`: nan for an order that doesn't propagate (kept
    where it does somewhere in the sweep, 0 elsewhere); the specular order in the
    excited port's polarization is also the plain S."""
    from puzzle.adapters.palace.output import floquet_fields

    names = ["f (GHz)"]
    for i in (1, 2):
        for order in ("0;0", "-1;0"):
            for pol in ("TE", "TM"):
                s = f"S[P{i}({order}){pol}][1]"
                names += [f"|{s}| (dB)", f"arg({s}) (deg.)"]
    rows = [
        [5.0]
        + [-6.0, 10.0, -80.0, 0.0, float("nan"), float("nan"), float("nan"), float("nan")] * 2,
        [9.0] + [-6.0, 10.0, -80.0, 0.0, -20.0, 5.0, float("nan"), float("nan")] * 2,
    ]
    out = tmp_path / "postpro"
    out.mkdir()
    (out / "port-floquet-S.csv").write_text(
        "\n".join(",".join(str(v) for v in r) for r in [names] + rows), encoding="utf-8"
    )
    case = {"ports": [{"kind": "floquet", "polarization": "TE"},
                      {"kind": "floquet", "polarization": "TE"}]}  # fmt: skip
    first, second = floquet_fields(out, case)
    f = first["floquet_s_parameters"]
    assert f.components == ["1(-1,0)TE-1", "1(0,0)TE-1", "1(0,0)TM-1", "2(-1,0)TE-1",
                            "2(0,0)TE-1", "2(0,0)TM-1"]  # fmt: skip
    assert f.values[0, 0] == 0.0 and second["floquet_s_parameters"].values[0, 0] == 0.1
    assert first["_plain"][(2, 1)] == (pytest.approx(10 ** (-6 / 20)), 10.0)


def test_two_periodic_pairs_are_for_waves_only():
    from puzzle.adapters.palace import PalaceAdapter
    from puzzle.cyclic import check
    from puzzle.model.schema import LinearPeriodicity, Physics, SolveStep, Study

    caps = PalaceAdapter.capabilities
    _, comp, _, _ = _cell()
    study = Study(name="s", component=uuid.uuid4(), solver="palace",
                  steps=[SolveStep(type="frequency_domain")])  # fmt: skip
    assert check(None, study, comp, caps) == []
    modal = study.model_copy(update={"steps": [SolveStep(type="modal")]})
    assert "frequency-domain step with Floquet ports" in check(None, modal, comp, caps)[0]
    solid = comp.model_copy(update={"physics": [Physics(type="solid_mechanics")]})
    static = study.model_copy(update={"steps": [SolveStep(type="stationary")]})
    assert any("two directions" in p for p in check(None, static, solid, None))
    one = solid.model_copy(update={"periodic": LinearPeriodicity(
        source="a", target="b", translation=(1, 0, 0))})  # fmt: skip
    assert one.periodic_pairs()[0].source == "a"


def test_a_floquet_ports_polarization_is_chosen_by_name():
    from puzzle.gui.choices import choices

    p, comp, _, _ = _cell()
    got = choices(p, comp, "physics.0.features.0.values.polarization")
    assert got[0] == ("TE (s): E parallel to the port's face",
                      {"value": 1.0, "unit": "dimensionless"})  # fmt: skip
    assert [v["value"] for _, v in got] == [1.0, 2.0, 3.0, 4.0]
    assert choices(p, comp, "physics.0.features.0.values.theta") is None
