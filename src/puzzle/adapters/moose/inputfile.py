"""MOOSE's input (ADR 0111 step 2): `job.i` in its block format, `mesh.msh` (Gmsh, its
groups named G1, G2, ... so blocks and side sets have safe names) and `run.sh`.

One physics per input so far, as the single-physics adapters: static structural (small
strain, or finite strain under large deflection), steady and transient heat. Everything
SI. Stresses are projected to the nodes by MOOSE (`material_output_family = LAGRANGE`),
reactions saved from the stress divergence's residual (`save_in`), as CalculiX's RF:
the force the supports put on the body.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from puzzle.adapters.common import (
    InputError,
    initial_temperature,
    surface_area,
    thermal_tables,
    time_settings,
)
from puzzle.mesh.med import safe_names, write_med
from puzzle.mesh.mesh import Mesh
from puzzle.model.schema import Component, Material, Project, Study

JOB = "job"
SOLID = frozenset({"fixed", "displacement", "force", "pressure"})
HEAT = frozenset({"temperature", "heat_flux", "convection"})
FEATURES = SOLID | HEAT
SECOND = {"tet10", "hex20", "hex27", "wedge15", "pyramid13", "tri6", "quad8", "quad9"}
SCHEMES = {"backward_euler": "implicit-euler", "bdf2": "bdf2", "crank_nicolson": "crank-nicolson"}
STRESS = ("xx", "yy", "zz", "xy", "yz", "xz")


def _number(x: float) -> str:
    return f"{x:.12g}"


class Hit:
    """MOOSE's block format, written one block at a time."""

    def __init__(self) -> None:
        self.lines: list[str] = []
        self.depth = 0

    def section(self, name: str) -> Hit:
        self.lines.append("  " * self.depth + f"[{name}]")
        self.depth += 1
        return self

    def close(self) -> Hit:
        self.depth -= 1
        self.lines.append("  " * self.depth + "[]")
        return self

    def set(self, **values) -> Hit:
        for key, value in values.items():
            if isinstance(value, bool):
                value = "true" if value else "false"
            elif isinstance(value, float):
                value = _number(value)
            elif isinstance(value, (list, tuple)):
                value = "'" + " ".join(_number(v) if isinstance(v, float) else str(v)
                                       for v in value) + "'"  # fmt: skip
            self.lines.append("  " * self.depth + f"{key} = {value}")
        return self

    def block(self, name: str, **values) -> Hit:
        return self.section(name).set(**values).close()

    def text(self) -> str:
        return "\n".join(self.lines) + "\n"


def _order(mesh: Mesh) -> str:
    solid = [b for b in mesh.blocks if b.dim == 3]
    if not solid:
        raise InputError("MOOSE is written for 3D solid meshes so far", code="unsupported")
    return "SECOND" if all(b.element in SECOND for b in solid) else "FIRST"


def _properties(m: Material) -> dict[str, float]:
    return {k: q.to_si() for k, q in m.properties.items()}


def _need(m: Material, p: dict[str, float], *keys: str) -> list[float]:
    missing = [k for k in keys if k not in p]
    if missing:
        raise InputError(f"material '{m.name}' is missing {', '.join(missing)}")
    return [p[k] for k in keys]


def write(project: Project, study: Study, mesh: Mesh, workdir: Path, step, processes: int = 1
          ) -> Path:  # fmt: skip
    comp = project.get(study.component, Component)
    if mesh.planar:
        raise InputError("2D models aren't written for MOOSE yet", code="unsupported")
    solved = set(step.physics) or {ph.type for ph in comp.physics}
    if len(solved) != 1:
        raise InputError("MOOSE solves one physics per study so far (couplings come with "
                         "ADR 0111 step 4)", code="unsupported")  # fmt: skip
    (physics,) = solved
    features = [f for ph in comp.physics if ph.type == physics for f in ph.features]
    allowed = SOLID if physics == "solid_mechanics" else HEAT
    for f in features:
        if f.type not in allowed:
            raise InputError(f"MOOSE doesn't write {f.type} yet", code="unsupported")
        if f.amplitude is not None or f.axes is not None:
            raise InputError(f"MOOSE writes {f.type} without an amplitude or local axes so far",
                             code="unsupported")  # fmt: skip
    groups = list(dict.fromkeys([a.selection for a in comp.materials]
                                + [f.selection for f in features]))  # fmt: skip
    for g in groups:
        if g not in mesh.groups:
            raise InputError(f"no selection '{g}' in the mesh")
    names = safe_names(groups)
    workdir.mkdir(parents=True, exist_ok=True)
    write_med(mesh, workdir / "mesh.msh", {g: names[g] for g in groups})
    np.savez(workdir / "nodes.npz", ids=mesh.node_ids, coords=mesh.coords)

    hit = Hit()
    hit.section("Mesh").block("file", type="FileMeshGenerator", file="mesh.msh").close()
    order = _order(mesh)
    if physics == "solid_mechanics":
        _solid(hit, project, comp, step, features, mesh, names, order)
    elif physics == "heat_transfer":
        _heat(hit, project, comp, step, features, names, order)
    else:
        raise InputError(f"MOOSE doesn't solve {physics} yet", code="unsupported")
    hit.section("Outputs").set(exodus=True, csv=True, print_linear_residuals=False).close()
    (workdir / f"{JOB}.i").write_text(hit.text(), encoding="utf-8", newline="\n")
    run = ["set -e"]
    exe = f"combined-opt -i {JOB}.i --color off"
    run.append(f"mpiexec -n {processes} {exe}" if processes > 1 else exe)
    (workdir / "run.sh").write_text("\n".join(run) + "\n", encoding="utf-8", newline="\n")
    (workdir / "moose.json").write_text(
        json.dumps({"physics": physics, "step": step.type}), encoding="utf-8"
    )
    return workdir / "run.sh"


def _solver(hit: Hit, nonlinear: bool) -> None:
    hit.set(solve_type="NEWTON",
            petsc_options_iname="'-pc_type -pc_factor_mat_solver_type'",
            petsc_options_value="'lu mumps'",
            nl_rel_tol=1e-8, nl_abs_tol=1e-12, l_tol=1e-10,
            nl_max_its=50 if nonlinear else 10)  # fmt: skip


def _solid(hit: Hit, project, comp, step, features, mesh, names, order) -> None:
    if step.type != "stationary":
        raise InputError(f"MOOSE writes static structural steps so far, not {step.type}",
                         code="unsupported")  # fmt: skip
    large = bool(step.settings.get("geometric_nonlinearity", False))
    axes = ("x", "y", "z")
    hit.section("GlobalParams").set(displacements="'disp_x disp_y disp_z'").close()
    hit.section("Variables")
    for a in axes:
        hit.block(f"disp_{a}", order=order, family="LAGRANGE")
    hit.close().section("AuxVariables")
    for a in axes:
        hit.block(f"force_{a}", order=order, family="LAGRANGE")
    hit.close()
    hit.section("Physics").section("SolidMechanics").section("QuasiStatic").section("all")
    hit.set(strain="FINITE" if large else "SMALL", add_variables=False,
            save_in="'force_x force_y force_z'",
            generate_output="'" + " ".join(f"stress_{c}" for c in STRESS) + "'",
            material_output_family="LAGRANGE", material_output_order=order)  # fmt: skip
    hit.close().close().close().close()
    hit.section("Materials")
    for i, a in enumerate(comp.materials, start=1):
        m = project.get(a.material, Material)
        if m.models.used():
            raise InputError(f"material '{m.name}': MOOSE writes elastic materials so far",
                             code="unsupported")  # fmt: skip
        e, nu = _need(m, _properties(m), "youngs_modulus", "poissons_ratio")
        hit.block(f"elasticity{i}", type="ComputeIsotropicElasticityTensor",
                  block=names[a.selection], youngs_modulus=e, poissons_ratio=nu)  # fmt: skip
        hit.block(f"stress{i}", type="ComputeFiniteStrainElasticStress" if large
                  else "ComputeLinearElasticStress", block=names[a.selection])  # fmt: skip
    hit.close()
    hit.section("BCs")
    for k, f in enumerate(features, start=1):
        where = names[f.selection]
        if f.type == "fixed":
            for a in axes:
                hit.block(f"bc{k}_{a}", type="DirichletBC", variable=f"disp_{a}",
                          boundary=where, value=0.0)  # fmt: skip
        elif f.type == "displacement":
            for a in axes:
                if a in f.values:
                    hit.block(f"bc{k}_{a}", type="DirichletBC", variable=f"disp_{a}",
                              boundary=where, value=f.values[a].to_si())  # fmt: skip
        elif f.type == "force":  # spread as a traction over the face's area
            area = surface_area(mesh.groups[f.selection], mesh)
            for a in axes:
                value = f.values[a].to_si() if a in f.values else 0.0
                if value:
                    hit.block(f"bc{k}_{a}", type="NeumannBC", variable=f"disp_{a}",
                              boundary=where, value=value / area)  # fmt: skip
    pressures = [(k, f) for k, f in enumerate(features, start=1) if f.type == "pressure"]
    if pressures:  # the Pressure action: one BC per displacement, against the outward normal
        hit.section("Pressure")
        for k, f in pressures:
            hit.block(f"bc{k}", boundary=names[f.selection], factor=f.values["p"].to_si(),
                      use_displaced_mesh=large)  # fmt: skip
        hit.close()
    hit.close()
    hit.section("Executioner").set(type="Steady")
    _solver(hit, large)
    hit.close()


def _heat(hit: Hit, project, comp, step, features, names, order) -> None:
    heat = next(ph for ph in comp.physics if ph.type == "heat_transfer")
    transient = step.type == "transient"
    if step.type not in ("stationary", "transient"):
        raise InputError(f"MOOSE writes steady and transient heat so far, not {step.type}",
                         code="unsupported")  # fmt: skip
    t0 = initial_temperature(heat)
    hit.section("Variables").block("temperature", order=order, family="LAGRANGE",
                                initial_condition=t0).close()  # fmt: skip
    hit.section("Kernels").block("conduction", type="HeatConduction", variable="temperature")
    if transient:
        hit.block("storage", type="HeatConductionTimeDerivative", variable="temperature")
    hit.close().section("Materials")
    for i, a in enumerate(comp.materials, start=1):
        m = project.get(a.material, Material)
        if thermal_tables(m, comp):
            raise InputError(
                f"material '{m.name}': MOOSE takes single values so far; set the physics' "
                "temperature_dependent_materials to false", code="unsupported")  # fmt: skip
        if m.models.anisotropic_conductivity is not None:
            raise InputError(f"material '{m.name}': anisotropic conductivity isn't written "
                             "for MOOSE yet", code="unsupported")  # fmt: skip
        p = _properties(m)
        (k,) = _need(m, p, "thermal_conductivity")
        values = {"thermal_conductivity": k}
        if transient:
            rho, cp = _need(m, p, "density", "specific_heat")
            values["specific_heat"] = cp
            hit.block(f"density{i}", type="GenericConstantMaterial", block=names[a.selection],
                      prop_names="density", prop_values=rho)  # fmt: skip
        hit.block(f"conduction{i}", type="HeatConductionMaterial", block=names[a.selection],
                  **values)  # fmt: skip
    hit.close().section("BCs")
    for k, f in enumerate(features, start=1):
        where = names[f.selection]
        if f.type == "temperature":
            hit.block(f"bc{k}", type="DirichletBC", variable="temperature", boundary=where,
                      value=f.values["T"].to_si())  # fmt: skip
        elif f.type == "heat_flux":  # into the body: k dT/dn (outward) = q
            hit.block(f"bc{k}", type="NeumannBC", variable="temperature", boundary=where,
                      value=f.values["q"].to_si())  # fmt: skip
        elif f.type == "convection":
            hit.block(f"bc{k}", type="ConvectiveHeatFluxBC", variable="temperature",
                      boundary=where, T_infinity=f.values["T_inf"].to_si(),
                      heat_transfer_coefficient=f.values["h"].to_si())  # fmt: skip
    hit.close()
    hit.section("Executioner").set(type="Transient" if transient else "Steady")
    if transient:
        dt, end, _n = time_settings(step)
        scheme = step.settings.get("time_scheme", "backward_euler")
        if scheme not in SCHEMES:
            raise InputError(f"MOOSE writes {', '.join(SCHEMES)} time schemes, not {scheme}",
                             code="unsupported")  # fmt: skip
        hit.set(scheme=SCHEMES[scheme], dt=dt, end_time=end, dtmin=dt / 1e6)
    _solver(hit, False)
    hit.close()
