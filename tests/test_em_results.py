"""Modes and matrices (ADR 0111): `post.em_results` read back from a stored run, as the
Modes and matrices panel and MCP `em_results` read them."""

from datetime import UTC, datetime

import numpy as np
import pytest

from puzzle.errors import PuzzleError
from puzzle.mesh.mesh import CellBlock, Group, Mesh
from puzzle.post.em_results import matrices, modes, s_parameters, summary, touchstone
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


def test_a_port_loading_the_modes_gives_its_own_q(tmp_path):
    fields = {
        "quality_factor": _global("quality_factor", [""], [52.1]),
        "port_quality_factor": _global("port_quality_factor", ["1", "2"], [80.0, 150.0]),
    }
    got = modes(_stored(tmp_path, Results("palace", [StepResult(1, "modal", 2.5e9, mode=1,
                                                                fields=fields)])))  # fmt: skip
    assert got == [{"mode": 1, "frequency_hz": 2.5e9, "quality_factor": 52.1,
                    "port_q": {"1": 80.0, "2": 150.0}}]  # fmt: skip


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


def _sweep(s_by_freq: dict, resistances: list[float], impedances: dict | None = None
           ) -> Results:  # fmt: skip
    """A frequency-domain run as Palace's reader stores it: |S| and phase per pair; the
    lumped ports' resistances (ports 1, 2, ...), wave ports' impedances by port."""
    steps = []
    for f, s in s_by_freq.items():
        pairs = list(s)
        fields = {
            "s_parameters": _global("s_parameters", pairs, [abs(v) for v in s.values()]),
            "s_phase": _global("s_phase", pairs, [np.degrees(np.angle(v)) for v in s.values()]),
        }
        if resistances:
            fields["port_resistance"] = _global(
                "port_resistance", [str(k + 1) for k in range(len(resistances))], resistances
            )
        if impedances:
            fields["port_impedance"] = _global("port_impedance", list(impedances),
                                               list(impedances.values()))  # fmt: skip
        steps.append(StepResult(1, "frequency_domain", f, fields=fields))
    return Results("palace", steps)


def test_s_parameters_come_back_in_db_and_degrees(tmp_path):
    s = {1e9: {"1-1": 0.1 + 0j, "2-1": -0.9j, "1-2": -0.9j, "2-2": 0.1 + 0j}}
    table = s_parameters(_stored(tmp_path, _sweep(s, [50.0, 50.0])))
    assert table["pairs"] == ["1-1", "2-1", "1-2", "2-2"]
    assert table["port_resistance"] == {"1": 50.0, "2": 50.0}
    row = table["rows"][0]
    assert row["frequency_hz"] == 1e9
    assert row["db"]["1-1"] == pytest.approx(-20.0)
    assert row["phase_deg"]["2-1"] == pytest.approx(-90.0)
    assert summary(_sweep(s, [50.0, 50.0]))["s_parameters"]["pairs"] == table["pairs"]


def test_a_two_port_touchstone_file_orders_s11_s21_s12_s22():
    s = {1e9: {"1-1": 0.1 + 0j, "2-1": 0.5j, "1-2": 0.4j, "2-2": 0.2 + 0j},
         2e9: {"1-1": 0.3 + 0j, "2-1": 0.6j, "1-2": 0.6j, "2-2": 0.3 + 0j}}  # fmt: skip
    ports, text = touchstone(_sweep(s, [75.0, 75.0]))
    assert ports == 2
    lines = [x for x in text.splitlines() if not x.startswith("!")]
    assert lines[0] == "# HZ S MA R 75"
    first = [float(x) for x in lines[1].split()]
    assert first[0] == 1e9
    assert first[1::2] == pytest.approx([0.1, 0.5, 0.4, 0.2])
    assert first[2::2] == pytest.approx([0.0, 90.0, 90.0, 0.0])
    assert len(lines) == 3


def test_touchstone_takes_version_2_for_ports_of_different_resistance():
    s = {1e9: {"1-1": 0.1 + 0j, "2-1": 0.5j, "1-2": 0.5j, "2-2": 0.2 + 0j}}
    _, text = touchstone(_sweep(s, [50.0, 75.0]))
    assert "[Version] 2.0" in text and "[Reference] 50 75" in text
    assert "[Two-Port Data Order] 21_12" in text and text.rstrip().endswith("[End]")


def test_touchstone_needs_every_port_excited():
    s = {1e9: {"1-1": 0.1 + 0j, "2-1": 0.5j}}
    with pytest.raises(PuzzleError, match="excite every port"):
        touchstone(_sweep(s, [50.0, 50.0]))


def test_three_ports_write_a_row_of_the_matrix_per_line():
    pairs = [f"{i}-{j}" for i in (1, 2, 3) for j in (1, 2, 3)]
    s = {1e9: {p: 0.1 * (k + 1) + 0j for k, p in enumerate(pairs)}}
    ports, text = touchstone(_sweep(s, [50.0] * 3))
    lines = [x for x in text.splitlines() if not x.startswith(("!", "#"))]
    assert ports == 3 and len(lines) == 3
    assert [float(x) for x in lines[1].split()[::2]] == pytest.approx([0.4, 0.5, 0.6])


def test_wave_ports_are_written_against_their_own_modes():
    s = {8e9: {"1-1": 0.1 + 0j, "2-1": 0.5j, "1-2": 0.5j, "2-2": 0.2 + 0j}}
    table = s_parameters(_sweep(s, [], {"1": 584.0, "2": 584.0}))
    assert table["wave_ports"] == ["1", "2"] and table["port_resistance"] == {}
    assert table["rows"][0]["port_impedance_ohm"] == {"1": 584.0, "2": 584.0}
    ports, text = touchstone(_sweep(s, [], {"1": 584.0, "2": 584.0}))
    assert ports == 2 and "# HZ S MA R 50" in text and "[Version]" not in text
    assert "wave ports 1, 2: S normalised to each port's own mode" in text
    assert "! Port impedance (ohm) 1: 584 2: 584" in text


def _series_lc(l_h: float, c_f: float) -> Results:
    """A one-port circuit as Palace's reader stores it: an inductor from the port p1 to
    an internal node n1, a capacitor from n1 to ground."""
    nodes = ["p1", "n1"]
    comps = [f"{a}-{b}" for a in nodes for b in nodes]
    fields = {
        "circuit_capacitance": _global("circuit_capacitance", comps, [0, 0, 0, c_f]),
        "circuit_inverse_inductance": _global(
            "circuit_inverse_inductance", comps, [1 / l_h, -1 / l_h, -1 / l_h, 1 / l_h]),
        "circuit_conductance": _global("circuit_conductance", comps, [0, 0, 0, 0]),
        "circuit_growing": _global("circuit_growing", [""], [0]),
    }  # fmt: skip
    return Results("palace", [StepResult(1, "frequency_domain", 1e9, fields=fields)])


def test_an_equivalent_circuit_is_reduced_onto_its_ports(tmp_path):
    from puzzle.post.em_results import circuit, circuit_admittance

    l_h, c_f = 2e-9, 3e-12
    circ = circuit(_stored(tmp_path, _series_lc(l_h, c_f)))
    assert circ["nodes"] == ["p1", "n1"] and circ["ports"] == [1] and circ["growing"] == 0
    for f in (1e9, 2.05e9, 5e9):
        w = 2 * np.pi * f
        want = 1 / (1j * w * l_h + 1 / (1j * w * c_f))
        assert circuit_admittance(circ, f)[0, 0] == pytest.approx(want, rel=1e-12)
    assert summary(_series_lc(l_h, c_f))["circuit"] == {
        "ports": [1], "nodes": 2, "elements": 2, "growing_roots": 0,
        "export": "export(format='spice')"}  # fmt: skip


def test_an_equivalent_circuit_is_written_as_a_spice_subcircuit():
    from puzzle.post.em_results import circuit, spice

    count, text = spice(circuit(_series_lc(2e-9, 3e-12)))
    lines = text.splitlines()
    assert count == 2 and ".SUBCKT puzzle_circuit p1" in lines
    assert lines[-1] == ".ENDS puzzle_circuit"
    assert "C1 n1 0 3e-12" in lines  # the diagonal's row sum: to ground
    assert "L2 p1 n1 2e-09" in lines  # -(-1/L) between the nodes, as L


def test_a_lumped_and_a_wave_port_take_version_2():
    s = {8e9: {"1-1": 0.1 + 0j, "2-1": 0.5j, "1-2": 0.5j, "2-2": 0.2 + 0j}}
    _, text = touchstone(_sweep(s, [75.0], {"2": 400.0}))
    assert "[Reference] 75 50" in text and "wave port 2:" in text
