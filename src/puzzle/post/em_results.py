"""A run's modes and matrices (ADR 0111): what the Modes and matrices panel and MCP
`em_results` show.

Modes are the run's modal steps: each one's frequency, and its quality factor where the
solver gives one (Palace's eigenmodes; a structural mode has none), and the external Q
of each lumped port loading them. Matrices are global
fields holding a square matrix row by row, components named `<row>-<column>` from 1:
Palace's Maxwell capacitance matrix (F) between its terminals and its inductance
matrix (H) between its surface currents. S-parameters are a frequency-domain run's
through lumped or wave ports (ADR 0111 step 5): |S| in dB and phase per pair and frequency, and a
Touchstone file of them (the Touchstone export, the panel's Export Touchstone…). An
equivalent circuit is Palace's circuit synthesis from an adaptive sweep (lumped ports):
`circuit`, `circuit_admittance` between the ports at a frequency, and `spice` (the SPICE
export).
"""

from __future__ import annotations

from math import isqrt, log10

MATRICES = {"capacitance": "F", "inductance": "H"}  # field -> SI unit


def modes(results) -> list[dict]:
    """One row per modal step: its mode number, frequency (Hz) and quality factor, and
    with lumped ports loading the modes each port's external Q (`port_q`, by port)."""
    rows = []
    for k, step in enumerate((s for s in results.steps if s.kind == "modal"), start=1):
        q = step.fields.get("quality_factor")
        ports = step.fields.get("port_quality_factor")
        rows.append({
            "mode": step.mode or k,
            "frequency_hz": float(step.value),
            "quality_factor": float(q.values[0, 0]) if q is not None else None,
        })  # fmt: skip
        if ports is not None:
            rows[-1]["port_q"] = {c: float(v) for c, v in
                                  zip(ports.components, ports.values[0], strict=True)}  # fmt: skip
    return rows


def matrices(results) -> dict[str, dict]:
    """Each matrix in the run's last step: its unit and its rows."""
    if not results.steps:
        return {}
    out = {}
    for name, unit in MATRICES.items():
        field = results.steps[-1].fields.get(name)
        if field is None:
            continue
        values = [float(v) for v in field.values[0]]
        n = isqrt(len(values))
        out[name] = {"unit": unit, "rows": [values[i * n : (i + 1) * n] for i in range(n)]}
    return out


def s_parameters(results) -> dict:
    """A frequency-domain run's S-parameters (ADR 0111 step 5): the pairs "i-j" (port i
    answering, port j excited), each port's resistance (ohm), and per frequency |S| in
    dB, the phase in degrees and the input impedance each excited port sees. Empty when
    the run has none."""
    steps = [s for s in results.steps if "s_parameters" in s.fields]
    if not steps:
        return {}
    pairs = list(steps[0].fields["s_parameters"].components)
    r = steps[0].fields.get("port_resistance")
    ports = {} if r is None else {c: float(v) for c, v in zip(r.components, r.values[0],
                                                               strict=True)}  # fmt: skip
    rows = []
    for step in steps:
        f = step.fields
        mag, phase = f["s_parameters"].values[0], f["s_phase"].values[0]
        row = {"frequency_hz": float(step.value),
               "db": {p: 20 * log10(m) if m > 0 else float("-inf")
                      for p, m in zip(pairs, mag, strict=True)},
               "phase_deg": {p: float(a) for p, a in zip(pairs, phase, strict=True)}}  # fmt: skip
        if "input_resistance" in f:
            row["impedance_ohm"] = {
                j: [float(a), float(b)] for j, a, b in zip(
                    f["input_resistance"].components, f["input_resistance"].values[0],
                    f["input_reactance"].values[0], strict=True)}  # fmt: skip
        if "port_impedance" in f:
            z = f["port_impedance"]
            row["port_impedance_ohm"] = {
                j: float(v) for j, v in zip(z.components, z.values[0], strict=True)
            }
        rows.append(row)
    indices = {p for pair in pairs for p in pair.split("-")}
    wave = sorted(indices - set(ports), key=int)  # no resistance: wave ports
    return {"pairs": pairs, "port_resistance": ports, "wave_ports": wave, "rows": rows}


def touchstone(results) -> tuple[int, str]:
    """The run's S-parameters as a Touchstone file (magnitude and angle, Hz): (ports,
    text). Version 1 when every port has the same resistance, else 2.0 with a
    [Reference] line. Every port must have been excited, or the matrix has holes.

    A wave port's S is normalised to its own mode, whose impedance changes with
    frequency, which Touchstone's single reference can't say: such a port is written
    with a nominal 50 ohm, said in a comment, and each frequency's port impedances
    follow its data as comment lines, as commercial solvers write them."""
    from puzzle.errors import PuzzleError

    table = s_parameters(results)
    if not table:
        raise PuzzleError("the run has no S-parameters (a frequency-domain study through "
                          "ports)", code="not_found")  # fmt: skip
    wave = table["wave_ports"]
    ports = sorted([*table["port_resistance"], *wave], key=int)
    n = len(ports)
    need = [f"{i}-{j}" for i in ports for j in ports]
    missing = [p for p in need if p not in table["pairs"]]
    if missing:
        raise PuzzleError(f"a Touchstone file needs the whole matrix: excite every port "
                          f"(missing S{', S'.join(missing)})", code="invalid")  # fmt: skip
    resistances = [table["port_resistance"].get(p, 50.0) for p in ports]
    same = max(resistances) - min(resistances) <= 1e-9 * max(resistances)
    order = [f"{i}-{j}" for j in ports for i in ports] if n == 2 else need  # 11 21 12 22
    lines = ["! Touchstone file written by Puzzle: S-parameters, magnitude and angle (deg)"]
    if wave:
        lines.append(f"! wave port{'s' * (len(wave) > 1)} {', '.join(wave)}: S normalised "
                     "to each port's own mode (power waves); the 50 ohm reference is "
                     "nominal")  # fmt: skip
    if same:
        lines.append(f"# HZ S MA R {resistances[0]:.10g}")
    else:
        lines += ["[Version] 2.0", f"# HZ S MA R {resistances[0]:.10g}",
                  f"[Number of Ports] {n}"]  # fmt: skip
        if n == 2:
            lines.append("[Two-Port Data Order] 21_12")
        lines += ["[Reference] " + " ".join(f"{r:.10g}" for r in resistances), "[Network Data]"]
    for row in table["rows"]:
        cells = {p: f"{10 ** (row['db'][p] / 20):.10e} {row['phase_deg'][p]:.6f}" for p in need}
        freq = f"{row['frequency_hz']:.10e}"
        if n <= 2:  # one line per frequency
            lines.append(f"{freq} " + " ".join(cells[p] for p in order))
        else:
            for k, i in enumerate(ports):  # a row of the matrix per line, four pairs at most
                row_cells = [cells[f"{i}-{j}"] for j in ports]
                for c in range(0, n, 4):
                    lead = freq if k == 0 and c == 0 else " " * len(freq)
                    lines.append(f"{lead} " + " ".join(row_cells[c : c + 4]))
        if row.get("port_impedance_ohm"):
            lines.append("! Port impedance (ohm) " + " ".join(
                f"{p}: {z:.10g}" for p, z in row["port_impedance_ohm"].items()))  # fmt: skip
    if not same:
        lines.append("[End]")
    return n, "\n".join(lines) + "\n"


def circuit(results) -> dict:
    """A frequency-domain run's equivalent circuit (Palace's circuit synthesis): node
    names (`p<k>` the ports, `n<k>` internal), the nodal matrices `C` (F), `Linv` (1/H)
    and `G` (S) as numpy arrays, the port numbers, and `growing` (Palace's count of the
    circuit's own roots that grow in time; 0 is stable). Empty when the run has none."""
    import numpy as np

    step = next((s for s in results.steps if "circuit_capacitance" in s.fields), None)
    if step is None:
        return {}
    comps = step.fields["circuit_capacitance"].components
    n = isqrt(len(comps))
    nodes = [c.split("-")[1] for c in comps[:n]]
    out = {"nodes": nodes, "ports": [int(v[1:]) for v in nodes if v.startswith("p")]}
    for key, short in (("circuit_capacitance", "C"), ("circuit_inverse_inductance", "Linv"),
                       ("circuit_conductance", "G")):  # fmt: skip
        out[short] = np.asarray(step.fields[key].values[0], float).reshape(n, n)
    g = step.fields.get("circuit_growing")
    out["growing"] = int(g.values[0, 0]) if g is not None else 0
    return out


def circuit_admittance(circ: dict, frequency: float):
    """The circuit's admittance matrix between its ports at a frequency (Hz): the
    internal nodes eliminated (a Schur complement), ports open. Rows and columns follow
    `circ["ports"]`."""
    import numpy as np

    w = 2 * np.pi * frequency
    y = 1j * w * circ["C"] + circ["Linv"] / (1j * w) + circ["G"]
    p = len(circ["ports"])
    a, b, c, d = y[:p, :p], y[:p, p:], y[p:, :p], y[p:, p:]
    return a - b @ np.linalg.solve(d, c) if len(d) else a


def spice(circ: dict, name: str = "puzzle_circuit") -> tuple[int, str]:
    """The circuit as a SPICE subcircuit: (elements, text). A nodal matrix M is
    branches: -M_ij between nodes i and j, the row's sum from node i to ground. So C
    gives capacitors, R⁻¹ resistors (R = 1/value) and L⁻¹ inductors (L = 1/value).
    Values may be negative, as a reduced model's are: fine in an AC (small-signal)
    analysis, which is what it is for. Values are written in full (the shortest text
    that reads back as the same double) and only exact zeros left out: eliminating the
    internal nodes magnifies rounding (12 digits put the line's port admittance 7e-9
    off)."""
    nodes = circ["nodes"]
    lines = ["* Equivalent circuit written by Puzzle from Palace's reduced model",
             f"* ports {' '.join(v for v in nodes if v.startswith('p'))}: each port's "
             "voltage to ground (0); n<k> are internal nodes",
             "* AC analysis: element values may be negative",
             f".SUBCKT {name} " + " ".join(v for v in nodes if v.startswith("p"))]  # fmt: skip
    count = 0
    for letter, key, invert in (("C", "C", False), ("R", "G", True), ("L", "Linv", True)):
        m = circ[key]
        branches = [(i, j, -float(m[i, j])) for i in range(len(nodes))
                    for j in range(i + 1, len(nodes))]  # fmt: skip
        branches += [(i, None, float(m[i].sum())) for i in range(len(nodes))]
        for i, j, value in branches:
            if value == 0.0:
                continue
            count += 1
            to = "0" if j is None else nodes[j]
            v = 1.0 / value if invert else value
            lines.append(f"{letter}{count} {nodes[i]} {to} {v!r}")  # reads back exactly
    lines.append(f".ENDS {name}")
    return count, "\n".join(lines) + "\n"


def summary(results) -> dict:
    out = {"modes": modes(results), "matrices": matrices(results)}
    table = s_parameters(results)
    if table:
        out["s_parameters"] = table
    circ = circuit(results)
    if circ:
        out["circuit"] = {"ports": circ["ports"], "nodes": len(circ["nodes"]),
                          "elements": spice(circ)[0], "growing_roots": circ["growing"],
                          "export": "export(format='spice')"}  # fmt: skip
    return out
