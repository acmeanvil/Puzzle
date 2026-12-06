"""Palace's input (ADR 0111 step 3): `config.json`, `mesh.msh` (Gmsh 2.2, the format
MFEM reads; groups as physical tags, which Palace names `Attributes`) and `run.sh`.

Everything SI: the mesh is in metres (`Model.L0` = 1), frequencies in Hz but for
Palace's own GHz. Each element carries one attribute, so the bodies the materials are
assigned to must not overlap, nor the faces of the boundary conditions. A face left
without a condition is a perfect magnetic wall (the natural boundary), as in Palace.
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
WAVES = frozenset({"perfect_conductor", "surface_impedance", "absorbing_boundary"})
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
            ("electrostatics", "stationary"): "Electrostatic",
            ("magnetic_fields", "stationary"): "Magnetostatic"}  # fmt: skip
NATURAL = frozenset({"symmetry", "magnetic_symmetry"})  # nothing written
OUTPUT = "postpro"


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
        raise InputError(f"the surface current on {f.selection} needs a direction",
                         code="invalid")  # fmt: skip
    axes = local_axes(project, f)
    if axes is not None and axes.type != "cartesian":
        raise InputError(f"the surface current on {f.selection}: Palace takes a direction "
                         "in Cartesian axes only", code="unsupported")  # fmt: skip
    vector = local if axes is None else axes.rotation() @ local
    return {"Direction": [float(v) for v in vector / np.linalg.norm(vector)]}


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
        if f.amplitude is not None or (f.axes is not None and f.type != "surface_current"):
            raise InputError(f"{f.type} takes no amplitude or local axes", code="unsupported")
    bodies = list(dict.fromkeys(a.selection for a in comp.materials))
    faces = list(dict.fromkeys(f.selection for f in features))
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
    for f in features:
        attr = [tags[f.selection]]
        if f.type == "surface_current":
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

    solver: dict = {"Order": int(settings["order"])}
    case: dict = {"step": step.type, "problem": problem}
    if problem == "Eigenmode":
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
