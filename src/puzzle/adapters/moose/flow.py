"""Incompressible flow on MOOSE (ADR 0111, MOOSE's other modules: Navier–Stokes).

MOOSE's finite-volume Navier–Stokes (`Physics/NavierStokes/Flow`, its
WCNSFVFlowPhysics: Rhie–Chow, the momentum and mass solved together by Newton) as a
third CFD solver beside Code_Saturne and OpenFOAM, the same features and values:
velocity_inlet U (the inflow speed across the face, `flux-velocity`), pressure_outlet p
(Pa), wall (no slip), symmetry. Steady so far, laminar or k-epsilon with wall functions
(`_turbulent`: MOOSE's segregated form solved by SIMPLE). Results are per cell
(`velocity`, `pressure`; k, epsilon and `turbulent_viscosity` when turbulent), matched
to Puzzle's elements by their node-average centres, as Code_Saturne's.
"""

from __future__ import annotations

import numpy as np

from puzzle.adapters.common import FLUID, InputError, surface_blocks
from puzzle.mesh.mesh import Mesh
from puzzle.model.schema import Material

FEATURES = frozenset(FLUID - {"mass_flow_inlet"})
FIRST_ORDER = frozenset({"tet4", "hex8", "wedge6", "pyramid5"})
# Each cell's faces by corner positions in Gmsh's node order (as OpenFOAM's CELL_FACES)
CELL_FACES = {
    "tet4": [(0, 2, 1), (0, 1, 3), (0, 3, 2), (1, 2, 3)],
    "hex8": [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)],
    "wedge6": [(0, 2, 1), (3, 4, 5), (0, 1, 4, 3), (1, 2, 5, 4), (2, 0, 3, 5)],
    "pyramid5": [(0, 3, 2, 1), (0, 1, 4), (1, 2, 4), (2, 3, 4), (3, 0, 4)],
}
VELOCITY = ("vel_x", "vel_y", "vel_z")
PRESSURE = "pressure"
TEMPERATURE = "T_fluid"  # FluidHeatTransfer's own name
FLAT = 1e-6
# k-epsilon (`_turbulent`): its variables, the segregated solve's linear systems (u, v,
# w, p, then k and epsilon) and SIMPLE's absolute tolerance on each normalised residual
CMU = 0.09
TKE, TKED, MU_T = "TKE", "TKED", "mu_t"
SYSTEMS = ("u_system", "v_system", "w_system", "pressure_system", "TKE_system", "TKED_system")
SIMPLE_TOLERANCE = 1e-8


def _faces(mesh: Mesh, group) -> list[np.ndarray]:
    """A face selection's faces, each as its corner node ids."""
    out = []
    for b in surface_blocks(group, mesh):
        corners = 3 if b.element.startswith("tri") else 4
        out += list(b.connectivity[:, :corners])
    return out


def outer_faces(mesh: Mesh) -> dict[tuple, np.ndarray]:
    """The boundary faces of a first-order 3D mesh (sorted corner ids: the centre of the
    cell they bound)."""
    cells = [b for b in mesh.blocks if b.dim == 3]
    if any(b.element not in FIRST_ORDER for b in cells):
        raise InputError("MOOSE's flow takes a first-order mesh: set element_order = 1",
                         code="unsupported")  # fmt: skip
    seen: dict[tuple, int] = {}
    owner: dict[tuple, np.ndarray] = {}
    for b in cells:
        centre = mesh.node_coords(b.connectivity.ravel()).reshape(
            *b.connectivity.shape, 3).mean(axis=1)  # fmt: skip
        for face in CELL_FACES[b.element]:
            for row, c in zip(b.connectivity[:, list(face)], centre, strict=True):
                key = tuple(sorted(int(n) for n in row))
                seen[key] = seen.get(key, 0) + 1
                owner[key] = c
    return {k: owner[k] for k, n in seen.items() if n == 1}


def check_mesh(mesh: Mesh, features, outer: dict[tuple, np.ndarray]) -> None:
    """Every boundary face in a selection given a condition: Code_Saturne and OpenFOAM
    make leftover faces walls, which MOOSE has no side set for, so they are refused
    rather than left with no condition."""
    given = {tuple(sorted(int(n) for n in row))
             for f in features for row in _faces(mesh, mesh.groups[f.selection])}  # fmt: skip
    left = len(set(outer) - given)
    if left:
        raise InputError(
            f"MOOSE gives every boundary face of a flow a condition, and {left} faces lie in "
            "no selection with one: select them and add a wall (Code_Saturne and OpenFOAM "
            "take such faces as walls)", code="invalid_input")  # fmt: skip


def inward_normal(mesh: Mesh, f, outer: dict[tuple, np.ndarray]) -> np.ndarray:
    """A flat inlet's unit normal into the fluid (each face turned toward the cell it
    bounds, area-weighted); a curved one is refused: its velocity is written as one
    vector. Flat within FLAT of a radian."""
    normals, areas = [], []
    for row in _faces(mesh, mesh.groups[f.selection]):
        p = mesh.node_coords(row)
        n = 0.5 * (np.cross(p[2] - p[0], p[3] - p[1]) if len(p) == 4
                   else np.cross(p[1] - p[0], p[2] - p[0]))  # fmt: skip
        n = n if np.dot(outer[tuple(sorted(int(i) for i in row))] - p.mean(axis=0), n) > 0 else -n
        areas.append(np.linalg.norm(n))
        normals.append(n / areas[-1])
    normals = np.array(normals)
    mean = (normals * np.array(areas)[:, None]).sum(axis=0)
    mean /= np.linalg.norm(mean)
    if np.max(np.linalg.norm(normals - mean, axis=1)) > FLAT:
        raise InputError(f"MOOSE writes a velocity inlet on a flat face so far: "
                         f"'{f.selection}' is curved", code="unsupported")  # fmt: skip
    return mean


def write(inp, project, comp, step, mesh: Mesh, names: dict[str, str], heat: bool) -> bool:
    """The flow's physics, its boundaries and the fluid's properties into `inp`; `heat`:
    the temperature carried and conducted in it (`_heat`). True when it wrote its own
    executioner (k-epsilon's SIMPLE, `_turbulent`)."""
    features = [f for p in comp.physics if p.type == "fluid_flow" for f in p.features]
    if step.type != "stationary":
        raise InputError("MOOSE solves steady flow so far", code="unsupported")
    flow = next(p for p in comp.physics if p.type == "fluid_flow")
    model = str(flow.settings.get("turbulence_model", "laminar"))
    if model not in ("laminar", "k-epsilon"):
        raise InputError(f"MOOSE's turbulence model is k-epsilon, not {model}",
                         code="unsupported")  # fmt: skip
    if model == "k-epsilon" and heat:
        raise InputError("MOOSE solves turbulent flow without heat in it so far",
                         code="unsupported")  # fmt: skip
    if model == "laminar" and step.settings.get("linear_solver") == "iterative":
        # a saddle point: AMG won't take it
        raise InputError("MOOSE solves laminar flow with the direct linear solver so far",
                         code="unsupported")  # fmt: skip
    if len(comp.materials) != 1:
        raise InputError("MOOSE's flow takes one fluid material", code="unsupported")
    m = project.get(comp.materials[0].material, Material)
    props = {k: q.to_si() for k, q in m.properties.items()}
    needed = ("density", "dynamic_viscosity") + (
        ("thermal_conductivity", "specific_heat") if heat else ()
    )
    missing = [k for k in needed if k not in props]
    if missing:
        raise InputError(f"material '{m.name}' is missing {', '.join(missing)}")
    outer = outer_faces(mesh)
    check_mesh(mesh, features, outer)
    inlets, outlets, walls = [], [], []
    for f in features:
        v = {k: q.to_si() for k, q in f.values.items()}
        if f.type == "velocity_inlet":  # U into the fluid, fixed, as on the others
            inlets.append((names[f.selection], v["U"] * inward_normal(mesh, f, outer)))
        elif f.type == "pressure_outlet":
            outlets.append((names[f.selection], v.get("p", 0.0)))
        else:
            walls.append((names[f.selection], "noslip" if f.type == "wall" else "symmetry"))
    if not outlets:  # an incompressible flow with no pressure set has none of its level
        raise InputError("MOOSE's flow needs a pressure outlet", code="invalid_input")
    if model == "k-epsilon":
        _turbulent(inp, comp, step, mesh, names, props, features, inlets, outlets, walls)
        return True
    physics = inp["Physics"].section("NavierStokes").section("Flow").section("flow")
    physics.set(compressibility="incompressible", block=names[comp.materials[0].selection],
                density=float(props["density"]),
                dynamic_viscosity=float(props["dynamic_viscosity"]),
                initial_pressure=0.0, initial_velocity="'1e-15 1e-15 1e-15'")  # fmt: skip
    if inlets:
        # a vector per inlet, inlets parted by ';' (MOOSE's double vector)
        vectors = "; ".join(" ".join(f"{c:.12g}" for c in u) for _b, u in inlets)
        physics.set(inlet_boundaries=[b for b, _ in inlets],
                    momentum_inlet_types=["fixed-velocity"] * len(inlets),
                    momentum_inlet_functors=f"'{vectors}'")  # fmt: skip
    physics.set(outlet_boundaries=[b for b, _ in outlets],
                momentum_outlet_types=["fixed-pressure"] * len(outlets),
                pressure_functors=[float(p) for _, p in outlets])  # fmt: skip
    if walls:
        physics.set(wall_boundaries=[b for b, _ in walls],
                    momentum_wall_types=[t for _, t in walls])  # fmt: skip
    physics.close().close()
    if heat:
        _heat(physics, comp, features, names, props, inlets, walls)
    physics.close()
    return False


def _turbulent(inp, comp, step, mesh, names, props, features, inlets, outlets, walls) -> None:
    """k-epsilon with wall functions on MOOSE's linear segregated path
    (`FlowSegregated`, `TurbulenceSegregated`, solved by SIMPLE), where its turbulent
    channels are validated; Newton on the coupled k-epsilon system is not. Each inlet's
    k = 1.5 (U I)² and epsilon = C_mu^0.75 k^1.5 / (0.07 D_h), as on OpenFOAM and
    Code_Saturne (I default 0.05, D_h default 4A/P); the outlets let k and epsilon out;
    no-slip walls take the equilibrium wall functions (`eq_newton`), symmetry planes
    nothing (zero gradient). The step's `iterations` are SIMPLE's (default 2000)."""
    from puzzle.adapters.common import hydraulic_diameter

    given = [s for s in ("tolerance", "max_iterations", "linear_solver") if s in step.settings]
    if given:  # Newton's settings; SIMPLE is held by its iterations
        raise InputError(f"MOOSE's turbulent flow is solved by SIMPLE, which takes no "
                         f"{', '.join(given)}: set iterations", code="unsupported")  # fmt: skip
    states = []
    for f in features:
        if f.type != "velocity_inlet":
            continue
        v = {k: q.to_si() for k, q in f.values.items()}
        k = 1.5 * (v["U"] * v.get("intensity", 0.05)) ** 2
        d = v.get("hydraulic_diameter") or hydraulic_diameter(mesh.groups[f.selection], mesh)
        states.append((names[f.selection], k, CMU**0.75 * k**1.5 / (0.07 * d)))
    if not states:
        raise InputError("MOOSE's turbulent flow needs a velocity inlet", code="invalid_input")
    nav = inp["Physics"].section("NavierStokes")
    physics = nav.section("FlowSegregated").section("flow")
    start = inlets[0][1]
    physics.set(block=names[comp.materials[0].selection],
                density=float(props["density"]),
                dynamic_viscosity=float(props["dynamic_viscosity"]),
                initial_velocity=[float(c) for c in start], initial_pressure=0.0,
                inlet_boundaries=[b for b, _ in inlets],
                momentum_inlet_types=["fixed-velocity"] * len(inlets),
                momentum_inlet_functors="'" + "; ".join(
                    " ".join(f"{c:.12g}" for c in u) for _b, u in inlets) + "'",
                outlet_boundaries=[b for b, _ in outlets],
                momentum_outlet_types=["fixed-pressure"] * len(outlets),
                pressure_functors=[float(p) for _, p in outlets],
                include_symmetrized_viscous_stress=True, orthogonality_correction=False,
                pressure_two_term_bc_expansion=False, momentum_two_term_bc_expansion=False,
                momentum_advection_interpolation="upwind",
                system_names=list(SYSTEMS[:4]), rhie_chow_uo_name="rc")  # fmt: skip
    if walls:
        physics.set(wall_boundaries=[b for b, _ in walls],
                    momentum_wall_types=[t for _, t in walls])  # fmt: skip
    physics.close().close()
    k0, eps0 = states[0][1], states[0][2]
    turbulence = nav.section("TurbulenceSegregated").section("k-epsilon")
    # on the flow's block: the flow finds its turbulence by block, and one left on every
    # block was never found (the momentum took the laminar viscosity alone: a plug flow
    # at a ninth of Dean's friction)
    turbulence.set(turbulence_handling="k-epsilon", coupled_flow_physics="flow",
                   block=names[comp.materials[0].selection],
                   tke_name=TKE, tked_name=TKED,
                   system_names=list(SYSTEMS[4:]), initial_tke=k0, initial_tked=eps0,
                   C_mu=CMU, sigma_k=1.0, sigma_eps=1.3, C1_eps=1.44, C2_eps=1.92,
                   mu_t_ratio_max=1e20, C_pl=1e10,
                   turbulence_walls=[b for b, t in walls if t == "noslip"] or "''",
                   wall_treatment_eps="eq_newton", bulk_wall_treatment=False,
                   use_nonorthogonal_correction=False)  # fmt: skip
    turbulence.close().close()
    nav.close()
    bcs = inp["LinearFVBCs"]
    for var, at in ((TKE, 1), (TKED, 2)):
        for b, *values in states:
            bcs.block(f"inlet_{var}_{b}", type="LinearFVAdvectionDiffusionFunctorDirichletBC",
                      boundary=b, variable=var, functor=float(values[at - 1]))  # fmt: skip
        for b, _p in outlets:
            bcs.block(f"outlet_{var}_{b}", type="LinearFVAdvectionDiffusionOutflowBC",
                      boundary=b, variable=var, use_two_term_expansion=False)  # fmt: skip
    inp["Problem"].set(linear_sys_names=list(SYSTEMS), previous_nl_solution_required=True)
    n = int(step.settings.get("iterations", 2000))
    ex = inp["Executioner"]
    ex.set(type="SIMPLE", rhie_chow_user_object="rc",
           momentum_systems=list(SYSTEMS[:3]), pressure_system=SYSTEMS[3],
           turbulence_systems=list(SYSTEMS[4:]),
           momentum_l_abs_tol=1e-14, pressure_l_abs_tol=1e-14, turbulence_l_abs_tol=1e-14,
           momentum_l_tol=1e-14, pressure_l_tol=1e-14, turbulence_l_tol=1e-14,
           momentum_equation_relaxation=0.7, pressure_variable_relaxation=0.3,
           turbulence_equation_relaxation=[0.2, 0.2], turbulence_field_relaxation=[0.2, 0.2],
           num_iterations=n, pressure_absolute_tolerance=SIMPLE_TOLERANCE,
           momentum_absolute_tolerance=SIMPLE_TOLERANCE,
           turbulence_absolute_tolerance=[SIMPLE_TOLERANCE] * 2,
           momentum_petsc_options_iname="'-pc_type -pc_hypre_type'",
           momentum_petsc_options_value="'hypre boomeramg'",
           pressure_petsc_options_iname="'-pc_type -pc_hypre_type'",
           pressure_petsc_options_value="'hypre boomeramg'",
           turbulence_petsc_options_iname="'-pc_type -pc_hypre_type'",
           turbulence_petsc_options_value="'hypre boomeramg'",
           print_fields=False, continue_on_max_its=True)  # fmt: skip


def _heat(physics, comp, flow_features, names, props, inlets, walls) -> None:
    """The temperature in the flow (`Physics/NavierStokes/FluidHeatTransfer`, advected
    by the flow and conducted): each inlet's temperature, which it must have (as on
    Code_Saturne and OpenFOAM: `check_inlet_temperatures`); on walls a temperature or a
    heat flux q into the fluid, else none (adiabatic, symmetry planes too); the outlet
    lets it out."""
    from puzzle.adapters.common import THERMAL, check_inlet_temperatures

    thermal = [f for p in comp.physics if p.type == "heat_transfer" for f in p.features
               if f.type in THERMAL]  # fmt: skip
    check_inlet_temperatures(flow_features, thermal, "MOOSE")
    by_face = {names[f.selection]: f for f in thermal}
    kinds = {names[f.selection]: f.type for f in flow_features}
    for f in thermal:
        where = kinds.get(names[f.selection])
        if where not in ("velocity_inlet", "wall"):
            raise InputError(f"{f.type} on '{f.selection}' needs an inlet or wall there in "
                             "fluid_flow", code="invalid_input")  # fmt: skip
        if where == "velocity_inlet" and f.type != "temperature":
            raise InputError(f"{f.type} applies to walls, not the inlet '{f.selection}'",
                             code="invalid_input")  # fmt: skip
        if f.type == "convection":
            raise InputError("MOOSE doesn't write convection walls in a flow yet",
                             code="unsupported")  # fmt: skip

    def value(f, key):
        return float(f.values[key].to_si())

    inlet_t = [value(by_face[b], "T") for b, _ in inlets]
    wall_types, wall_values = [], []
    for b, _kind in walls:
        f = by_face.get(b)
        if f is not None and f.type == "temperature":
            wall_types.append("fixed-temperature")
            wall_values.append(value(f, "T"))
        else:
            wall_types.append("heatflux")
            wall_values.append(value(f, "q") if f is not None else 0.0)
    section = physics.section("FluidHeatTransfer").section("heat")
    section.set(coupled_flow_physics="flow", block=names[comp.materials[0].selection],
                thermal_conductivity=float(props["thermal_conductivity"]),
                specific_heat=float(props["specific_heat"]),
                initial_temperature=inlet_t[0] if inlet_t else wall_values[0],
                energy_inlet_types=["fixed-temperature"] * len(inlets),
                energy_inlet_functors=inlet_t)  # fmt: skip
    if walls:
        section.set(energy_wall_types=wall_types, energy_wall_functors=wall_values)
    section.close().close()


def centres(mesh: Mesh) -> tuple[np.ndarray, np.ndarray]:
    """The cells' ids and node-average centres, which the reader matches MOOSE's to."""
    cells = [b for b in mesh.blocks if b.dim == 3]
    ids = np.concatenate([b.ids for b in cells])
    xyz = np.vstack([mesh.node_coords(b.connectivity.ravel()).reshape(
        *b.connectivity.shape, 3).mean(axis=1) for b in cells])  # fmt: skip
    return ids, xyz
