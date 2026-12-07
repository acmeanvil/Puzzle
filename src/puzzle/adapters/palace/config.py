"""Palace's input (ADR 0111 step 3): `config.json`, `mesh.msh` (Gmsh 2.2, the format
MFEM reads; groups as physical tags, which Palace names `Attributes`) and `run.sh`.

Everything SI: the mesh is in metres (`Model.L0` = 1), frequencies in Hz but for
Palace's own GHz. Each element carries one attribute, so the bodies the materials are
assigned to must not overlap, nor the faces of the boundary conditions. A face left
without a condition is a perfect magnetic wall (the natural boundary), as in Palace.

Ports (ADR 0111 step 5): each `lumped_port` is a `LumpedPort` with its resistance and
direction; an excited one carries its own excitation index, so Palace solves each in
turn (a column of S each). A `frequency_domain` step is `Driven` at the step's
frequencies (GHz), a `transient` one `Transient` with the pulse from the step's
`excitation` settings (ns, GHz). A `wave_port` (frequency domain only) is a `WavePort`:
Palace solves its face's 2D mode problem and matches the port to that mode; a direction
given becomes its `VoltagePath` (`voltage_path`), which fixes the mode's sign and gives
its impedance Z_PV. Lumped and wave ports share one numbering. In a `modal` step a
lumped port is a resistor loading the modes, never excited: each mode's Q then holds
its loss, and Palace gives each port's own external Q (`port-Q.csv`). With the solver
setting `adaptive_tolerance` above 0 a `Driven` sweep is Palace's adaptive fast sweep
(`adaptive`): full solves where it samples, the rest from a reduced model;
`circuit_synthesis` has Palace turn that model into an equivalent circuit (lumped ports
only), read by `output.circuit_fields`. A unit cell (the component's two periodic pairs,
Palace's `Periodic`) is closed by `floquet_port`s, Palace's `FloquetPort`, the
incidence written as the cell's Floquet wave vector (`floquet_wave_vector`).
"""

from __future__ import annotations

import json
from math import sqrt
from pathlib import Path

import numpy as np

from puzzle.adapters.common import InputError
from puzzle.mesh.med import safe_names, write_med
from puzzle.mesh.mesh import Mesh
from puzzle.model.schema import Component, Material, Project, Quantity, Study

C0 = 299792458.0  # m/s
WAVES = frozenset({"perfect_conductor", "surface_impedance", "absorbing_boundary",
                   "lumped_port", "wave_port", "floquet_port"})  # fmt: skip
# Electrostatics: an electric potential is a terminal (Palace solves each at 1 V and
# reports the capacitance matrix; the fields are their sum at the potentials given).
# Palace takes no surface charge.
STATIC = frozenset({"electric_potential", "ground"})
# Magnetostatics (ADR 0111): Palace's sources are sheets of current, each a terminal
# driven at its own unit current, giving the inductance matrix. Conductors are perfectly
# conducting surfaces, which in magnetostatics hold the flux tangential: Puzzle's
# magnetic insulation. Magnetic symmetry (flux normal) is Palace's natural boundary.
MAGNETIC = frozenset({"surface_current", "magnetic_insulation", "magnetic_symmetry"})
FEATURES = WAVES | STATIC | MAGNETIC
BY_PHYSICS = {"electromagnetic_waves": WAVES, "electrostatics": STATIC,
              "magnetic_fields": MAGNETIC}  # fmt: skip
PROBLEMS = {("electromagnetic_waves", "modal"): "Eigenmode",
            ("electromagnetic_waves", "frequency_domain"): "Driven",
            ("electromagnetic_waves", "transient"): "Transient",
            ("electrostatics", "stationary"): "Electrostatic",
            ("magnetic_fields", "stationary"): "Magnetostatic"}  # fmt: skip
# A pulse's shape in time (the step's `excitation`), as Palace names it
EXCITATIONS = {"modulated_gaussian": "ModulatedGaussian", "gaussian": "Gaussian",
               "differentiated_gaussian": "DifferentiatedGaussian",
               "sinusoidal": "Sinusoidal", "ramp": "Ramp",
               "smooth_step": "SmoothStep"}  # fmt: skip
NATURAL = frozenset({"symmetry", "magnetic_symmetry"})  # nothing written
OUTPUT = "postpro"
NORMAL_TILT = 1e-7  # rad: "normal" incidence for Palace's Floquet ports (floquet_wave_vector)


def _si(value) -> float:
    return value.to_si() if isinstance(value, Quantity) else float(value)


def _material(m: Material, magnetic: bool = False) -> dict:
    """A material's entry; a magnetostatic solve needs its permeability alone."""
    p = {k: q.to_si() for k, q in m.properties.items()}
    if magnetic:
        return {"Permeability": p.get("relative_permeability", 1.0)}
    if "relative_permittivity" not in p:
        raise InputError(f"material '{m.name}' is missing relative permittivity",
                         code="incomplete_material")  # fmt: skip
    entry = {"Permittivity": p["relative_permittivity"],
             "Permeability": p.get("relative_permeability", 1.0)}  # fmt: skip
    if p.get("loss_tangent"):
        entry["LossTan"] = p["loss_tangent"]
    if p.get("electrical_conductivity"):
        entry["Conductivity"] = p["electrical_conductivity"]
    return entry


def _disjoint(mesh: Mesh, groups: list[str], what: str) -> None:
    seen: dict[tuple[int, int], str] = {}
    for g in groups:
        for e in mesh.groups[g].entities:
            if e in seen and seen[e] != g:
                raise InputError(f"Palace gives each element one {what}: '{seen[e]}' and '{g}' "
                                 "overlap", code="unsupported")  # fmt: skip
            seen[e] = g


def lowest_frequency(project: Project, comp: Component, mesh: Mesh, step) -> float:
    """The frequency the eigenmodes are sought above (Hz): the step's `lowest_frequency`,
    else c / (2 D sqrt(eps_r mu_r)) with D the model's diagonal and the largest material
    product, below a closed cavity's first mode."""
    if step.settings.get("lowest_frequency") is not None:
        f = _si(step.settings["lowest_frequency"])
        if f <= 0:
            raise InputError("the lowest frequency must be above zero", code="invalid")
        return f
    span = float(np.linalg.norm(mesh.coords.max(axis=0) - mesh.coords.min(axis=0)))
    slowest = max((_material(project.get(a.material, Material))["Permittivity"]
                   * _material(project.get(a.material, Material))["Permeability"]
                   for a in comp.materials), default=1.0)  # fmt: skip
    return C0 / (2 * span * sqrt(slowest))


def surface_direction(project: Project, f) -> dict:
    """A surface current's direction as Palace takes it: a unit vector, global or in a
    Cartesian system's axes. The sheet carries the same current density everywhere, so
    its face must let that current flow straight across (a rectangle, from one
    conductor to the other). Palace's radial "+R" isn't written: a shorted coax driven
    by it diverged under CG (2026-12-05), most likely because a sheet of uniform radial
    density isn't divergence-free, which the curl-curl solve needs."""
    from puzzle.adapters.common import local_axes

    local = np.array([_si(f.values[a]) if a in f.values else 0.0 for a in "xyz"], float)
    if not np.any(local):
        raise InputError(f"the {f.type.replace('_', ' ')} on {f.selection} needs a "
                         "direction", code="invalid")  # fmt: skip
    axes = local_axes(project, f)
    if axes is not None and axes.type != "cartesian":
        raise InputError(f"the {f.type.replace('_', ' ')} on {f.selection}: Palace takes a "
                         "direction in Cartesian axes only", code="unsupported")  # fmt: skip
    vector = local if axes is None else axes.rotation() @ local
    return {"Direction": [float(v) for v in vector / np.linalg.norm(vector)]}


def lumped_port(project: Project, f, index: int, attributes: list[int]) -> dict:
    """A lumped port's entry: its resistance R across the face along its direction
    (Palace makes it a sheet of resistance R w / l, w the face's width across the
    direction and l its length along it), excited at 1 W incident when `excited` is
    on, each excited port its own excitation (one solve each: a column of S)."""
    r = _si(f.values["R"]) if "R" in f.values else 50.0
    if r <= 0:
        raise InputError(f"the lumped port on {f.selection} needs a resistance above zero "
                         "(a short is a perfect conductor)", code="invalid")  # fmt: skip
    excited = bool(_si(f.values["excited"])) if "excited" in f.values else False
    entry = {"Index": index, "Attributes": attributes, "R": r, **surface_direction(project, f)}
    if excited:
        entry["Excitation"] = index
    return {"selection": f.selection, "kind": "lumped", "R": r, "excited": excited,
            "entry": entry}  # fmt: skip


def _face_triangles(mesh: Mesh, group: str) -> np.ndarray:
    """A face selection's corner triangles (n, 3, 3); quadrilaterals as two each."""
    from puzzle.adapters.common import surface_blocks

    tris = []
    for b in surface_blocks(mesh.groups[group], mesh):
        corners = 4 if b.element.startswith("quad") else 3
        xyz = mesh.node_coords(b.connectivity[:, :corners].ravel()).reshape(-1, corners, 3)
        tris.append(xyz[:, :3])
        if corners == 4:
            tris.append(xyz[:, [0, 2, 3]])
    return np.concatenate(tris) if tris else np.zeros((0, 3, 3))


def voltage_path(mesh: Mesh, group: str, direction: np.ndarray) -> list[list[float]]:
    """A wave port's voltage path: the straight line through its face's centroid along
    `direction` (turned into the face's plane), kept to the stretch that lies on the
    face around the centroid, or, where the centroid lies in a hole (a coax's inner
    conductor), the first stretch beyond it. Directed signal to ground, as Palace's
    `VoltagePath`: the mode is turned so its E along the path is positive."""
    tris = _face_triangles(mesh, group)
    what = f"the wave port on {group}"
    if not len(tris):
        raise InputError(f"{what}: no faces in the mesh", code="invalid")
    normals = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    areas = 0.5 * np.linalg.norm(normals, axis=1)
    normal = normals.sum(axis=0)
    if np.linalg.norm(normal) < 1e-12:
        raise InputError(f"{what}: its face has no area", code="invalid")
    normal /= np.linalg.norm(normal)
    unit = normals / np.maximum(2 * areas, 1e-300)[:, None]
    if np.any(np.abs(unit @ normal) < 1 - 1e-6):
        raise InputError(f"{what}: a wave port's face must be flat", code="invalid")
    along = direction - (direction @ normal) * normal
    if np.linalg.norm(along) < 1e-3 * np.linalg.norm(direction):
        raise InputError(f"{what}: its direction is along the face's normal; give the way "
                         "the mode's electric field points across the face",
                         code="invalid")  # fmt: skip
    along /= np.linalg.norm(along)
    across = np.cross(normal, along)
    centre = (areas[:, None] * tris.mean(axis=1)).sum(axis=0) / areas.sum()
    u, w = (tris - centre) @ along, (tris - centre) @ across  # (n, 3) each
    span = float(np.ptp(u)) or 1.0
    stretches = []
    for uk, wk in zip(u, w, strict=True):
        if wk.min() > 0 or wk.max() < 0:
            continue  # the line misses this triangle
        hits = [uk[a] + (uk[b] - uk[a]) * (-wk[a]) / (wk[b] - wk[a])
                for a, b in ((0, 1), (1, 2), (2, 0)) if (wk[a] <= 0) != (wk[b] <= 0)]  # fmt: skip
        hits += [uk[a] for a in range(3) if wk[a] == 0]
        if hits:
            stretches.append((min(hits), max(hits)))
    merged: list[list[float]] = []
    for lo, hi in sorted(stretches):
        if merged and lo <= merged[-1][1] + 1e-9 * span:
            merged[-1][1] = max(merged[-1][1], hi)
        else:
            merged.append([lo, hi])
    tol = 1e-9 * span
    chosen = next((s for s in merged if s[0] - tol <= 0 <= s[1] + tol), None)
    chosen = chosen or next((s for s in merged if s[0] > 0), None) or (merged[-1] if merged
                                                                       else None)  # fmt: skip
    if chosen is None or chosen[1] - chosen[0] < 1e-6 * span:
        raise InputError(f"{what}: no line across its face along the direction given",
                         code="invalid")  # fmt: skip
    return [[float(v) for v in centre + s * along] for s in chosen]


def wave_port(project: Project, f, index: int, attributes: list[int], mesh: Mesh) -> dict:
    """A wave port's entry: Palace solves the face's own 2D mode problem for mode `mode`
    and makes the port matched for it; the modes are ranked by their distance to
    `target_index` (n_eff = k/k0, Palace's Target) when one is given, else to a target
    just above the port materials' bulk index, so mode 1 is the fastest; `offset` (m)
    de-embeds the S-parameters that far
    in; a direction gives a voltage path across the face (the sign of the mode fixed, its
    impedance Z_PV reported), else Palace picks the sign and no impedance comes back."""
    from puzzle.adapters.common import local_axes

    values = {k: _si(v) for k, v in f.values.items()}
    mode = values.get("mode", 1.0)
    if mode < 1 or mode != int(mode):
        raise InputError(f"the wave port on {f.selection}: mode is 1, 2, ... (1 the guide's "
                         "first)", code="invalid")  # fmt: skip
    entry: dict = {"Index": index, "Attributes": attributes, "Mode": int(mode)}
    target = values.get("target_index", 0.0)
    if target < 0:
        raise InputError(f"the wave port on {f.selection}: its target index is an effective "
                         "index k/k0 above zero (0 for Palace's own)",
                         code="invalid")  # fmt: skip
    if target > 0:  # the modes ranked by distance to it, Mode counting from the nearest
        entry["Target"] = target
    if values.get("offset"):
        if values["offset"] < 0:
            raise InputError(f"the wave port on {f.selection}: its offset moves the reference "
                             "plane into the model, so it is 0 or more",
                             code="invalid")  # fmt: skip
        entry["Offset"] = values["offset"]
    local = np.array([values.get(a, 0.0) for a in "xyz"], float)
    path = False
    if np.any(local):
        axes = local_axes(project, f)
        if axes is not None and axes.type != "cartesian":
            raise InputError(f"the wave port on {f.selection}: Palace takes a direction in "
                             "Cartesian axes only", code="unsupported")  # fmt: skip
        vector = local if axes is None else axes.rotation() @ local
        entry["VoltagePath"] = voltage_path(mesh, f.selection, vector)
        path = True
    excited = bool(values.get("excited", 0.0))
    if excited:
        entry["Excitation"] = index
    return {"selection": f.selection, "kind": "wave", "R": None, "path": path,
            "excited": excited, "entry": entry}  # fmt: skip


def _face_normal(mesh: Mesh, group: str, what: str) -> tuple[np.ndarray, np.ndarray]:
    """A flat face's unit normal, pointing into the model, and its centroid."""
    tris = _face_triangles(mesh, group)
    if not len(tris):
        raise InputError(f"{what}: no faces in the mesh", code="invalid")
    normals = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    areas = 0.5 * np.linalg.norm(normals, axis=1)
    normal = normals.sum(axis=0)
    if np.linalg.norm(normal) < 1e-12:
        raise InputError(f"{what}: its face has no area", code="invalid")
    normal /= np.linalg.norm(normal)
    unit = normals / np.maximum(2 * areas, 1e-300)[:, None]
    if np.any(np.abs(unit @ normal) < 1 - 1e-6):
        raise InputError(f"{what}: its face must be flat", code="invalid")
    centre = (areas[:, None] * tris.mean(axis=1)).sum(axis=0) / areas.sum()
    if (mesh.coords.mean(axis=0) - centre) @ normal < 0:
        normal = -normal
    return normal, centre


def floquet_port(f, index: int, attributes: list[int]) -> dict:
    """A Floquet port's entry: Palace expands the fields on its face in the unit cell's
    diffraction orders (both polarizations, up to `max_order`, 0 for Palace's own,
    capped by what the mesh resolves); an excited one sends 1 W in the specular order
    (0, 0) in its `polarization`. The incidence (`theta`, `phi`) is the cell's, written
    by `floquet_wave_vector`."""
    from puzzle.model.catalog import POLARIZATIONS

    values = {k: q.value for k, q in f.values.items()}
    code = values.get("polarization", 1.0)
    if code not in POLARIZATIONS:
        raise InputError(f"the Floquet port on {f.selection}: polarization is 1 (TE), 2 "
                         "(TM), 3 (right-hand circular) or 4 (left-hand circular)",
                         code="invalid")  # fmt: skip
    entry: dict = {"Index": index, "Attributes": attributes,
                   "IncidentPolarization": POLARIZATIONS[int(code)][0]}  # fmt: skip
    order = values.get("max_order", 0.0)
    if order < 0 or order != int(order):
        raise InputError(f"the Floquet port on {f.selection}: max_order is 0 (Palace's own) "
                         "or a whole number above it", code="invalid")  # fmt: skip
    if order:
        entry["MaxOrder"] = int(order)
    excited = bool(values.get("excited", 0.0))
    if excited:
        entry["Excitation"] = index
    return {"selection": f.selection, "kind": "floquet", "R": None, "excited": excited,
            "polarization": entry["IncidentPolarization"], "entry": entry}  # fmt: skip


def _medium_index(project: Project, comp: Component, mesh: Mesh, group: str) -> float:
    """sqrt(eps_r mu_r) of the body a port's face bounds."""
    face = set(mesh.groups[group].node_ids.tolist())
    found = []
    for a in comp.materials:
        if a.selection in mesh.groups and face <= set(mesh.groups[a.selection].node_ids.tolist()):
            m = _material(project.get(a.material, Material))
            found.append(sqrt(m["Permittivity"] * m["Permeability"]))
    if len(set(found)) != 1:
        raise InputError(f"the Floquet port on {group} must bound one body of one material "
                         "(Palace's ports face a homogeneous medium)",
                         code="invalid")  # fmt: skip
    return found[0]


def floquet_wave_vector(project: Project, comp: Component, mesh: Mesh, features: list,
                        frequency: float) -> dict:  # fmt: skip
    """The unit cell's Floquet wave vector (rad/m): the incident wave's component along
    the excited Floquet port's face, k sin(theta) (cos(phi) u + sin(phi) v), with k the
    wavenumber in the medium the port faces, theta from the port's inward normal n, u the
    first periodic pair's direction in the face and v = n × u. Written at `frequency`
    with Palace's `FloquetReferenceFrequency`, so the wave vector grows with frequency
    and the angle of incidence holds over the sweep."""
    ports = [f for f in features if f.type == "floquet_port"]
    if not ports:
        return {}
    pairs = comp.periodic_pairs()
    if len(pairs) != 2:
        raise InputError("Floquet ports close a unit cell: give the component two periodic "
                         "pairs, one per lattice direction (Model → Symmetry → Periodic "
                         "symmetry…)", code="invalid")  # fmt: skip
    angled = [f for f in ports
              if any(f.values[k].value for k in ("theta", "phi") if k in f.values)]  # fmt: skip
    if len(angled) > 1:
        raise InputError("the incidence is the cell's: give theta and phi on one Floquet port",
                         code="invalid")  # fmt: skip
    excited = [f for f in ports if "excited" in f.values and f.values["excited"].value]
    if angled and angled[0] not in excited:
        raise InputError(f"the Floquet port on {angled[0].selection}: theta and phi are the "
                         "incidence of the wave it sends, so it must be excited",
                         code="invalid")  # fmt: skip
    port = (angled or excited or ports)[0]
    theta = port.values["theta"].to_si() if "theta" in port.values else 0.0
    phi = port.values["phi"].to_si() if "phi" in port.values else 0.0
    if not 0 <= theta < np.pi / 2:
        raise InputError(f"the Floquet port on {port.selection}: theta is from 0 (along the "
                         "normal) to below 90°", code="invalid")  # fmt: skip
    # Palace's TE vector is k_t × n off normal incidence; at k_t = 0 it is taken from
    # the axis the port's normal leans least toward, which round-off in each port's own
    # normal decides (two ends of one cell got TE 90° apart, 2026-12-06). A wave vector
    # NORMAL_TILT off the normal, along phi, keeps the first: TE across the plane phi sets.
    theta = max(theta, NORMAL_TILT)
    normal, _ = _face_normal(mesh, port.selection, f"the Floquet port on {port.selection}")
    first = np.asarray(pairs[0].translation, float)
    u = first - (first @ normal) * normal
    if np.linalg.norm(u) < 1e-9 * np.linalg.norm(first):
        raise InputError("the first periodic pair's direction is along the Floquet port's "
                         "normal: the pairs repeat across the port's face",
                         code="invalid")  # fmt: skip
    u /= np.linalg.norm(u)
    v = np.cross(normal, u)
    k = 2 * np.pi * frequency / C0 * _medium_index(project, comp, mesh, port.selection)
    kt = k * np.sin(theta) * (np.cos(phi) * u + np.sin(phi) * v)
    return {"FloquetWaveVector": [float(x) for x in kt],
            "FloquetReferenceFrequency": frequency / 1e9}  # fmt: skip


def periodic(comp: Component, tags: dict) -> dict:
    """Palace's periodic pairs: each pair's target meshed as its source moved by the
    translation (`mesh.generate._periodic`); the source donates, the target receives."""
    if comp.cyclic is not None:
        raise InputError("cyclic symmetry isn't written for Palace", code="unsupported")
    return {"BoundaryPairs": [{"DonorAttributes": [tags[p.source]],
                               "ReceiverAttributes": [tags[p.target]],
                               "Translation": [float(x) for x in p.translation]}
                              for p in comp.periodic_pairs()]}  # fmt: skip


def adaptive(settings: dict, points: int) -> dict:
    """Palace's adaptive fast sweep, when its tolerance is above 0: full solves at the
    frequencies its greedy sampling picks (at most `adaptive_samples` per excitation)
    until a reduced model meets the tolerance, which then gives every frequency asked
    for. Nothing written at 0, so a plain sweep's input is unchanged."""
    tol = float(settings.get("adaptive_tolerance", 0.0) or 0.0)
    if tol <= 0:
        if settings.get("circuit_synthesis"):
            raise InputError("an equivalent circuit is built from the adaptive sweep's "
                             "reduced model: set the adaptive sweep tolerance above 0",
                             code="invalid")  # fmt: skip
        return {}
    if points < 2:
        raise InputError("an adaptive sweep needs two frequencies or more: set the "
                         "adaptive sweep tolerance to 0 for one", code="invalid")  # fmt: skip
    samples = int(settings.get("adaptive_samples", 20))
    if samples < 2:
        raise InputError("an adaptive sweep takes two samples or more", code="invalid")
    out = {"AdaptiveTol": tol, "AdaptiveMaxSamples": samples}
    if settings.get("circuit_synthesis"):
        out["AdaptiveCircuitSynthesis"] = True
    return out


def _ports_solve(problem: str, step, ports: list[dict], case: dict,
                 settings: dict | None = None) -> dict:  # fmt: skip
    """The Driven (frequency_domain) or Transient block, and what the reader needs.

    Fields are kept at about `frames` frequencies or times (0: none): a ParaView
    snapshot per saved point is the costly part of the output."""
    from puzzle.adapters.common import frequency_list, time_settings

    excited = [p["entry"]["Index"] for p in ports if p["excited"]]
    if not excited:
        raise InputError("a frequency-domain or transient study on Palace needs a port "
                         "with excited = 1", code="invalid")  # fmt: skip
    if problem == "Transient" and any(p["kind"] != "lumped" for p in ports):
        raise InputError("Palace solves wave and Floquet ports in the frequency domain only: "
                         "use a frequency-domain step, or lumped ports in time",
                         code="unsupported")  # fmt: skip
    if "time_scheme" in step.settings:
        raise InputError("Palace steps Maxwell's equations by its own generalized-alpha "
                         "scheme: leave time_scheme unset", code="unsupported")  # fmt: skip
    frames = int(step.settings.get("frames", 20))
    case.update(ports=[{k: p[k] for k in ("selection", "kind", "R", "excited")}
                       | {"path": p.get("path", False)}
                       | ({"polarization": p["polarization"]} if "polarization" in p else {})
                       for p in ports],
                excited=excited)  # fmt: skip
    linear = {"Type": "Default", "KSPType": "GMRES", "Tol": 1e-8, "MaxIts": 500}
    if problem == "Driven":
        freqs = frequency_list(step)
        every = 0 if frames <= 0 else max(1, -(-len(freqs) // frames))
        case["frequencies"] = freqs
        driven = {"Samples": [{"Type": "Point", "Freq": [f / 1e9 for f in freqs],
                               "SaveStep": every}]}  # fmt: skip
        driven |= adaptive(settings or {}, len(freqs))
        case["adaptive"] = "AdaptiveTol" in driven
        case["circuit"] = bool(driven.get("AdaptiveCircuitSynthesis"))
        if case["circuit"] and any(p["kind"] != "lumped" for p in ports):
            raise InputError("an equivalent circuit is written for lumped ports only: Palace "
                             "models a wave or Floquet port's frequency dependence with "
                             "extra states, which aren't benchmarked here",
                             code="unsupported")  # fmt: skip
        return {"Driven": driven, "Linear": linear}
    if len(excited) > 1:
        raise InputError("a transient study on Palace drives one port: set excited = 1 on "
                         "one port only", code="unsupported")  # fmt: skip
    dt, end, n = time_settings(step)
    shape = str(step.settings.get("excitation", "modulated_gaussian"))
    if shape not in EXCITATIONS:
        raise InputError(f"unknown excitation '{shape}'", code="invalid",
                         details={"excitations": list(EXCITATIONS)})  # fmt: skip
    block = {"Excitation": EXCITATIONS[shape], "MaxTime": end * 1e9, "TimeStep": dt * 1e9,
             "SaveStep": 0 if frames <= 0 else max(1, -(-n // frames))}  # fmt: skip
    wave = shape in ("modulated_gaussian", "sinusoidal")
    if wave and step.settings.get("excitation_frequency") is None:
        raise InputError(f"a {shape.replace('_', ' ')} excitation needs an "
                         "excitation_frequency (Hz)", code="invalid")  # fmt: skip
    if step.settings.get("excitation_frequency") is not None:
        block["ExcitationFreq"] = _si(step.settings["excitation_frequency"]) / 1e9
    if step.settings.get("excitation_width") is not None:
        block["ExcitationWidth"] = _si(step.settings["excitation_width"]) * 1e9
    elif shape in ("gaussian", "differentiated_gaussian", "modulated_gaussian", "smooth_step"):
        raise InputError(f"a {shape.replace('_', ' ')} excitation needs an "
                         "excitation_width (s)", code="invalid")  # fmt: skip
    return {"Transient": block, "Linear": linear}


def write(project: Project, study: Study, mesh: Mesh, workdir: Path, step, settings: dict,
          processes: int = 1) -> Path:  # fmt: skip
    comp = project.get(study.component, Component)
    if mesh.planar:
        raise InputError("2D models aren't written for Palace", code="unsupported")
    if not any(b.dim == 3 for b in mesh.blocks):
        raise InputError("Palace is written for 3D solid meshes", code="unsupported")
    solved = set(step.physics) or {ph.type for ph in comp.physics}
    if len(solved) != 1:
        raise InputError("Palace solves one physics per study", code="unsupported")
    (physics,) = solved
    problem = PROBLEMS.get((physics, step.type))
    if problem is None:
        raise InputError(f"Palace doesn't solve {step.type} {physics.replace('_', ' ')}",
                         code="unsupported")  # fmt: skip
    features = [
        f for ph in comp.physics if ph.type == physics for f in ph.features if f.type not in NATURAL
    ]  # fmt: skip  (the natural boundary: nothing written)
    for f in features:
        if f.type not in BY_PHYSICS[physics]:
            raise InputError(f"Palace doesn't write {f.type} yet", code="unsupported")
        if f.amplitude is not None or (
            f.axes is not None and f.type not in ("surface_current", "lumped_port", "wave_port")
        ):  # fmt: skip
            raise InputError(f"{f.type} takes no amplitude or local axes", code="unsupported")
    bodies = list(dict.fromkeys(a.selection for a in comp.materials))
    faces = list(dict.fromkeys(f.selection for f in features))
    cell = [g for p in comp.periodic_pairs() for g in (p.source, p.target)]  # ADR 0111
    faces += [g for g in dict.fromkeys(cell) if g not in faces]
    for g in bodies + faces:
        if g not in mesh.groups:
            raise InputError(f"no selection '{g}' in the mesh")
    _disjoint(mesh, bodies, "material")
    _disjoint(mesh, faces, "boundary condition")
    names = safe_names(bodies + faces)
    workdir.mkdir(parents=True, exist_ok=True)
    tags = write_med(mesh, workdir / "mesh.msh", names, msh_version=2.2)
    np.savez(workdir / "nodes.npz", ids=mesh.node_ids, coords=mesh.coords)

    materials = []
    for a in comp.materials:
        entry = _material(project.get(a.material, Material), problem == "Magnetostatic")
        materials.append({"Attributes": [tags[a.selection]], **entry})
    boundaries: dict = {}
    terminals: list[float] = []  # each terminal's potential (V), in Palace's order
    currents: list[float] = []  # each surface current's current (A), in Palace's order
    ports: list[dict] = []  # each port, lumped or wave (one numbering): selection, excited
    for f in features:
        attr = [tags[f.selection]]
        if f.type == "lumped_port":
            ports.append(lumped_port(project, f, len(ports) + 1, attr))
            boundaries.setdefault("LumpedPort", []).append(ports[-1]["entry"])
        elif f.type == "wave_port":
            ports.append(wave_port(project, f, len(ports) + 1, attr, mesh))
            boundaries.setdefault("WavePort", []).append(ports[-1]["entry"])
        elif f.type == "floquet_port":
            _face_normal(mesh, f.selection, f"the Floquet port on {f.selection}")  # flat
            ports.append(floquet_port(f, len(ports) + 1, attr))
            boundaries.setdefault("FloquetPort", []).append(ports[-1]["entry"])
        elif f.type == "surface_current":
            currents.append(_si(f.values["I"]) if "I" in f.values else 1.0)
            boundaries.setdefault("SurfaceCurrent", []).append(
                {"Index": len(currents), "Attributes": attr,
                 **surface_direction(project, f)})  # fmt: skip
        elif f.type == "magnetic_insulation":
            boundaries.setdefault("PEC", {"Attributes": []})["Attributes"] += attr
        elif f.type == "ground":
            boundaries.setdefault("Ground", {"Attributes": []})["Attributes"] += attr
        elif f.type == "electric_potential":
            terminals.append(_si(f.values["V"]) if "V" in f.values else 0.0)
            boundaries.setdefault("Terminal", []).append(
                {"Index": len(terminals), "Attributes": attr}
            )
        elif f.type == "perfect_conductor":
            boundaries.setdefault("PEC", {"Attributes": []})["Attributes"] += attr
        elif f.type == "absorbing_boundary":
            boundaries.setdefault("Absorbing", {"Attributes": [], "Order": 1})["Attributes"] += attr
        else:  # surface_impedance: a conducting wall's skin, sigma (S/m) and thickness
            sigma = _si(f.values["sigma"]) if "sigma" in f.values else 0.0
            if sigma <= 0:
                raise InputError("a conducting wall needs a conductivity above zero",
                                 code="invalid")  # fmt: skip
            wall = {"Attributes": attr, "Conductivity": sigma}
            if "mu_r" in f.values:
                wall["Permeability"] = _si(f.values["mu_r"])
            thickness = _si(f.values["thickness"]) if "thickness" in f.values else 0.0
            if thickness > 0:
                wall["Thickness"] = thickness
            boundaries.setdefault("Conductivity", []).append(wall)

    if problem != "Driven" and (float(settings.get("adaptive_tolerance", 0.0) or 0.0) > 0
                                or settings.get("circuit_synthesis")):  # fmt: skip
        raise InputError("the adaptive sweep and its equivalent circuit are a "
                         "frequency-domain study's: turn them off here",
                         code="unsupported")  # fmt: skip
    solver: dict = {"Order": int(settings["order"])}
    case: dict = {"step": step.type, "problem": problem}
    if comp.periodic_pairs() or any(f.type == "floquet_port" for f in features):
        if problem != "Driven":  # cyclic.check says so first; here for a direct call
            raise InputError("a periodic unit cell is written for Palace's frequency-domain "
                             "studies only", code="unsupported")  # fmt: skip
        from puzzle.adapters.common import frequency_list

        boundaries["Periodic"] = periodic(comp, tags) | floquet_wave_vector(
            project, comp, mesh, features, frequency_list(step)[0]
        )
    if ports and problem == "Eigenmode":
        if any(p["kind"] != "lumped" for p in ports):
            raise InputError("wave and Floquet ports in an eigenmode study aren't written for "
                             "Palace (a matched port takes every wave: use a lumped port, or "
                             "a frequency-domain step)", code="unsupported")  # fmt: skip
        for p in ports:  # a load on the modes, never driven: each its own external Q
            p["entry"].pop("Excitation", None)
        case["ports"] = [{"selection": p["selection"], "kind": p["kind"], "R": p["R"]}
                         for p in ports]  # fmt: skip
    if problem in ("Driven", "Transient"):
        solver.update(_ports_solve(problem, step, ports, case, settings))
    elif problem == "Eigenmode":
        modes = int(step.settings.get("modes", 6))
        target = lowest_frequency(project, comp, mesh, step)
        solver["Eigenmode"] = {"N": modes, "Tol": float(settings["tolerance"]),
                               "Target": target / 1e9, "Save": modes}  # fmt: skip
        solver["Linear"] = {"Type": "Default", "KSPType": "GMRES", "Tol": 1e-8, "MaxIts": 500}
        case["modes"] = modes
    elif problem == "Magnetostatic":  # each source at unit current, the others open
        if not currents:
            raise InputError("a magnetostatic study on Palace needs a surface current on at "
                             "least one face (coils as bodies are Elmer's and FEniCSx's)",
                             code="invalid")  # fmt: skip
        solver["Magnetostatic"] = {"Save": len(currents)}
        # 1e-8 as Palace's own rings example: the curl-curl system is only semi-definite,
        # and CG asked for 1e-12 reached 6e-7 then diverged to 1e7 (the coax, 2026-12-05)
        solver["Linear"] = {"Type": "AMS", "KSPType": "CG", "Tol": 1e-8, "MaxIts": 1000}
        case["currents"] = currents
    else:  # Electrostatic: each terminal at 1 V, the others and Ground at 0
        if not terminals:
            raise InputError("an electrostatic study on Palace needs an electric potential "
                             "on at least one face", code="invalid")  # fmt: skip
        solver["Electrostatic"] = {"Save": len(terminals)}
        solver["Linear"] = {"Type": "Default", "KSPType": "CG", "Tol": 1e-12, "MaxIts": 1000}
        case["terminals"] = terminals
    document = {
        "Problem": {"Type": problem, "Verbose": 2, "Output": OUTPUT},
        "Model": {"Mesh": "mesh.msh", "L0": 1.0},
        "Domains": {"Materials": materials},
        "Boundaries": boundaries,
        "Solver": solver,
    }
    (workdir / "config.json").write_text(json.dumps(document, indent=1), encoding="utf-8",
                                         newline="\n")  # fmt: skip
    run = ["set -e", f"palace -np {max(1, processes)} config.json"]
    (workdir / "run.sh").write_text("\n".join(run) + "\n", encoding="utf-8", newline="\n")
    (workdir / "palace-case.json").write_text(json.dumps(case), encoding="utf-8")
    return workdir / "run.sh"
