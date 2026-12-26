"""Write an Elmer solver input file (.sif) and its mesh from a study.

Feature values follow the same names as the CalculiX adapter: displacement x/y/z,
force x/y/z (total, applied as a uniform traction), pressure p (positive pushes into
the surface), temperature T, heat_flux q (positive into the body), convection h and
T_inf, electric_potential V, ground, surface_charge rho_s (C/m^2). Magnetostatics: a
coil_current I (total, A) on a conductor body, entering through its coil_start face and
leaving through coil_end; magnetic_insulation keeps the flux tangential. Everything is SI.
Files are written with LF line endings even on Windows, where Elmer runs in a Linux
container; its shell scripts need LF there.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import numpy as np

from puzzle.adapters.common import (
    BODY_LOADS,
    CURRENTS,
    ELECTROSTATIC,
    HEAT_SOURCES,
    MAGNETIC,
    STIFFNESS,
    STRUCTURAL,
    THERMAL,
    InputError,
    as_planar,
    body_load,
    body_load_on_material,
    check_contacts,
    check_dynamics,
    check_planar_heat_thickness,
    cylindrical_expressions,
    frequency_list,
    globalize,
    initial_temperature,
    load_area,
    local_axes,
    rayleigh,
    refuse_expansion_tables,
    refuse_large_deflection,
    refuse_line_bodies,
    remote_load,
    remote_values,
    rigid_motion,
    surface_area,
    thermal_tables,
    time_scheme,
    time_settings,
)
from puzzle.adapters.elmer import magnetics
from puzzle.adapters.elmer.meshfiles import ElmerMesh, write_mesh
from puzzle.mesh.mesh import Mesh
from puzzle.model.schema import Component, Feature, Material, Project, Study

MESH_DIR = "mesh"
EPSILON_0 = 8.8541878128e-12  # F/m, CODATA 2018
OUTPUT = "case"
TIMES = "puzzle-times.txt"  # output time of each case_t*.vtu, in order
ROOM_K = 293.15
JOULE = {"electric_currents", "heat_transfer"}  # solved together: Joule heating


def _iterative(method: str, preconditioner: str, tolerance: float) -> list[str]:
    return [
        '  Linear System Solver = "Iterative"',
        f"  Linear System Iterative Method = {method}",
        f"  Linear System Preconditioning = {preconditioner}",
        "  Linear System Max Iterations = 5000",
        f"  Linear System Convergence Tolerance = {tolerance:g}",
        "  Linear System Residual Output = 50",
    ]


DIRECT = ["  Linear System Solver = Direct", "  Linear System Direct Method = Umfpack"]


RESTART = "puzzle-temperature.result"  # a transferred temperature field, as a restart
THERMAL_ZZ = "puzzle-thermal-zz.json"  # plane strain: σz's thermal part, added back on reading


def write_case(
    project: Project, study: Study, mesh: Mesh, workdir: Path, inputs=()
) -> tuple[Path, ElmerMesh]:
    comp = project.get(study.component, Component)
    as_planar(mesh, comp)
    if mesh.planar:
        _refuse_in_2d(comp)
    check_contacts(comp, set(), "Elmer")
    refuse_line_bodies(mesh, "Elmer")
    refuse_large_deflection(study.solve_steps(), "Elmer")
    steps = study.solve_steps()
    if len(steps) != 1:
        raise InputError("the Elmer adapter runs studies with exactly one solve step for now")
    step = steps[0]
    solved = set(step.physics) or {p.type for p in comp.physics}
    if "heat_transfer" in solved:
        check_planar_heat_thickness(comp, "Elmer")
    allowed = {
        "solid_mechanics": ("stationary", "modal", "transient", "frequency_domain"),
        "heat_transfer": ("stationary", "transient"),
        "electrostatics": ("stationary",),
        "magnetic_fields": ("stationary", "frequency_domain", "transient"),  # ADR 0047
        "electric_currents": ("stationary",),  # ADR 0111: StatCurrentSolve
    }
    # ADR 0111: direct current heating its conductor, both in one run (StatCurrentSolve
    # then HeatSolve, the Joule heating as HeatSolve's source)
    joule = solved == JOULE
    if joule and "joule_heating" not in comp.couplings:
        raise InputError(
            "electric currents and heat transfer in one step need the component's "
            "joule_heating coupling; add it, or solve each in its own study",
            code="unsupported",
        )
    if joule and step.type != "stationary":
        raise InputError("Elmer solves Joule heating in stationary steps so far",
                         code="unsupported")  # fmt: skip
    if not joule and (len(solved) != 1 or next(iter(solved)) not in allowed):
        raise InputError(
            f"the Elmer adapter solves one of {sorted(allowed)} at a time for now "
            f"(or electric currents with heat transfer), not {sorted(solved)}"
        )
    if not joule and step.type not in allowed[next(iter(solved))]:
        raise InputError(f"the Elmer adapter does not run {step.type} {sorted(solved)} steps yet")
    transient = step.type == "transient"
    harmonic = step.type == "frequency_domain"  # ADR 0041: a scan, one frequency each
    if solved == {"solid_mechanics"} and (transient or harmonic):
        _check_dynamics(step)
    damping = rayleigh(study) if solved == {"solid_mechanics"} else None

    own = {
        "solid_mechanics": STRUCTURAL,
        "heat_transfer": THERMAL | HEAT_SOURCES,
        "electrostatics": ELECTROSTATIC,
        "magnetic_fields": MAGNETIC,
        "electric_currents": CURRENTS,
    }
    features = [
        f for ph in comp.physics if ph.type in solved for f in ph.features if f.type in own[ph.type]
    ]
    if step.type == "modal":  # constraints and springs: the rest is load
        features = [f for f in features if f.type in STIFFNESS]
    if solved == {"magnetic_fields"}:  # ADR 0090 EDDY-1: simplices only
        from puzzle.adapters.eddy import check_shapes

        check_shapes(mesh, "Elmer")
    if solved == {"magnetic_fields"} and mesh.planar:  # ADR 0047 item 7, ADR 0048
        lines, emesh = magnetics.write_axisymmetric(project, comp, step, features, mesh,
                                                    workdir, write_mesh, _time_block)  # fmt: skip
        freqs = frequency_list(step) if harmonic else [1.0]
        (workdir / MESH_DIR / TIMES).write_text(
            "\n".join(f"{t:.12g}" for t in freqs) + "\n", encoding="utf-8", newline="\n"
        )
        sif = workdir / f"{OUTPUT}.sif"
        sif.write_text(
            with_settings("\n".join(lines) + "\n", study, step), encoding="utf-8", newline="\n"
        )
        np.save(workdir / MESH_DIR / "puzzle-node-coords.npy", mesh.coords)
        return sif, emesh
    if solved == {"magnetic_fields"} and magnetics.needed(step, features):  # ADR 0047
        lines, emesh = magnetics.write(project, comp, step, features, mesh, workdir,
                                       write_mesh, _time_block)  # fmt: skip
        freqs = (frequency_list(step) if harmonic else magnetics.transient_times(step)
                 if transient else [1.0])  # fmt: skip
        (workdir / MESH_DIR / TIMES).write_text(
            "\n".join(f"{t:.12g}" for t in freqs) + "\n", encoding="utf-8", newline="\n"
        )
        sif = workdir / f"{OUTPUT}.sif"
        sif.write_text(
            with_settings("\n".join(lines) + "\n", study, step), encoding="utf-8", newline="\n"
        )
        return sif, emesh
    # Coil currents act on bodies; every other feature is a boundary condition.
    coils = [f for f in features if f.type == "coil_current"]
    if len(coils) > 1 or (solved == {"magnetic_fields"} and not coils):
        raise InputError("the Elmer adapter solves magnetic fields driven by one coil for now")
    features = [f for f in features if f.type != "coil_current"]
    # Body loads (ADR 0037) act on bodies, as body forces; the rest are boundaries.
    # ADR 0044: a force density, no density; ADR 0047: a heat source per volume
    per_volume = BODY_LOADS | {"body_force"} | HEAT_SOURCES
    loads = globalize(project, [f for f in features if f.type in per_volume])  # ADR 0049
    for f in loads:
        body_load_on_material(comp, f, "Elmer")
    features = globalize(project, [f for f in features if f.type not in per_volume])
    boundary_names = list(dict.fromkeys(f.selection for f in features))
    body_names = [a.selection for a in comp.materials]
    if not body_names:
        raise InputError(f"component '{comp.name}' has no material assignments")
    coil_bodies = {f.selection for f in coils}
    if coil_bodies - set(body_names):
        raise InputError(
            f"a coil current must be on a body with a material, not {sorted(coil_bodies)}"
        )
    emesh = write_mesh(mesh, workdir / MESH_DIR, body_names, boundary_names)
    thermal_load = next((i.field for i in inputs if i.field.name == "temperature"), None)
    restart = []
    variables: list[tuple[str, np.ndarray]] = []
    if thermal_load is not None:
        if solved != {"solid_mechanics"} or step.type != "stationary":
            raise InputError(
                "a temperature load applies to static structural steps", code="unsupported"
            )
        missing = np.setdiff1d(emesh.node_ids, thermal_load.ids)
        if missing.size:  # Field.at gives a neighbour's value for an id it lacks
            raise InputError(
                f"Elmer takes a temperature load on every node of the model, and this one "
                f"leaves {missing.size} of {emesh.node_ids.size} out (a body temperature on "
                "bodies only, or a transfer onto the whole component)",
                code="unsupported",
            )
        variables.append(("temperature", thermal_load.at(emesh.node_ids)[:, 0]))
    fielded = _field_variables(features + loads, inputs, emesh, variables)  # ADR 0044
    if variables:
        _write_restart(workdir / MESH_DIR / RESTART, variables, transient)
        restart = [f'  Restart File = "{RESTART}"', "  Restart Position = 1"]

    out = [
        "Header",
        "  CHECK KEYWORDS Warn",
        f'  Mesh DB "." "{MESH_DIR}"',
        "End",
        "",
        "Simulation",
        "  Max Output Level = 5",
        f"  Coordinate System = {COORDINATES[comp.dimension]}",
        *_time_block(step, structural=solved == {"solid_mechanics"}),
        *restart,
        "End",
        "",
        "Constants",
        "  Stefan Boltzmann = 5.670374419e-08",
        f"  Permittivity Of Vacuum = {EPSILON_0}",
        "End",
        "",
    ]
    forces: list[list[str]] = []  # body force blocks for body loads, in body order
    (workdir / MESH_DIR / THERMAL_ZZ).unlink(missing_ok=True)
    tabled = False  # a material's temperature tables make the heat equation nonlinear
    for i, assignment in enumerate(comp.materials, start=1):
        conductor = assignment.selection in coil_bodies
        out += [f"Body {i}", f"  Target Bodies(1) = {i}", f"  Equation = {2 - conductor}"]
        out.append(f"  Material = {i}")
        if conductor:
            out.append("  Body Force = 1")
        mine = [f for f in loads if f.selection == assignment.selection]
        if mine or joule:
            material = project.get(assignment.material, Material)
            forces.append(_joule_source(mine, material) if joule
                          else _body_force(mine, material, fielded))  # fmt: skip
            out.append(f"  Body Force = {len(forces)}")
        if "heat_transfer" in solved:
            out.append("  Initial Condition = 1")
        out += ["End", ""]
        material = project.get(assignment.material, Material)
        tables = thermal_tables(material, comp) if "heat_transfer" in solved else {}
        tabled = tabled or bool(tables)
        out += _material(i, material, solved, tables)
        if damping is not None:  # C = alpha M + beta K, in the Material block
            out[-2:-2] = [
                "  Rayleigh Damping = Logical True",
                f"  Rayleigh Damping Alpha = Real {damping[0]:.10g}",
                f"  Rayleigh Damping Beta = Real {damping[1]:.10g}",
            ]
        if thermal_load is not None:  # thermal strain alpha (T - T_ref) in StressSolve
            refuse_expansion_tables(material, comp, "Elmer")  # ADR 0117
            alpha = material.properties.get("thermal_expansion")
            if alpha is None:
                raise InputError(f"a temperature load needs thermal_expansion on '{material.name}'")
            coefficient = alpha.to_si()
            if (
                mesh.planar
                and comp.dimension == "2d_planar"
                and comp.planar_model != "plane_stress"
            ):
                # ADR 0048: Elmer's plane strain leaves out the out-of-plane thermal strain
                # (εz = 0 holds α ΔT there, which adds ν α ΔT in the plane): its stresses
                # came out 1 / (1 + ν) of the closed form, so α (1 + ν) is written.
                coefficient *= 1 + material.properties["poissons_ratio"].to_si()
                # Its σz leaves the thermal part out too: the reader takes E α (T - T_ref)
                # off it (`elmer.THERMAL_ZZ`), one material's E α for the whole model.
                e_alpha = material.properties["youngs_modulus"].to_si() * alpha.to_si()
                zz = workdir / MESH_DIR / THERMAL_ZZ
                if zz.exists() and json.loads(zz.read_text(encoding="utf-8"))["e_alpha"] != e_alpha:
                    raise InputError(
                        "a temperature load in plane strain on Elmer takes materials of one "
                        "E α so far",
                        code="unsupported",
                    )
                zz.write_text(
                    json.dumps({"e_alpha": e_alpha, "reference": _reference(comp)}),
                    encoding="utf-8",
                    newline="\n",
                )
            out[-2:-2] = [  # inside the Material block, before its End
                f"  Heat Expansion Coefficient = {coefficient:.10g}",
                f"  Reference Temperature = {_reference(comp):.10g}",
            ]
    if "heat_transfer" in solved:
        heat = next(ph for ph in comp.physics if ph.type == "heat_transfer")
        out += [
            "Initial Condition 1",
            f"  Temperature = {initial_temperature(heat):.10g}",
            "End",
            "",
        ]

    solvers = _solvers(step, solved, coils, dofs=2 if mesh.planar else 3, nonlinear=tabled)
    degree = _p_element(comp, mesh, solved, step)  # ADR 0082: Element = "p:2"
    if degree:
        solvers[0].insert(3, f'  Element = "{degree}"')
    if solved == {"magnetic_fields"}:
        # Conductors also run the coil solver; everything else only the field solvers.
        out += ["Equation 1", "  Active Solvers(3) = 1 2 3", "End", ""]
        out += ["Equation 2", "  Active Solvers(2) = 2 3", "End", ""]
        out += ["Body Force 1", '  Electric Potential = Equals "CoilPot"', "End", ""]
    else:
        # ADR 0048: a planar structure is plane strain unless Plane Stress is set.
        plane = (
            ["  Plane Stress = True"]
            if comp.dimension == "2d_planar"
            and comp.planar_model == "plane_stress"
            and solved == {"solid_mechanics"}
            else []
        )
        # every solver on every body (two with Joule heating: the current, then the heat)
        active = (
            f"  Active Solvers({len(solvers)}) = {' '.join(map(str, range(1, len(solvers) + 1)))}"
        )
        out += ["Equation 1", active, *plane, "End", ""]
        out += ["Equation 2", active, *plane, "End", ""]
        for k, block in enumerate(forces, start=1):
            out += [f"Body Force {k}", *block, "End", ""]
    for number, block in enumerate(solvers, start=1):
        out += [f"Solver {number}", *block, "End", ""]
    out += [
        f"Solver {len(solvers) + 1}",
        f"  Exec Solver = {'After Timestep' if transient or harmonic else 'After Simulation'}",
        '  Equation = "Result Output"',
        '  Procedure = "ResultOutputSolve" "ResultOutputSolver"',
        f'  Output File Name = "{OUTPUT}"',
        # ADR 0023 `output_every`: run as a solver, the output is written after every
        # time step unless its own Exec Intervals say otherwise (Simulation's Output
        # Intervals only govern the .result file); the reader checks the count.
        *(magnetics._at_outputs(step) if transient else []),
        "  Vtu Format = True",
        "  Ascii Output = True",
        *(['  Eigen Vector Component = String "complex"'] if harmonic else []),
        "End",
        "",
    ]
    from puzzle.model.schema import Amplitude

    amplitudes = {
        f.amplitude: project.get(f.amplitude, Amplitude).points for f in features if f.amplitude
    }
    _oblique_planes_apart(features, mesh)
    for name in boundary_names:
        out += _boundary(
            emesh.boundaries[name],
            name,
            [f for f in features if f.selection == name],
            mesh,
            amplitudes,
            {f.selection: local_axes(project, f) for f in features if f.axes is not None},
            comp,
            fielded,
        )

    if transient:
        times = magnetics.transient_times(step)  # ADR 0023: every `output_every`-th step
    elif harmonic:  # one output per scanned frequency, in Hz
        times = frequency_list(step)
    else:
        times = [1.0]
    (workdir / MESH_DIR / TIMES).write_text(
        "\n".join(f"{t:.12g}" for t in times) + "\n", encoding="utf-8", newline="\n"
    )
    sif = workdir / f"{OUTPUT}.sif"
    sif.write_text(
        with_settings("\n".join(out) + "\n", study, step), encoding="utf-8", newline="\n"
    )
    return sif, emesh


def _body_force(loads: list[Feature], material: Material, fielded=None) -> list[str]:
    """Stress Bodyforce per component: rho times the summed load fields; a rotation's
    centrifugal field is a MATC expression in the coordinates (ADR 0037); a body force
    density from an imported field (ADR 0044) is its restart variable, read at the nodes
    (`fielded`: feature key -> variable), so Elmer integrates its interpolant."""
    from puzzle.fields import feature_key

    heat = [f for f in loads if f.type == "heat_generation"]
    loads = [f for f in loads if f.type != "heat_generation"]
    out = _heat_source(heat, material, fielded) if heat else []
    if not loads:
        return out
    given = np.zeros(3)  # body forces (ADR 0044): N/m^3 as they are
    field_vars: list[list[str]] = [[], [], []]
    for f in loads:
        if f.type != "body_force":
            continue
        for i, c in enumerate(("fx", "fy", "fz")):
            var = (fielded or {}).get(feature_key(f, c)) if c in f.fields else None
            if var is not None:
                field_vars[i].append(var)
            elif c in f.values:
                given[i] += f.values[c].to_si()
    loads = [f for f in loads if f.type != "body_force"]
    rho = material.properties["density"].to_si() if loads else 0.0
    uniform = np.zeros(3)
    spin = []
    for f in loads:
        load = body_load(f)
        if load.uniform is not None:
            uniform += np.asarray(load.uniform)
        elif load.omega:
            spin.append(load)
    for i in range(3):
        constant = rho * uniform[i] + given[i]
        mine = field_vars[i]
        if not spin and not mine:
            out.append(f"  Stress Bodyforce {i + 1} = {constant:.10g}")
            continue
        if not spin and len(mine) == 1 and constant == 0.0:
            out.append(f"  Stress Bodyforce {i + 1} = Equals {mine[0]}")
            continue
        terms = [f"{constant:.10g}", *(f"tx({k})" for k in range(len(mine)))]
        shift = len(mine)  # the coordinates follow the field variables
        for load in spin:
            (cx, cy, cz), (nx, ny, nz) = load.centre, load.axis
            d = [f"(tx({j + shift})-({c:.10g}))" for j, c in enumerate((cx, cy, cz))]
            dot = f"({d[0]}*({nx:.10g})+{d[1]}*({ny:.10g})+{d[2]}*({nz:.10g}))"
            n_i = (nx, ny, nz)[i]
            terms.append(f"{rho * load.omega**2:.10g}*({d[i]}-{dot}*({n_i:.10g}))")
        names = [*mine, *(["Coordinate 1", "Coordinate 2", "Coordinate 3"] if spin else [])]
        out += [
            f"  Stress Bodyforce {i + 1} = Variable {', '.join(names)}",
            f'    Real MATC "{" + ".join(terms)}"',
        ]
    return out


def _joule_source(loads: list[Feature], material: Material) -> list[str]:
    """ADR 0111: StatCurrentSolve's Joule Heating (σ|∇V|², W/m³) as HeatSolve's source,
    per mass as Elmer's is, with any uniform heat generation on the body added."""
    if any(f.fields for f in loads):
        raise InputError("Elmer's Joule heating takes uniform heat generation beside it, not "
                         "one from a field", code="unsupported")  # fmt: skip
    rho = material.properties.get("density")
    if rho is None:
        raise InputError(f"Joule heating needs density on '{material.name}' (Elmer's heat "
                         "source is per mass)", code="incomplete_material")  # fmt: skip
    given = sum(f.values["q"].to_si() for f in loads if f.type == "heat_generation")
    return ["  Heat Source = Variable Joule Heating",
            f'    Real MATC "(tx(0) + {given:.10g})/({rho.to_si():.10g})"']  # fmt: skip


def _heat_source(heat: list[Feature], material: Material, fielded=None) -> list[str]:
    """ADR 0047: Elmer's Heat Source is per mass, so q / ρ; a q from a field (or a
    transferred loss) is its restart variable over ρ in MATC."""
    from puzzle.fields import feature_key

    rho = material.properties.get("density")
    if rho is None:
        raise InputError(f"heat generation needs density on '{material.name}' (Elmer's source is "
                         "per mass)")  # fmt: skip
    rho = rho.to_si()
    constant, variables = 0.0, []
    for f in heat:
        var = (fielded or {}).get(feature_key(f, "q")) if "q" in f.fields else None
        if var is not None:
            variables.append(var)
        else:
            constant += f.values["q"].to_si()
    if not variables:
        return [f"  Heat Source = {constant / rho:.10g}"]
    terms = " + ".join([f"{constant:.10g}", *(f"tx({k})" for k in range(len(variables)))])
    return [f"  Heat Source = Variable {', '.join(variables)}",
            f'    Real MATC "({terms})/({rho:.10g})"']  # fmt: skip


def _material(
    index: int, m: Material, solved: set[str], tables: dict[str, list[tuple[float, float]]]
) -> list[str]:
    p = {k: q.to_si() for k, q in m.properties.items()}

    def need(*keys: str) -> list[float]:
        missing = [k for k in keys if k not in p]
        if missing:
            raise InputError(f"material '{m.name}' is missing {', '.join(missing)}")
        return [p[k] for k in keys]

    out = [f"Material {index}", f'  Name = "{m.name}"']

    def value(keyword: str, prop: str) -> list[str]:
        # A table becomes a piecewise-linear function of temperature.
        if prop in tables:
            rows = [f"    {t:.10g} {v:.10g}" for t, v in tables[prop]]
            return [f"  {keyword} = Variable Temperature", "    Real", *rows, "    End"]
        return [f"  {keyword} = {p[prop]:.10g}"]

    if "density" in p or "density" in tables:
        out += value("Density", "density")
    if "solid_mechanics" in solved:
        e, nu = need("youngs_modulus", "poissons_ratio")
        out += [f"  Youngs Modulus = {e:.10g}", f"  Poisson Ratio = {nu:.10g}"]
    if "heat_transfer" in solved:
        if "thermal_conductivity" not in tables:
            need("thermal_conductivity")
        out += value("Heat Conductivity", "thermal_conductivity")
        if "specific_heat" in p or "specific_heat" in tables:
            out += value("Heat Capacity", "specific_heat")
    if "electrostatics" in solved:
        (eps_r,) = need("relative_permittivity")
        out.append(f"  Relative Permittivity = {eps_r:.10g}")
    if "magnetic_fields" in solved:
        mu_r, sigma = need("relative_permeability", "electrical_conductivity")
        out.append(f"  Relative Permeability = {mu_r:.10g}")
        out.append(f"  Electric Conductivity = {sigma:.10g}")
    if "electric_currents" in solved:  # ADR 0111
        (sigma,) = need("electrical_conductivity")
        out.append(f"  Electric Conductivity = {sigma:.10g}")
    return out + ["End", ""]


def _p_element(comp, mesh, solved: set[str], step) -> str | None:
    """The elasticity solver's p-element degree ("p:2") when the bodies choose higher
    order (ADR 0082); Elmer's Element keyword is the solver's, so all of them must."""
    from puzzle.element_choice import choice_for

    blocks = [b for b in mesh.blocks if b.dim == (2 if mesh.planar else 3)]
    chosen = [choice_for(comp, mesh, b) for b in blocks]
    ours = [c for c in chosen if c is not None and c.formulation == "higher_order"]
    if not ours:
        return None
    degrees = {c.solver_types.get("elmer", "p:2") for c in ours}
    why = None
    if len(ours) != len(blocks):
        why = "every body must choose it (the Element keyword is the solver's)"
    elif len(degrees) != 1 or not re.fullmatch(r"p:[2-9]", next(iter(degrees))):
        why = f"one degree p:2 to p:9 for the model, not {sorted(degrees)}"
    elif solved != {"solid_mechanics"} or step.type not in ("stationary", "modal"):
        why = "it is written for static and modal elasticity only"
    elif any(b.element not in ("tet4", "hex8", "tri3", "quad4") for b in blocks):
        why = "it goes on a first-order mesh (element order 1)"
    if why:
        raise InputError(f"Elmer's p-elements: {why}", code="unsupported")
    return next(iter(degrees))


def _solvers(
    step, solved: set[str], coils: list[Feature], dofs: int = 3, nonlinear: bool = True
) -> list[list[str]]:
    """The solver blocks, without their Solver/End lines, in solver order. `nonlinear`:
    some material's temperature tables make the heat equation nonlinear."""
    if solved == {"solid_mechanics"}:
        block = [
            '  Equation = "Linear elasticity"',
            '  Procedure = "StressSolve" "StressSolver"',
            f"  Variable = -dofs {dofs} Displacement",
            *DIRECT,
        ]
        if step.type == "modal":
            block += [
                "  Eigen Analysis = True",
                f"  Eigen System Values = {int(step.settings.get('modes', 10))}",
            ]
        elif step.type == "frequency_domain":  # each scan solves at its own frequency
            rows = [f"    {k} {hz:.10g}" for k, hz in enumerate(frequency_list(step), start=1)]
            block += [
                "  Harmonic Analysis = True",
                "  Frequency = Variable Time",
                "    Real",
                *rows,
                "    End",
            ]
        else:
            if step.type == "transient":
                block += ["  Time Derivative Order = 2", "  Bossak Alpha = 0.0"]
            block.append("  Calculate Stresses = True")
        return [block]
    if solved == {"electrostatics"}:
        return [
            [
                '  Equation = "Stat Elec Solver"',
                '  Procedure = "StatElecSolve" "StatElecSolver"',
                "  Variable = Potential",
                "  Calculate Electric Field = True",
                "  Calculate Electric Energy = True",
                *DIRECT,
            ]
        ]
    if solved == {"magnetic_fields"}:
        current = coils[0].values["I"].to_si()
        coil = [
            '  Equation = "CoilSolver"',
            '  Procedure = "CoilSolver" "CoilSolver"',
            f"  Desired Coil Current = Real {current:.10g}",
            *_iterative("BiCGStabL", "ILU1", 1e-12),
        ]
        av = [
            '  Equation = "MGDynamics"',
            '  Variable = "AV"',
            '  Procedure = "MagnetoDynamics" "WhitneyAVSolver"',
            "  Linear System Symmetric = True",
            "  Use Magnetic Norm = Logical True",
            *DIRECT,  # Elmer gauges a direct A-V solve with a spanning tree; GCR stalls here
        ]
        fields = [
            '  Equation = "MGDynamicsCalc"',
            '  Procedure = "MagnetoDynamics" "MagnetoDynamicsCalcFields"',
            '  Potential Variable = String "AV"',
            "  Calculate Current Density = Logical True",
            "  Calculate Nodal Fields = Logical True",
            "  Calculate Elemental Fields = Logical False",
            "  Impose Body Force Potential = Logical True",
            "  Impose Body Force Current = Logical True",
            "  Linear System Symmetric = True",
            *_iterative("CG", "None", 1e-8),
        ]
        return [coil, av, fields]
    if "electric_currents" in solved:  # ADR 0111: div(σ ∇V) = 0; the heat after it
        current = [
            '  Equation = "Stat Current Solver"',
            '  Procedure = "StatCurrentSolve" "StatCurrentSolver"',
            "  Variable = Potential",
            f"  Calculate Joule Heating = {'True' if 'heat_transfer' in solved else 'False'}",
            *DIRECT,
        ]
        rest = _solvers(step, solved - {"electric_currents"}, coils, dofs, nonlinear) if (
            solved - {"electric_currents"}) else []  # fmt: skip
        return [current, *rest]
    return [
        [
            '  Equation = "Heat Equation"',
            '  Procedure = "HeatSolve" "HeatSolver"',
            "  Variable = Temperature",
            # Temperature tables make the system nonlinear. A linear one is solved once:
            # with more allowed Elmer solves it again to see no change (ADR 0090 ELMER-4).
            f"  Nonlinear System Max Iterations = {50 if nonlinear else 1}",
            "  Nonlinear System Convergence Tolerance = 1e-10",
            *DIRECT,
        ]
    ]


def _oblique_planes_apart(features, mesh) -> None:
    """Elmer averages its normals at nodes two Normal-Tangential boundaries share, so two
    symmetry planes across no axis meeting at an edge are each held along neither (0.07 %
    off on a turned bar): refused until written another way (ADR 0081)."""
    planes = [f for f in features
              if f.extensions.get("elmer", {}).get("normal_tangential")]  # fmt: skip
    for i, a in enumerate(planes):
        for b in planes[i + 1 :]:
            if set(mesh.groups[a.selection].node_ids.tolist()) & set(
                mesh.groups[b.selection].node_ids.tolist()
            ):
                raise InputError(
                    f"symmetry planes '{a.selection}' and '{b.selection}' are both across no "
                    "global axis and meet at an edge, where Elmer averages their normals; "
                    "turn the model so one is across x, y or z, or run it on CalculiX or "
                    "Code_Aster",
                    code="unsupported",
                )


def _boundary(
    index: int,
    name: str,
    features: list[Feature],
    mesh: Mesh,
    amplitudes=None,
    axes_of=None,
    comp=None,
    fielded=None,
) -> list[str]:
    """A boundary's conditions; `amplitudes` (id -> points) make a value follow time;
    `fielded` (feature key -> restart variable) takes values from imported fields."""
    from puzzle.fields import feature_key

    out = [f"Boundary Condition {index}", f"  Target Boundaries(1) = {index}", f'  Name = "{name}"']
    dims = (1, 2) if mesh.planar else (1, 2, 3)  # a 2D model moves in its plane (ADR 0048)
    for f in features:
        v = {k: q.to_si() for k, q in f.values.items()}
        variable = {k: (fielded or {}).get(feature_key(f, k)) for k in f.fields}
        if any(variable.values()):  # ADR 0044: nodal values, by the faces' basis functions
            out += _field_keywords(f, variable, v, (amplitudes or {}).get(f.amplitude))
            continue
        if f.type == "fixed":
            out += [f"  Displacement {d} = 0" for d in dims]
        elif f.type == "displacement" and f.extensions.get("elmer", {}).get("normal_tangential"):
            # A symmetry plane across no axis (ADR 0081): x along the face's normal, as
            # Elmer's own normal; y and z its tangents (held together, at zero).
            out.append("  Normal-Tangential Displacement = Logical True")
            out += [f"  Displacement {d} = {v[a]:.10g}"
                    for d, a in ((1, "x"), (2, "y"), (3, "z")) if a in v and d in dims]  # fmt: skip
        elif f.type == "displacement" and f.axes is not None:  # cylindrical, all three
            exprs = cylindrical_expressions(
                axes_of[f.selection], [v[a] for a in "xyz"], ("tx(0)", "tx(1)", "tx(2)")
            )
            for i, e in enumerate(exprs, start=1):
                out += [
                    f"  Displacement {i} = Variable Coordinate 1, Coordinate 2, Coordinate 3",
                    f'    Real MATC "{e}"',
                ]
        elif f.type == "displacement":
            out += [
                f"  Displacement {d} = {v[a]:.10g}"
                for d, a in ((1, "x"), (2, "y"), (3, "z"))
                if a in v and d in dims
            ]
        elif f.type == "traction" and mesh.planar:
            raise InputError("a traction in a 2D model is not written yet", code="unsupported")
        elif f.type == "traction":  # a force per area, uniform (ADR 0044): Elmer's Force i
            out += [f"  Force {d} = {v.get(f't{a}', 0.0):.10g}" for d, a in enumerate("xyz", 1)]
        elif f.type == "force":
            # Elmer's Force is per area: a 2D edge's is length x thickness, or 2 pi r dl.
            group = mesh.groups[f.selection]
            area = load_area(group, mesh, comp) if mesh.planar else surface_area(group, mesh)
            points = (amplitudes or {}).get(f.amplitude)
            for d, a in ((1, "x"), (2, "y"), (3, "z"))[: len(dims)]:
                if v.get(a):
                    out += _in_time(f"Force {d}", v[a] / area, points)
        elif f.type == "elastic_support":  # springs to ground per area (ADR 0037)
            out += _springs(f, mesh)
        elif f.type == "remote_force":  # its RBE3-equivalent traction (ADR 0037)
            load = remote_load(mesh.groups[f.selection], mesh, *remote_values(f))
            out += _matc_cross("Force", load.uniform, load.twist, load.centroid)
        elif f.type == "remote_displacement":  # a rigid motion of the face
            motion = rigid_motion(f, mesh.groups[f.selection], mesh)
            out += _matc_cross("Displacement", motion.u0, motion.theta, motion.point)
        elif f.type == "pressure":
            # Elmer's Normal Force pulls along the outward normal; pressure pushes inward.
            out += _in_time("Normal Force", -v["p"], (amplitudes or {}).get(f.amplitude))
        elif f.type == "temperature":
            out.append(f"  Temperature = {v['T']:.10g}")
        elif f.type == "heat_flux":
            out += _in_time("Heat Flux", v["q"], (amplitudes or {}).get(f.amplitude))
        elif f.type == "convection":
            out += [
                f"  Heat Transfer Coefficient = {v['h']:.10g}",
                f"  External Temperature = {v['T_inf']:.10g}",
            ]
        elif f.type == "electric_potential":
            out.append(f"  Potential = {v['V']:.10g}")
        elif f.type == "ground":
            out.append("  Potential = 0")
        elif f.type == "surface_charge":
            out.append(f"  Surface Charge Density = {v['rho_s']:.10g}")
        elif f.type in ("coil_start", "coil_end"):
            flag = "Coil Start" if f.type == "coil_start" else "Coil End"
            out += [f"  {flag} = Logical True", "  AV {e} = Real 0", "  AV = Real 0"]
        elif f.type == "magnetic_insulation":
            out.append("  AV {e} = Real 0")  # flux stays tangential to the boundary
    return out + ["End", ""]


def _springs(f: Feature, mesh: Mesh) -> list[str]:
    """Elmer's Spring i: a stiffness per area along each global axis. A support's normal
    must lie along an axis to be written that way; others are refused."""
    from puzzle.adapters.common import support_nodes, support_stiffness

    kn, kt = support_stiffness(f)
    _, _, normals = support_nodes(mesh.groups[f.selection], mesh)
    axis = int(np.argmax(np.abs(normals.mean(axis=0))))
    if not np.allclose(np.abs(normals[:, axis]), 1.0, atol=1e-6):
        raise InputError(
            f"Elmer takes an elastic support on a face along an axis; '{f.selection}' isn't",
            code="unsupported",
        )
    return [f"  Spring {d + 1} = {kn if d == axis else kt:.10g}" for d in range(3)]


def _matc_cross(keyword: str, base, axis, origin) -> list[str]:
    """`keyword i` = base + axis x (x - origin), component by component, as MATC in the
    coordinates (a traction, or a rigid displacement)."""
    a, b, c = (np.asarray(v, float) for v in (base, axis, origin))
    d = [f"(tx({j})-({c[j]:.10g}))" for j in range(3)]
    exprs = [
        f"{a[0]:.10g}+({b[1]:.10g})*{d[2]}-({b[2]:.10g})*{d[1]}",
        f"{a[1]:.10g}+({b[2]:.10g})*{d[0]}-({b[0]:.10g})*{d[2]}",
        f"{a[2]:.10g}+({b[0]:.10g})*{d[1]}-({b[1]:.10g})*{d[0]}",
    ]
    out = []
    for i, e in enumerate(exprs, start=1):
        out += [
            f"  {keyword} {i} = Variable Coordinate 1, Coordinate 2, Coordinate 3",
            f'    Real MATC "{e}"',
        ]
    return out


def _in_time(keyword: str, value: float, points) -> list[str]:
    """A constant, or (ADR 0037) a table in time: the value times the amplitude, linear
    between its points; Elmer holds the end values beyond them, as Puzzle does."""
    if points is None:
        return [f"  {keyword} = {value:.10g}"]
    # Far points at both ends hold the end values (Elmer extrapolates otherwise).
    span = 1e6 * max(1.0, points[-1][0] - points[0][0])
    held = [(points[0][0] - span, points[0][1]), *points, (points[-1][0] + span, points[-1][1])]
    rows = [f"    {t:.10g} {value * factor:.10g}" for t, factor in held]
    return [f"  {keyword} = Variable Time", "    Real", *rows, "    End"]


# ADR 0044: the face values Elmer takes from imported fields, as (keyword, factor): the
# value the keyword wants is the factor times Puzzle's (Normal Force pulls along the
# outward normal; a pressure pushes inward). Vectors (stage 2) go per component: a
# traction is Elmer's Force i (per area), a displacement its Displacement i, a body force
# density its Stress Bodyforce i (written by _body_force, in the Body Force block).
FIELD_KEYWORDS = {
    ("pressure", "p"): ("Normal Force", -1.0),
    **{("traction", f"t{a}"): (f"Force {d}", 1.0) for d, a in enumerate("xyz", 1)},
    **{("displacement", a): (f"Displacement {d}", 1.0) for d, a in enumerate("xyz", 1)},
    **{("body_force", f"f{a}"): (f"Stress Bodyforce {d}", 1.0) for d, a in enumerate("xyz", 1)},
    ("heat_flux", "q"): ("Heat Flux", 1.0),
    ("heat_generation", "q"): ("Heat Source", 1.0),  # over ρ in the body force (ADR 0047)
    ("convection", "h"): ("Heat Transfer Coefficient", 1.0),
    ("convection", "T_inf"): ("External Temperature", 1.0),
}


def _field_variables(features, inputs, emesh: ElmerMesh, variables: list) -> dict[str, str]:
    """Each value from an imported field (ADR 0044) as a nodal variable of the restart
    file (`variables` gets them, in Elmer node order, zero off the selection), which a
    boundary condition reads with `Equals`: Elmer interpolates nodal values with the
    faces' own basis functions, so the load is the field's finite-element interpolant.
    Returns feature key -> variable name."""
    from puzzle.fields import feature_key

    given = {i.source: i.field for i in inputs if i.role == "feature"}
    out: dict[str, str] = {}
    for f in features:
        for name in sorted(f.fields):
            if (f.type, name) not in FIELD_KEYWORDS:
                continue  # refused by the capability check
            key = feature_key(f, name)
            field = given.get(key)
            if field is None:
                raise InputError(
                    f"{f.type} on '{f.selection}': its field for {name} was not mapped"
                )
            values = np.zeros(len(emesh.node_ids))
            on = np.isin(emesh.node_ids, field.ids)
            values[on] = field.at(emesh.node_ids[on])[:, 0] * FIELD_KEYWORDS[(f.type, name)][1]
            out[key] = f"puzzlefield{len(out) + 1}"
            variables.append((out[key], values))
    return out


def _field_keywords(f: Feature, variable: dict, v: dict, points) -> list[str]:
    """A boundary's keywords for a feature some of whose values come from fields: those
    `Equals` their restart variable (times the amplitude, in MATC, when it has one), the
    rest as constants."""
    out = []
    for name in sorted(set(v) | set(variable)):
        if (f.type, name) not in FIELD_KEYWORDS:
            continue
        keyword, factor = FIELD_KEYWORDS[(f.type, name)]
        var = variable.get(name)
        if var is None:
            out += _in_time(keyword, factor * v[name], points if f.type != "convection" else None)
        elif points is None or f.type == "convection":
            out.append(f"  {keyword} = Equals {var}")
        else:
            out += [
                f"  {keyword} = Variable Time, {var}",
                f'    Real MATC "tx(1)*({_matc_amplitude(points, "tx(0)")})"',
            ]
    return out


def _matc_amplitude(points, t: str) -> str:
    """An amplitude's factor at time `t` as a MATC expression: linear between its points,
    held at the end values beyond them (MATC's comparisons give 1 or 0)."""
    expr = [f"{points[0][1]:.12g}"]
    for (ta, va), (tb, vb) in zip(points[:-1], points[1:], strict=True):
        if tb == ta or vb == va:
            continue
        slope = (vb - va) / (tb - ta)
        inside = f"({t}-({ta:.12g}))*({t}>({ta:.12g}))*({t}<({tb:.12g}))"
        past = f"({tb - ta:.12g})*({t}>=({tb:.12g}))"
        expr.append(f"({slope:.12g})*({inside}+{past})")
    return "+".join(expr)


def _write_restart(path: Path, variables: list[tuple[str, np.ndarray]], transient=False) -> None:
    """An ASCII Elmer result holding nodal variables (a transferred temperature, values
    from imported fields), in Elmer node order. It is read at time 0 in a transient run."""
    n = len(variables[0][1])
    lines = [
        " ASCII 3",
        "!File started by Puzzle",
        " Degrees of freedom: ",
        *(f"{name}              :  {n}  {n}   1 : puzzle input" for name, _ in variables),
        f" Total DOFs:            {len(variables)}",
        f" Number Of Nodes:  {n}",
        f"Time:       1      1  {0.0 if transient else 1.0:.8E}",
    ]
    for name, values in variables:
        lines += [
            name,
            f"Perm:  {n}  {n}",
            *(f"{i} {i}" for i in range(1, n + 1)),
            *(f"{v:.17g}" for v in values),
        ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


# ADR 0023: Elmer's own settings, and the shared ones in its terms.
METHODS = (
    ("Puzzle's choice for each solver", "default"),
    ("Direct (UMFPACK)", "direct"),
    ("BiCGStab(l), iterative", "BiCGStabL"),
    ("Conjugate gradient, iterative (symmetric systems)", "CG"),
    ("GCR, iterative", "GCR"),
)
PRECONDITIONERS = (
    ("Puzzle's choice (ILU1)", "default"),
    ("ILU0", "ILU0"),
    ("ILU1", "ILU1"),
    ("ILU2", "ILU2"),
    ("Diagonal (Jacobi)", "Diagonal"),
    ("None", "None"),
)


def _magnetic(lines: list[str]) -> bool:
    """The A-V solve keeps its own linear system: the static one direct (Elmer gauges
    it; iterative ones stall), the harmonic one BiCGStab (UMFPACK fails on it)."""
    return any("WhitneyAV" in line for line in lines)


def with_settings(sif: str, study: Study, step) -> str:
    """The .sif with the study's Elmer settings placed (ADR 0023): its own, then the
    shared ones, then the pass-through over them. Only what is set is written."""
    from puzzle.adapters.elmer import ElmerAdapter
    from puzzle.adapters.elmer.sif_edit import apply

    own = ElmerAdapter().solver_settings(study)
    given = step.settings
    overrides: dict[str, str] = {}
    method = own["linear_method"]
    if method == "default" and "linear_solver" in given:
        method = "BiCGStabL" if given["linear_solver"] == "iterative" else "direct"
    if method == "direct":
        overrides["Solver */Linear System Solver"] = "Direct"
        overrides["Solver */Linear System Direct Method"] = "Umfpack"
    elif method != "default":
        overrides["Solver */Linear System Solver"] = '"Iterative"'
        overrides["Solver */Linear System Iterative Method"] = method
        overrides["Solver */Linear System Max Iterations"] = "5000"
        # 1e-8, as the adapter's own CG solves: at 1e-10 CG with ILU1 on a slender
        # cantilever stalled at 1.5e-9 on GitHub's Linux machines and then divided by
        # zero (it converged on Windows and macOS); the tip moves by under 1e-5
        overrides["Solver */Linear System Convergence Tolerance"] = "1e-8"
        overrides["Solver */Linear System Preconditioning"] = (
            "ILU1" if own["preconditioner"] == "default" else own["preconditioner"]
        )
    elif own["preconditioner"] != "default":
        overrides["Solver */Linear System Preconditioning"] = own["preconditioner"]
    if "tolerance" in given:
        overrides["Solver */Nonlinear System Convergence Tolerance"] = (
            f"{float(given['tolerance']):.6g}"
        )
    if "max_iterations" in given:
        overrides["Solver */Nonlinear System Max Iterations"] = str(int(given["max_iterations"]))
        # A solver with no tolerance of its own (StressSolve's default is 0) never
        # converges, so it solved a linear system max_iterations times: stop it once
        # nothing changes (ADR 0090 to-check 2; the heat solver's own 1e-10).
        overrides.setdefault("Solver */Nonlinear System Convergence Tolerance", "1e-10")
    if "output_every" in given:
        overrides["Simulation/Output Intervals(1)"] = str(int(given["output_every"]))
    set_here = study.solver_settings.get("elmer", {})
    for key, word in (
        ("relaxation", "Nonlinear System Relaxation Factor"),
        ("newton_after_iterations", "Nonlinear System Newton After Iterations"),
        ("newton_after_tolerance", "Nonlinear System Newton After Tolerance"),
    ):
        if key in set_here:
            value = own[key]
            overrides[f"Solver */{word}"] = (
                str(int(value)) if key == "newton_after_iterations" else f"{float(value):.6g}"
            )
    expert = study.expert_settings.get("elmer", {})
    sif = apply(sif, overrides, skip=_magnetic) if overrides else sif
    return apply(sif, expert) if expert else sif


def _reference(comp) -> float:
    from puzzle.adapters.calculix.inp import reference_temperature

    return reference_temperature(comp)


COORDINATES = {
    "3d": "Cartesian 3D",
    "2d_planar": "Cartesian 2D",
    "2d_axisymmetric": "Axi Symmetric",
}


def _refuse_in_2d(comp: Component) -> None:
    """What Elmer's 2D models don't take here yet (ADR 0048), refused by name."""
    if comp.connectors or comp.beam_sections:
        raise InputError("fasteners and beams are not written in 2D models", code="unsupported")
    for c in comp.contacts:
        if c.capability != "bonded_conformal":
            raise InputError(
                f"contact '{c.name}' ({c.capability}) is not written in 2D models yet",
                code="unsupported",
            )
    for ph in comp.physics:
        for f in ph.features:
            if f.type in ("remote_force", "remote_force_rigid", "remote_displacement") or (
                f.type in ("bolt_pretension", "bolt_adjustment")
                or (
                    f.axes is not None
                    and not f.extensions.get("elmer", {}).get("normal_tangential")
                )
            ):
                raise InputError(f"{f.type} is not written in 2D models yet", code="unsupported")
            if f.type in ("body_force", "traction", "displacement") and f.fields:
                raise InputError(  # ADR 0044: vector fields in 3D only on Elmer so far
                    f"{f.type} from a field on '{f.selection}' is not written in 2D models "
                    "on Elmer yet",
                    code="unsupported",
                )


def _check_dynamics(step) -> None:
    """What Elmer's elasticity solver can't do in a structural transient or harmonic
    step (ADR 0041): refused with the reason."""
    check_dynamics(step, "Elmer", modal=False)
    if step.settings.get("method", "direct") == "modal":
        raise InputError(
            "Elmer solves structural dynamics directly: set method to direct", code="unsupported"
        )
    if float(step.settings.get("hht_alpha", 0.0)) != 0.0:
        raise InputError(
            "Elmer's structural transients use Newmark's average acceleration (Bossak with "
            "alpha 0); HHT numerical damping (hht_alpha) is not written for Elmer",
            code="unsupported",
        )


def _time_block(step, structural: bool = False) -> list[str]:
    if step.type == "frequency_domain":  # a scan: one steady solve per frequency
        n = len(frequency_list(step))
        return [
            "  Simulation Type = Scanning",
            f"  Timestep Intervals(1) = {n}",
            "  Timestep Sizes(1) = 1.0",
            "  Output Intervals(1) = 1",
            "  Steady State Max Iterations = 1",
        ]
    if step.type != "transient":
        return [
            "  Simulation Type = Steady state",
            "  Steady State Max Iterations = 1",
            "  Output Intervals(1) = 1",
        ]
    dt, _, n = time_settings(step)
    if structural:  # second order in time: Bossak with alpha 0 is Newmark (1/4, 1/2)
        return [
            "  Simulation Type = Transient",
            "  Timestepping Method = Bossak",
            f"  Timestep Sizes(1) = {dt:.12g}",
            f"  Timestep Intervals(1) = {n}",
            "  Output Intervals(1) = 1",
        ]
    scheme, theta = time_scheme(step)
    method = {
        "backward_euler": ["  Timestepping Method = BDF", "  BDF Order = 1"],
        "bdf2": ["  Timestepping Method = BDF", "  BDF Order = 2"],
        "crank_nicolson": ["  Timestepping Method = Crank-Nicolson"],
        # Elmer's Newmark method on a first-order system is the theta method.
        "theta": ["  Timestepping Method = Newmark", f"  Newmark Beta = {theta}"],
    }[scheme]
    return [
        "  Simulation Type = Transient",
        *method,
        f"  Timestep Sizes(1) = {dt:.12g}",
        f"  Timestep Intervals(1) = {n}",
        "  Output Intervals(1) = 1",
    ]
