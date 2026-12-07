"""Palace's output as Puzzle's results (ADR 0111 step 3).

`postpro/eig.csv` gives each mode's frequency and quality factor: a step per mode, its
value the frequency (Hz), `quality_factor` a global field (all losses, a port's
resistor's too), and with lumped ports `port_quality_factor` each port's external Q
from `port-Q.csv` (components the port numbers). The fields come from
`postpro/paraview/eigenmode/Cycle<k>/data.pvtu` (mode k): high-order Lagrange cells,
each with its own copy of its points (Nédélec fields are discontinuous across
materials), so every output point at a Puzzle node is matched by position and the
copies averaged; points between nodes (the order above the mesh's) are left out.

A mode is complex: its electric field is turned by the phase that makes it most nearly
real (the shape seen at its peak), and the magnetic flux density shown is the part a
quarter period later, where a lossless mode has it.

Driven and transient solves (ADR 0111 step 5) are read from `port-S.csv`, `port-V.csv`,
`port-I.csv` and `domain-E.csv`, their columns found by name (`|S[i][j]| (dB)`,
`Re{V[i][j]} (V)`, or `V[i] (V)` with one excitation), and the snapshots by the times
or frequencies their `.pvd` lists (`_driven`, `_transient`). An adaptive sweep's rows
are the reduced model's at every frequency asked for; its full solves per excited port
and whether each met the tolerance come from `solver.log` (`adaptive_summary`) as the
global fields `adaptive_samples` and `adaptive_converged`. Floquet ports' S per
diffraction order comes from `port-floquet-S.csv` (`floquet_fields`).
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

import numpy as np

from puzzle.results.model import Field, Results, StepResult

VECTOR = ["x", "y", "z"]


def _table(path: Path) -> list[list[float]]:
    with path.open(encoding="utf-8") as f:
        rows = list(csv.reader(f))
    return [[float(x) for x in row] for row in rows[1:] if row]


def _nodal(points: np.ndarray, coords: np.ndarray, ids: np.ndarray, values: np.ndarray):
    """Puzzle node ids and the mean of the values at the output points on them."""
    from scipy.spatial import cKDTree

    span = float(np.linalg.norm(coords.max(axis=0) - coords.min(axis=0))) or 1.0
    distance, index = cKDTree(coords).query(points)
    on = distance < 1e-6 * span  # output points are single precision
    total = np.zeros((len(coords), values.shape[1]))
    count = np.zeros(len(coords))
    np.add.at(total, index[on], values[on])
    np.add.at(count, index[on], 1)
    hit = count > 0
    return ids[hit], total[hit] / count[hit, None]


def _phase(real: np.ndarray, imag: np.ndarray) -> complex:
    """e^{-i phi} with phi turning the field most nearly real."""
    phi = 0.5 * np.arctan2(2 * np.sum(real * imag), np.sum(real**2) - np.sum(imag**2))
    return np.exp(-1j * phi)


def _columns(path: Path) -> tuple[list[str], np.ndarray]:
    """A Palace table's column names (stripped) and its rows."""
    with path.open(encoding="utf-8") as f:
        rows = [row for row in csv.reader(f) if row]
    names = [name.strip() for name in rows[0]]
    return names, np.array([[float(x) for x in row] for row in rows[1:]], float).reshape(
        -1, len(names)
    )


def _indexed(names: list[str], pattern: str, single: int | None = None) -> dict:
    """{(i, j): column} for the columns named by `pattern` with indices [i] or [i][j]; a
    single index (one excitation) takes j = `single`."""
    import re

    out = {}
    for k, name in enumerate(names):
        m = re.fullmatch(pattern.replace("IDX", r"\[(\d+)\](?:\[(\d+)\])?"), name)
        if m:
            i = int(m.group(1))
            j = int(m.group(2)) if m.group(2) else single
            out[(i, j)] = k
    return out


def _snapshots(folder: Path) -> list[tuple[float, Path]]:
    """(the pvd's time step: GHz or ns, the snapshot) for each snapshot ParaView lists."""
    import xml.etree.ElementTree as ET

    pvd = next(iter(sorted(folder.glob("*.pvd"))), None)
    if pvd is None:
        return []
    out = []
    for item in ET.parse(pvd).getroot().iter("DataSet"):
        path = folder / item.get("file", "")
        if path.exists():
            out.append((float(item.get("timestep", "nan")), path))
    return out


def _wave_fields(path: Path, known, complex_: bool) -> dict:
    """E and B at Puzzle's nodes from one snapshot: a driven solve's at the instant its
    excitation's phase is zero (the real parts), a transient's as they are."""
    import pyvista as pv

    grid = pv.read(path)
    data = grid.point_data
    if complex_:
        e, b = np.asarray(data["E_real"], float), np.asarray(data["B_real"], float)
    else:
        e, b = np.asarray(data["E"], float), np.asarray(data["B"], float)
    ids, values = _nodal(np.asarray(grid.points, float), known["coords"],
                         known["ids"], np.hstack([e, b]))  # fmt: skip
    return {"electric_field": Field("electric_field", "node", VECTOR, ids, values[:, :3]),
            "magnetic_flux_density": Field("magnetic_flux_density", "node", VECTOR, ids,
                                           values[:, 3:])}  # fmt: skip


def _global(name: str, comps: list[str], values) -> Field:
    return Field(name, "global", comps, np.array([0]), np.asarray(values, float).reshape(1, -1))


def _energies(out: Path, row: int, excitation: int | None) -> dict:
    """Stored electric and magnetic energy (J) from `domain-E.csv` at a row; with several
    excitations, the given one's."""
    path = out / "domain-E.csv"
    if not path.exists():
        return {}
    names, rows = _columns(path)
    fields = {}
    for key, label in (("electric_energy", "E_elec"), ("magnetic_energy", "E_mag")):
        cols = _indexed(names, rf"{label}IDX \(J\)", excitation)
        k = cols.get((excitation, excitation)) if cols else None
        if k is None and f"{label} (J)" in names:
            k = names.index(f"{label} (J)")
        if k is not None and row < len(rows):
            fields[key] = _global(key, [""], [rows[row, k]])
    return fields


def adaptive_summary(log: str) -> tuple[list[int], list[bool]]:
    """Each excitation's full solves in an adaptive sweep and whether its reduced model
    met the tolerance, in excitation order, from Palace's "Adaptive sampling converged
    with N frequency samples:" lines (a cap reached before the tolerance is reported as
    'reached "AdaptiveMaxSamples"' first)."""
    import re

    counts, met = [], []
    capped = False
    for line in log.splitlines():
        if 'reached "AdaptiveMaxSamples"' in line:
            capped = True
        m = re.search(r"Adaptive sampling(.*?) (\d+) frequency samples:", line)
        if m:
            counts.append(int(m.group(2)))
            met.append("converged" in m.group(1) and not capped)
            capped = False
    return counts, met


def _rom_matrix(path: Path) -> tuple[list[str], np.ndarray]:
    """One of Palace's reduced-model matrices: its basis names and its rows."""
    with path.open(encoding="utf-8") as f:
        rows = [row for row in csv.reader(f) if row]
    names = [n.strip() for n in rows[0] if n.strip()]
    data = np.array([[float(x) for x in row if x.strip()] for row in rows[1:]], float)
    return names, data.reshape(len(names), len(names))


def circuit_fields(out: Path, log: str) -> dict:
    """The circuit Palace synthesised from the adaptive sweep's reduced model (ADR 0111):
    nodal matrices C (F), L⁻¹ (1/H) and R⁻¹ (S) whose first nodes are the ports' voltages
    and the rest internal, Y(ω) = jωC + L⁻¹/(jω) + R⁻¹. Palace's R⁻¹ holds each port's
    own resistor (`rom-portload-*`), taken out here so the circuit is the structure
    alone and a circuit simulator closes the ports as it likes. Nodes are named `p<k>`
    (port k) and `n<k>`; each matrix is a global field, components "<row>-<column>".
    `circuit_growing`: how many of Palace's estimates of the circuit's own roots grow in
    time (0: stable)."""
    import re

    if not (out / "rom-C-re.csv").exists():
        return {}
    names, c = _rom_matrix(out / "rom-C-re.csv")
    _, linv = _rom_matrix(out / "rom-Linv-re.csv")
    _, rinv = _rom_matrix(out / "rom-Rinv-re.csv")
    for load in out.glob("rom-portload-*-Rinv-re.csv"):
        rinv = rinv - _rom_matrix(load)[1]
    ports = {k: int(m.group(1)) for k, n in enumerate(names)
             if (m := re.fullmatch(r"port_(\d+)_re", n))}  # fmt: skip
    order = sorted(ports, key=ports.get) + [k for k in range(len(names)) if k not in ports]
    labels = [f"p{ports[k]}" for k in sorted(ports, key=ports.get)]
    labels += [f"n{i}" for i in range(1, len(order) - len(labels) + 1)]
    comps = [f"{a}-{b}" for a in labels for b in labels]
    fields = {}
    for key, m in (("circuit_capacitance", c), ("circuit_inverse_inductance", linv),
                   ("circuit_conductance", rinv)):  # fmt: skip
        fields[key] = _global(key, comps, m[np.ix_(order, order)].reshape(-1))
    growing = re.search(r"(\d+) of \d+ synthesized-system eigenvalue estimates have Im\{f\} < 0",
                        log)  # fmt: skip
    fields["circuit_growing"] = _global("circuit_growing", [""],
                                        [int(growing.group(1)) if growing else 0])  # fmt: skip
    return fields


FLOQUET = r"\|S\[P(\d+)\((-?\d+);(-?\d+)\)(TE|TM)\]\[(\d+)\]\| \(dB\)"


def floquet_columns(names: list[str]) -> dict:
    """{(i, m, n, pol, j): column of |S| in dB} from `port-floquet-S.csv`'s names: port i's
    diffraction order (m, n) in polarization pol, answering excitation j; the phase is the
    next column."""
    import re

    out = {}
    for k, name in enumerate(names):
        found = re.fullmatch(FLOQUET, name)
        if found:
            i, m, n, pol, j = found.groups()
            out[(int(i), int(m), int(n), pol, int(j))] = k
    return out


def floquet_fields(out: Path, case: dict) -> list[dict]:
    """Per frequency, Floquet ports' S (ADR 0111) from `port-floquet-S.csv`:
    `floquet_s_parameters` |S| and `floquet_s_phase` (degrees), components
    "i(m,n)POL-j" (port i's order (m, n) in TE or TM, excitation j), for every order
    that propagates somewhere in the sweep (0 where it doesn't: Palace writes nan for
    an evanescent order); and the specular order in the excited port's own polarization
    as plain `s_parameters`/`s_phase` "i-j", the S of a plane wave in and out. A
    circular excitation has no such entry (its answer is in TE and TM)."""
    path = out / "port-floquet-S.csv"
    if not path.exists():
        return []
    names, rows = _columns(path)
    cols = floquet_columns(names)
    kept = sorted((key for key, k in cols.items() if np.isfinite(rows[:, k]).any()),
                  key=lambda c: (c[4], c[0], c[1], c[2], c[3]))  # fmt: skip
    pols = {k + 1: p.get("polarization") for k, p in enumerate(case["ports"])
            if p.get("kind") == "floquet"}  # fmt: skip
    plain = [key for key in kept if key[1] == key[2] == 0 and key[0] in pols
             and pols.get(key[4]) == key[3]]  # fmt: skip
    steps = []
    for row in rows:
        db = np.array([row[cols[key]] for key in kept])
        deg = np.array([row[cols[key] + 1] for key in kept])
        live = np.isfinite(db) & np.isfinite(deg)
        mag = np.where(live, 10 ** (np.where(live, db, 0.0) / 20), 0.0)
        deg = np.where(live, deg, 0.0)
        comps = [f"{i}({m},{n}){p}-{j}" for i, m, n, p, j in kept]
        fields = {"floquet_s_parameters": _global("floquet_s_parameters", comps, mag),
                  "floquet_s_phase": _global("floquet_s_phase", comps, deg)}  # fmt: skip
        index = {key: k for k, key in enumerate(kept)}
        fields["_plain"] = {(key[0], key[4]): (mag[index[key]], deg[index[key]])
                            for key in plain}  # fmt: skip
        steps.append(fields)
    return steps


def _driven(workdir: Path, case: dict) -> Results:
    """A step per frequency (Hz). `s_parameters` |S_ij| and `s_phase` (degrees), i the
    port answering and j the one excited (components "i-j"), from `port-S.csv`; the
    input impedance R + jX each excited port sees, from S_jj and its reference (a lumped
    port's resistance, a wave port's Z_PV from `port-Z.csv` where it has a voltage
    path), as `input_resistance` and `input_reactance` (components "j"); `port_impedance`
    each such wave port's Z_PV; `port_voltage` and `port_current` |V| and |I| (peak;
    Palace's lumped port current is the current through its resistance, V/R; a wave
    port has a voltage along its path and no current); energies; E and B (the first
    excited port's solve) where kept. Palace's own tables stay in `postpro/`."""
    out = workdir / "postpro"
    floquet = floquet_fields(out, case)  # ADR 0111: Floquet ports' own table
    if not (out / "port-S.csv").exists() and not floquet:
        raise FileNotFoundError(f"no postpro/port-S.csv in {workdir} (see solver.log)")
    known = np.load(workdir / "nodes.npz")
    excited = list(case["excited"])
    single = excited[0] if len(excited) == 1 else None
    db, arg, s_rows = {}, {}, np.zeros((len(case["frequencies"]), 0))
    if (out / "port-S.csv").exists():  # lumped and wave ports
        names, s_rows = _columns(out / "port-S.csv")
        db = _indexed(names, r"\|SIDX\| \(dB\)", single)
        arg = _indexed(names, r"arg\(SIDX\) \(deg\.\)", single)
    pairs = sorted(db, key=lambda p: (p[1], p[0]))
    kinds = {k + 1: p.get("kind", "lumped") for k, p in enumerate(case["ports"])}
    resistance = {k + 1: p["R"] for k, p in enumerate(case["ports"]) if p["R"] is not None}
    tables = {}
    for key, file, letter in (("port_voltage", "port-V.csv", "V"),
                              ("port_current", "port-I.csv", "I")):  # fmt: skip
        if (out / file).exists():
            n, rows = _columns(out / file)
            # a wave port's voltage is V_wp (along its voltage path); it has no current
            re_ = _indexed(n, rf"Re\{{{letter}(?:_wp)?IDX\}} \(\w+\)", single)
            im_ = _indexed(n, rf"Im\{{{letter}(?:_wp)?IDX\}} \(\w+\)", single)
            if re_:
                tables[key] = (rows, re_, im_)
    impedance = {}  # wave port -> Z_PV per frequency (complex), where it has a path
    if (out / "port-Z.csv").exists():
        n, rows = _columns(out / "port-Z.csv")
        re_ = _indexed(n, r"Re\{Z_PVIDX\} \(Ohm\)")
        im_ = _indexed(n, r"Im\{Z_PVIDX\} \(Ohm\)")
        for (i, j), k in sorted(re_.items(), key=lambda kv: kv[0][1] or 0):
            if kinds.get(i) == "wave" and i not in impedance:
                impedance[i] = rows[:, k] + 1j * rows[:, im_[(i, j)]]
    folder = out / "paraview" / "driven"
    first = folder / f"excitation_{excited[0]}"
    shots = _snapshots(first if first.is_dir() else folder)
    sweep = {}  # an adaptive sweep's full solves per excited port and whether it converged
    log = workdir / "solver.log"
    text = log.read_text(encoding="utf-8", errors="replace") if log.exists() else ""
    circuit = circuit_fields(out, text) if case.get("circuit") else {}
    if case.get("adaptive") and log.exists():
        counts, met = adaptive_summary(text)
        if len(counts) == len(excited):
            ports_ = [str(j) for j in excited]
            sweep = {"adaptive_samples": _global("adaptive_samples", ports_, counts),
                     "adaptive_converged": _global("adaptive_converged", ports_,
                                                   [float(m) for m in met])}  # fmt: skip
    steps = []
    for r, f_hz in enumerate(case["frequencies"]):
        mag = [10 ** (s_rows[r, db[p]] / 20) for p in pairs]
        phase = [s_rows[r, arg[p]] for p in pairs]
        fields = dict(floquet[r]) if r < len(floquet) else {}
        plain = fields.pop("_plain", {})
        both = sorted(set(pairs) | set(plain), key=lambda p: (p[1], p[0]))
        mag = [plain[p][0] if p in plain else mag[pairs.index(p)] for p in both]
        phase = [plain[p][1] if p in plain else phase[pairs.index(p)] for p in both]
        s = {p: m * np.exp(1j * np.radians(a)) for p, m, a in zip(both, mag, phase, strict=True)}
        comps = [f"{i}-{j}" for i, j in both]
        if comps:
            fields["s_parameters"] = _global("s_parameters", comps, mag)
            fields["s_phase"] = _global("s_phase", comps, phase)
        # what each port's S is normalised to: a lumped port's R, a wave port's mode
        # (its impedance Z_PV where it has a voltage path)
        ref = dict(resistance) | {i: zpv[r] for i, zpv in impedance.items()}
        own = [j for j in excited if (j, j) in s and j in ref]
        z = [ref[j] * (1 + s[(j, j)]) / (1 - s[(j, j)]) if abs(1 - s[(j, j)]) > 1e-12
             else complex(np.inf, 0) for j in own]  # fmt: skip
        if resistance:  # Touchstone's reference
            fields["port_resistance"] = _global("port_resistance", [str(k) for k in resistance],
                                                list(resistance.values()))  # fmt: skip
        if impedance:
            fields["port_impedance"] = _global(
                "port_impedance", [str(i) for i in impedance],
                [zpv[r].real for zpv in impedance.values()])  # fmt: skip
        if own:
            names_ = [str(j) for j in own]
            fields["input_resistance"] = _global("input_resistance", names_, [v.real for v in z])
            fields["input_reactance"] = _global("input_reactance", names_, [v.imag for v in z])
        for key, (rows, re_, im_) in tables.items():
            keys = sorted(re_, key=lambda p: (p[1], p[0]))
            peak = [abs(complex(rows[r, re_[p]], rows[r, im_[p]])) for p in keys]
            fields[key] = _global(key, [f"{i}-{j}" for i, j in keys], peak)
        fields.update(_energies(out, r, excited[0] if len(excited) > 1 else None))
        fields.update(sweep)
        if r == 0:  # the circuit holds for the whole band: kept once, on the first step
            fields.update(circuit)
        shot = next((p for t, p in shots if abs(t * 1e9 - f_hz) <= 1e-6 * f_hz), None)
        if shot is not None:
            fields.update(_wave_fields(shot, known, complex_=True))
        steps.append(StepResult(1, "frequency_domain", f_hz, fields=fields))
    return Results("palace", steps)


def _transient(workdir: Path, case: dict) -> Results:
    """A step per time step (s), as Palace's tables have them: `port_voltage` and
    `port_current` (components the ports' indices), `incident_voltage` at the excited
    port, energies; E and B where a snapshot was kept (about `frames` of them)."""
    out = workdir / "postpro"
    if not (out / "port-V.csv").exists():
        raise FileNotFoundError(f"no postpro/port-V.csv in {workdir} (see solver.log)")
    known = np.load(workdir / "nodes.npz")
    tables = {}
    for key, file, letter in (("port_voltage", "port-V.csv", "V"),
                              ("port_current", "port-I.csv", "I")):  # fmt: skip
        if (out / file).exists():
            names, rows = _columns(out / file)
            cols = _indexed(names, rf"{letter}IDX \(\w+\)")
            incident = _indexed(names, rf"{letter}_incIDX \(\w+\)")
            tables[key] = (rows, cols, incident)
    times = tables["port_voltage"][0][:, 0]
    shots = _snapshots(out / "paraview" / "transient")
    steps = []
    for r, t_ns in enumerate(times):
        fields = {}
        for key, (rows, cols, incident) in tables.items():
            ports = sorted(cols)
            fields[key] = _global(
                key, [str(i) for i, _ in ports], [rows[r, cols[p]] for p in ports]
            )
            if key == "port_voltage" and incident:
                fields["incident_voltage"] = _global(
                    "incident_voltage", [str(i) for i, _ in sorted(incident)],
                    [rows[r, incident[p]] for p in sorted(incident)])  # fmt: skip
        fields.update(_energies(out, r, None))
        shot = next((p for t, p in shots if abs(t - t_ns) <= 1e-6 * max(abs(t_ns), 1e-9)), None)
        if shot is not None:
            fields.update(_wave_fields(shot, known, complex_=False))
        steps.append(StepResult(1, "transient", t_ns * 1e-9, fields=fields))
    return Results("palace", steps)


def read(workdir: Path) -> Results:
    case = json.loads((workdir / "palace-case.json").read_text(encoding="utf-8"))
    if case.get("problem") == "Driven":
        return _driven(workdir, case)
    if case.get("problem") == "Transient":
        return _transient(workdir, case)
    if case.get("problem") == "Electrostatic":
        return _electrostatic(workdir, case)
    if case.get("problem") == "Magnetostatic":
        return _magnetostatic(workdir, case)
    return _eigenmodes(workdir, case)


def _electrostatic(workdir: Path, case: dict) -> Results:
    """Palace drives terminal k at its own unit voltage (`terminal-V.csv`, in volts) with
    the rest at 0; the answer at the potentials given is the sum of those solutions,
    each scaled by V_k / V_unit,k. Energy from the Maxwell capacitance matrix."""
    import pyvista as pv

    out = workdir / "postpro"
    if not (out / "terminal-C.csv").exists():
        raise FileNotFoundError(f"no postpro/terminal-C.csv in {workdir} (see solver.log)")
    known = np.load(workdir / "nodes.npz")
    volts = np.asarray(case["terminals"], float)
    unit = np.array([row[1] for row in _table(out / "terminal-V.csv")])
    capacitance = np.array([row[1:] for row in _table(out / "terminal-C.csv")])
    total = None
    for k, (v, u) in enumerate(zip(volts, unit, strict=True), start=1):
        grid = pv.read(out / "paraview" / "electrostatic" / f"Cycle{k:06d}" / "data.pvtu")
        values = np.column_stack([np.asarray(grid.point_data["V"], float),
                                  np.asarray(grid.point_data["E"], float)]) * (v / u)  # fmt: skip
        total = values if total is None else total + values
        points = np.asarray(grid.points, float)
    ids, values = _nodal(points, known["coords"], known["ids"], total)
    energy = 0.5 * float(volts @ capacitance @ volts)
    fields = {
        "electric_potential": Field("electric_potential", "node", [""], ids, values[:, :1]),
        "electric_field": Field("electric_field", "node", VECTOR, ids, values[:, 1:]),
        "electric_energy": Field(
            "electric_energy", "global", [""], np.array([0]), np.array([[energy]])
        ),  # fmt: skip
        # the Maxwell capacitance matrix between the terminals, row by row (em_results)
        "capacitance": Field(
            "capacitance",
            "global",
            [f"{i}-{j}" for i in range(1, len(volts) + 1) for j in range(1, len(volts) + 1)],
            np.array([0]),
            capacitance.reshape(1, -1),
        ),  # fmt: skip
    }
    return Results("palace", [StepResult(1, "stationary", 1.0, fields=fields)])


def _magnetostatic(workdir: Path, case: dict) -> Results:
    """Palace drives surface current k at its own unit current (`terminal-I.csv`, in
    amperes; `surface-I.csv` in some versions) with the rest open; the field at the
    currents given is the sum of those solutions, each scaled by I_k / I_unit,k. The
    inductance matrix comes from the field energy (`terminal-M.csv`, henries), and the
    energy from it, W = I M I / 2."""
    import pyvista as pv

    out = workdir / "postpro"
    if not (out / "terminal-M.csv").exists():
        raise FileNotFoundError(f"no postpro/terminal-M.csv in {workdir} (see solver.log)")
    log = workdir / "solver.log"
    if log.exists() and "did not converge" in log.read_text(encoding="utf-8", errors="replace"):
        from puzzle.errors import PuzzleError

        raise PuzzleError(
            "Palace's magnetostatic solve did not converge (see solver.log): "
            "its fields and inductances would be wrong",
            code="solver_failed",
        )
    known = np.load(workdir / "nodes.npz")
    amps = np.asarray(case["currents"], float)
    table = next((out / n for n in ("terminal-I.csv", "surface-I.csv") if (out / n).exists()),
                 None)  # fmt: skip
    unit = (np.array([row[1] for row in _table(table)]) if table is not None
            else np.ones(len(amps)))  # fmt: skip
    inductance = np.array([row[1:] for row in _table(out / "terminal-M.csv")])
    total, points = None, None
    for k, (i, u) in enumerate(zip(amps, unit, strict=True), start=1):
        path = out / "paraview" / "magnetostatic" / f"Cycle{k:06d}" / "data.pvtu"
        if not path.exists():
            continue
        grid = pv.read(path)
        values = np.asarray(grid.point_data["B"], float) * (i / u)
        total = values if total is None else total + values
        points = np.asarray(grid.points, float)
    n = len(amps)
    fields = {
        "magnetic_energy": Field(
            "magnetic_energy",
            "global",
            [""],
            np.array([0]),
            np.array([[0.5 * float(amps @ inductance @ amps)]]),
        ),  # fmt: skip
        # the inductance matrix between the surface currents, row by row (em_results)
        "inductance": Field(
            "inductance",
            "global",
            [f"{a}-{b}" for a in range(1, n + 1) for b in range(1, n + 1)],
            np.array([0]),
            inductance.reshape(1, -1),
        ),  # fmt: skip
    }
    if total is not None:
        ids, values = _nodal(points, known["coords"], known["ids"], total)
        fields["magnetic_flux_density"] = Field("magnetic_flux_density", "node", VECTOR, ids,
                                                values)  # fmt: skip
    return Results("palace", [StepResult(1, "stationary", 1.0, fields=fields)])


def _eigenmodes(workdir: Path, case: dict) -> Results:
    import pyvista as pv

    out = workdir / "postpro"
    table = out / "eig.csv"
    if not table.exists():
        raise FileNotFoundError(f"no postpro/eig.csv in {workdir} (see solver.log)")
    known = np.load(workdir / "nodes.npz")
    rows = _table(table)[: case["modes"]]
    external = {}  # mode -> [Q_ext of each lumped port], from port-Q.csv
    ports = [str(k + 1) for k in range(len(case.get("ports", [])))]
    if ports and (out / "port-Q.csv").exists():
        names, q_rows = _columns(out / "port-Q.csv")
        cols = _indexed(names, r"Q_extIDX")  # the kappa column's header isn't plain text
        order = [cols[(int(i), None)] for i in ports if (int(i), None) in cols]
        if len(order) == len(ports):
            external = {int(r[0]): [r[k] for k in order] for r in q_rows}
    steps = []
    for row in rows:
        mode, f_ghz, q = int(row[0]), row[1], row[3]
        fields = {"quality_factor": Field("quality_factor", "global", [""], np.array([0]),
                                          np.array([[q]]))}  # fmt: skip
        if mode in external:
            fields["port_quality_factor"] = _global("port_quality_factor", ports,
                                                    external[mode])  # fmt: skip
        grid_path = out / "paraview" / "eigenmode" / f"Cycle{mode:06d}" / "data.pvtu"
        if grid_path.exists():
            grid = pv.read(grid_path)
            data = grid.point_data
            e = np.asarray(data["E_real"], float) + 1j * np.asarray(data["E_imag"], float)
            b = np.asarray(data["B_real"], float) + 1j * np.asarray(data["B_imag"], float)
            turn = _phase(e.real, e.imag)
            shown = np.hstack([(e * turn).real, (b * turn).imag])
            ids, values = _nodal(np.asarray(grid.points, float), known["coords"],
                                 known["ids"], shown)  # fmt: skip
            fields["electric_field"] = Field("electric_field", "node", VECTOR, ids,
                                             values[:, :3])  # fmt: skip
            fields["magnetic_flux_density"] = Field("magnetic_flux_density", "node", VECTOR,
                                                    ids, values[:, 3:])  # fmt: skip
        steps.append(StepResult(1, "modal", f_ghz * 1e9, mode=mode, fields=fields))
    return Results("palace", steps)
