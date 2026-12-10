"""Fluid–structure interaction on MOOSE (ADR 0111, MOOSE's other modules): an
incompressible flow and an elastic structure meshed together, sharing nodes where they
meet, solved as one system (the `fluid_structure_interaction` coupling); and a flow in
time alone, written the same way without the structure.

The flow is MOOSE's finite-element Navier–Stokes (INSAD: equal-order first-order
velocity and pressure, PSPG and SUPG stabilised; not `flow.py`'s finite volumes). Beside
a structure the fluid's mesh moves with it: arbitrary Lagrangian–Eulerian, the mesh's
displacement in the fluid a Laplace smoothing of the structure's, its velocity convected
out (`INSADMomentumMeshAdvection`), and the mesh held on the fluid's outer faces along
their normals (all three components on a curved or tilted face) except at the
structure's nodes. The structure is small strain, linear elastic. At the interface
MOOSE's FSI module holds the fluid's velocity to the structure's by a penalty
(`ADPenaltyVelocityContinuity`) whose force is equal and opposite on the two sides: the
fluid's traction on the structure.

In a transient the structure's velocity is a variable of its own (du/dt = v, ρ dv/dt the
inertia, as MOOSE's first FSI example), so the whole system takes one time scheme.
`ADPenaltyVelocityContinuityNewmarkBeta` (a Newmark structure) drove the fluid at twice
the structure's velocity on the piston benchmark and is not used. Fluid bodies are
those whose material is a fluid (`materials.registry.is_fluid`); the rest are the
structure. Results are nodal: the fluid's `velocity` and `pressure` on its nodes, the
structure's `displacement` and `stress` on its own.
"""

from __future__ import annotations

import numpy as np

from puzzle.adapters.common import InputError
from puzzle.adapters.moose import flow
from puzzle.mesh.mesh import Mesh
from puzzle.model.schema import Material

COUPLING = "fluid_structure_interaction"
INTERFACE = "fsi_interface"  # the side set between the fluid's blocks and the structure's
FLUID_FEATURES = flow.FEATURES
SOLID_FEATURES = frozenset({"fixed", "displacement", "force", "pressure"})
AXES = ("x", "y", "z")
VELOCITY = ("vel_x", "vel_y", "vel_z")  # the fluid's velocity as Exodus writes it
PRESSURE = "p"
# The penalty holding the fluid's velocity to the structure's, × the structure's wave
# impedance √(E ρ) (Pa s/m): the velocity mismatch is the traction over it. On the
# piston benchmark (E 1 MPa, ρ 1000) 3e7 Pa s/m.
PENALTY = 1e3
FLAT = 1e-6  # a face is on an axis within this of a radian
# Newton's absolute floor in a flow, × the largest of ρU², the outlets' pressures and
# μU/L, times L² (a force): a transient near its steady state starts each step close to
# converged, where the relative test is out of reach
FLOW_FLOOR = 1e-10


def is_fsi(comp, solved) -> bool:
    return {"fluid_flow", "solid_mechanics"} <= set(solved) and COUPLING in comp.couplings


def bodies(project, comp) -> tuple[list, list]:
    """The fluid's material assignments and the structure's."""
    from puzzle.materials.registry import is_fluid

    fluid, solid = [], []
    for a in comp.materials:
        (fluid if is_fluid(project.get(a.material, Material)) else solid).append(a)
    if not fluid or not solid:
        raise InputError(
            "fluid–structure interaction needs a fluid body (a material of type Fluid, such "
            "as Water) and a solid one in the component", code="invalid_input")  # fmt: skip
    return fluid, solid


def _cells(mesh: Mesh, selections) -> set[int]:
    return {int(i) for s in selections for b in mesh.groups[s].blocks(mesh) if b.dim == 3
            for i in b.ids}  # fmt: skip


def _boundary(mesh: Mesh, fluid_cells: set[int]) -> tuple[set[tuple], int]:
    """The fluid's outer faces (sorted corner ids), and how many faces it shares with
    the structure."""
    sides: dict[tuple, list[bool]] = {}  # each face's cells: in the fluid or not
    for b in mesh.blocks:
        if b.dim != 3:
            continue
        if b.element not in flow.FIRST_ORDER:
            raise InputError("MOOSE's finite-element flow takes a first-order mesh: set "
                             "element_order = 1", code="unsupported")  # fmt: skip
        for i, row in zip(b.ids, b.connectivity, strict=True):
            mine = int(i) in fluid_cells
            for face in flow.CELL_FACES[b.element]:
                sides.setdefault(tuple(sorted(int(row[j]) for j in face)), []).append(mine)
    outer = {k for k, s in sides.items() if s == [True]}
    shared = sum(1 for s in sides.values() if sorted(s) == [False, True])
    return outer, shared


def _axis(mesh: Mesh, f, owners) -> tuple[np.ndarray | None, int | None]:
    """A fluid selection's outward unit normal when it is one flat face (else None), and
    the axis every face of it lies across, either way (else None: a symmetry selection
    may hold both sides of a channel)."""
    try:
        n = -flow.inward_normal(mesh, f, owners)
    except InputError:
        n = None
    axes = set()
    for row in flow._faces(mesh, mesh.groups[f.selection]):
        p = mesh.node_coords(row)
        m = np.cross(p[1] - p[0], p[2] - p[0])
        m = np.abs(m / np.linalg.norm(m))
        k = int(np.argmax(m))
        axes.add(k if 1.0 - m[k] < FLAT else None)
    return n, (axes.pop() if len(axes) == 1 else None)


def write(inp, project, comp, step, mesh: Mesh, names: dict[str, str], features,
          structural_bcs=None) -> dict:  # fmt: skip
    """The fluid and, with `structural_bcs` (`inputfile._structural_bcs`, which writes the
    structure's supports and loads), the structure and their interface into `inp`.
    Returns what the reader needs."""
    together = structural_bcs is not None
    what = "fluid–structure interaction" if together else "flow in time"
    if step.type not in (("stationary", "transient") if together else ("transient",)):
        raise InputError(f"MOOSE's {what} is not solved in a {step.type} step",
                         code="unsupported")  # fmt: skip
    if together and step.settings.get("geometric_nonlinearity"):
        raise InputError("MOOSE's fluid–structure interaction is small strain so far",
                         code="unsupported")  # fmt: skip
    flows = [p for p in comp.physics if p.type == "fluid_flow"]
    if str(flows[0].settings.get("turbulence_model", "laminar")) != "laminar":
        raise InputError(f"MOOSE's {what} is laminar so far", code="unsupported")
    if any(c.type != "bonded" or c.meshing == "nonconformal" for c in comp.contacts):
        raise InputError(f"MOOSE's {what} takes no contacts (the fluid and the structure "
                         "share nodes where they meet)", code="unsupported")  # fmt: skip
    if step.settings.get("linear_solver") == "iterative":  # a saddle point: AMG won't take it
        raise InputError(f"MOOSE solves {what} with the direct linear solver so far",
                         code="unsupported")  # fmt: skip
    transient = step.type == "transient"
    fluid, solid = bodies(project, comp) if together else (list(comp.materials), [])
    if len({a.material for a in fluid}) != 1:
        raise InputError(f"MOOSE's {what} takes one fluid material", code="unsupported")
    water = project.get(fluid[0].material, Material)
    wp = {k: q.to_si() for k, q in water.properties.items()}
    missing = [k for k in ("density", "dynamic_viscosity") if k not in wp]
    if missing:
        raise InputError(f"material '{water.name}' is missing {', '.join(missing)}")
    fluid_blocks = [names[a.selection] for a in fluid]
    solid_blocks = [names[a.selection] for a in solid]
    outer, shared = _boundary(mesh, _cells(mesh, [a.selection for a in fluid]))
    if together and shared <= 0:
        raise InputError("the fluid and the structure share no faces: mesh them as bodies of "
                         "one part (Share faces on), or bond their parts conformally",
                         code="invalid_input")  # fmt: skip
    own_fluid = [f for f in features if f.type in FLUID_FEATURES]
    own_solid = [f for f in features if f.type in SOLID_FEATURES] if together else []
    others = sorted({f.type for f in features} - FLUID_FEATURES
                    - (SOLID_FEATURES if together else frozenset()))  # fmt: skip
    if others:
        raise InputError(f"MOOSE's {what} doesn't take {', '.join(others)} yet",
                         code="unsupported")  # fmt: skip
    given = {tuple(sorted(int(n) for n in row))
             for f in own_fluid for row in flow._faces(mesh, mesh.groups[f.selection])}  # fmt: skip
    left = len(outer - given)
    if left:
        raise InputError(
            f"MOOSE gives every boundary face of the fluid a condition, and {left} faces lie "
            "in no selection with one: select them and add a wall",
            code="invalid_input")  # fmt: skip
    solid_nodes = set().union(set(), *(set(mesh.groups[a.selection].node_ids.tolist())
                                       for a in solid))  # fmt: skip
    for f in own_solid:
        if not set(mesh.groups[f.selection].node_ids.tolist()) <= solid_nodes:
            raise InputError(f"{f.type} on '{f.selection}': a structural load or support goes "
                             "on the structure's faces, not the fluid's", code="invalid_input",
                             path=f.selection)  # fmt: skip
    if not any(f.type == "pressure_outlet" for f in own_fluid):
        raise InputError("MOOSE's flow needs a pressure outlet", code="invalid_input")

    # the structure's materials
    stiffest, impedance = 0.0, 0.0
    materials = inp["Materials"]
    for i, a in enumerate(solid, start=1):
        m = project.get(a.material, Material)
        if m.models.used():
            raise InputError(f"material '{m.name}': MOOSE's fluid–structure interaction is "
                             "linear elastic so far", code="unsupported")  # fmt: skip
        p = {k: q.to_si() for k, q in m.properties.items()}
        keys = ("youngs_modulus", "poissons_ratio") + (("density",) if transient else ())
        lacking = [k for k in keys if k not in p]
        if lacking:
            raise InputError(f"material '{m.name}' is missing {', '.join(lacking)}")
        where = names[a.selection]
        materials.block(f"elasticity{i}", type="ComputeIsotropicElasticityTensor", block=where,
                        youngs_modulus=float(p["youngs_modulus"]),
                        poissons_ratio=float(p["poissons_ratio"]))  # fmt: skip
        materials.block(f"strain{i}", type="ComputeSmallStrain", block=where)
        materials.block(f"stress{i}", type="ComputeLinearElasticStress", block=where)
        if transient:
            materials.block(f"solid_density{i}", type="ADGenericConstantMaterial", block=where,
                            prop_names="rho_solid", prop_values=float(p["density"]))  # fmt: skip
        stiffest = max(stiffest, float(p["youngs_modulus"]))
        rho = float(p.get("density", wp["density"]))
        impedance = max(impedance, float(np.sqrt(p["youngs_modulus"] * rho)))
    materials.block("fluid", type="ADGenericConstantMaterial", block=fluid_blocks,
                    prop_names="'rho mu'",
                    prop_values=[float(wp["density"]), float(wp["dynamic_viscosity"])])  # fmt: skip
    materials.block("ins", type="INSADTauMaterial", velocity="vel", pressure=PRESSURE,
                    block=fluid_blocks)  # fmt: skip

    owners = flow.outer_faces(mesh)  # each outer face's cell centre, for its normal
    fluid_bcs = [(f, names[f.selection], *_axis(mesh, f, owners)) for f in own_fluid]
    held: list[tuple[str, list[str]]] = []  # (nodeset, the components held)
    if together:  # the interface, and the fluid's faces' nodes off the structure
        m = inp["Mesh"]
        m.block("nodesets", type="NodeSetsFromSideSetsGenerator", input="file")
        m.block("interface", type="SideSetsBetweenSubdomainsGenerator", input="nodesets",
                primary_block=fluid_blocks, paired_block=solid_blocks,
                new_boundary=INTERFACE)  # fmt: skip
        last = "interface"
        for _f, g, _n, axis in fluid_bcs:
            node_set = f"mesh_{g}"
            if any(h[0] == node_set for h in held):
                continue
            m.block(node_set, type="ParsedGenerateNodeset", input=last, expression="1",
                    included_nodesets=g, excluded_subdomains=solid_blocks,
                    new_nodeset_name=node_set)  # fmt: skip
            last = node_set
            held.append((node_set, [AXES[axis]] if axis is not None else list(AXES)))

    variables = inp["Variables"]
    if together:
        for a in AXES:
            variables.block(f"disp_{a}", order="FIRST", family="LAGRANGE",
                            scaling=1.0 / stiffest)  # fmt: skip
        inp["GlobalParams"].set(displacements="'disp_x disp_y disp_z'")
    variables.block("vel", family="LAGRANGE_VEC", order="FIRST", block=fluid_blocks)
    variables.block(PRESSURE, order="FIRST", family="LAGRANGE", block=fluid_blocks)
    if together:
        for a in AXES:
            variables.block(f"vel_{a}_solid", order="FIRST", family="LAGRANGE",
                            block=solid_blocks)  # fmt: skip

    kernels = inp["Kernels"]
    moving = {"use_displaced_mesh": together, "block": fluid_blocks}
    if together:
        for a in AXES:  # the fluid's mesh follows the structure
            kernels.block(f"mesh_{a}", type="Diffusion", variable=f"disp_{a}",
                          block=fluid_blocks, use_displaced_mesh=False)  # fmt: skip
    kernels.block("mass", type="INSADMass", variable=PRESSURE, **moving)
    kernels.block("mass_pspg", type="INSADMassPSPG", variable=PRESSURE, **moving)
    if transient:
        kernels.block("momentum_time", type="INSADMomentumTimeDerivative", variable="vel",
                      **moving)  # fmt: skip
    kernels.block("momentum_advection", type="INSADMomentumAdvection", variable="vel", **moving)
    kernels.block("momentum_viscous", type="INSADMomentumViscous", variable="vel", **moving)
    kernels.block("momentum_pressure", type="INSADMomentumPressure", variable="vel",
                  pressure=PRESSURE, integrate_p_by_parts=True, **moving)  # fmt: skip
    kernels.block("momentum_supg", type="INSADMomentumSUPG", variable="vel",
                  material_velocity="relative_velocity", **moving)  # fmt: skip
    if transient and together:
        kernels.block("momentum_mesh", type="INSADMomentumMeshAdvection", variable="vel",
                      disp_x="disp_x", disp_y="disp_y", disp_z="disp_z", **moving)  # fmt: skip
    for k, a in enumerate(AXES if together else ()):
        kernels.block(f"stress_{a}", type="StressDivergenceTensors", variable=f"disp_{a}",
                      component=k, block=solid_blocks)  # fmt: skip
        if transient:  # rho dv/dt, and du/dt = v
            kernels.block(f"inertia_{a}", type="ADScaledCoupledTimeDerivative",
                          variable=f"disp_{a}", v=f"vel_{a}_solid", mat_prop="rho_solid",
                          block=solid_blocks)  # fmt: skip
            kernels.block(f"velocity_{a}", type="CoupledTimeDerivative",
                          variable=f"vel_{a}_solid", v=f"disp_{a}", block=solid_blocks)  # fmt: skip
        # -v: with du/dt above, v = du/dt; steady, v = 0 (the interface at rest)
        kernels.block(f"velocity_{a}_r", type="MatReaction", variable=f"vel_{a}_solid",
                      reaction_rate=1, block=solid_blocks)  # fmt: skip
    penalty = PENALTY * impedance
    if together:
        inp["InterfaceKernels"].block(
            "fsi", type="ADPenaltyVelocityContinuity", variable="vel", fluid_velocity="vel",
            solid_velocities="'vel_x_solid vel_y_solid vel_z_solid'", boundary=INTERFACE,
            penalty=penalty)  # fmt: skip

    bcs = inp["BCs"]
    for node_set, comps in held:
        for a in comps:
            bcs.block(f"{node_set}_{a}", type="DirichletBC", variable=f"disp_{a}",
                      boundary=node_set, value=0.0)  # fmt: skip
    scale = 0.0  # the flow's force per area, for Newton's floor
    for k, (f, g, n, axis) in enumerate(fluid_bcs, start=1):
        v = {key: q.to_si() for key, q in f.values.items()}
        if f.type == "velocity_inlet":
            if n is None:
                raise InputError(f"MOOSE writes a velocity inlet on a flat face so far: "
                                 f"'{f.selection}' is curved", code="unsupported")  # fmt: skip
            u = -float(v["U"]) * n
            scale = max(scale, float(wp["density"]) * float(v["U"]) ** 2)
            bcs.block(f"fluid{k}", type="ADVectorFunctionDirichletBC", variable="vel",
                      boundary=g, **_vector(u))  # fmt: skip
        elif f.type == "wall":
            bcs.block(f"fluid{k}", type="ADVectorFunctionDirichletBC", variable="vel",
                      boundary=g, function_x=0.0, function_y=0.0, function_z=0.0)  # fmt: skip
        elif f.type == "symmetry":
            if axis is None:
                raise InputError(f"MOOSE's finite-element flow writes a symmetry plane on an "
                                 f"axis so far: '{f.selection}' isn't",
                                 code="unsupported")  # fmt: skip
            bcs.block(f"fluid{k}", type="ADVectorFunctionDirichletBC", variable="vel",
                      boundary=g, **{f"function_{AXES[axis]}": 0.0},
                      **{f"set_{a}_comp": False for a in AXES if a != AXES[axis]})  # fmt: skip
        elif f.type == "pressure_outlet":
            if n is None:
                raise InputError(f"MOOSE's finite-element flow writes a pressure outlet on a "
                                 f"flat face so far: '{f.selection}' is curved",
                                 code="unsupported")  # fmt: skip
            p = float(v.get("p", 0.0))
            scale = max(scale, abs(p))
            if p:  # the traction -p n; with nothing written p = 0
                bcs.block(f"fluid{k}", type="ADVectorFunctionNeumannBC", variable="vel",
                          boundary=g, **_vector(-p * n))  # fmt: skip
    if together:
        structural_bcs(inp, project, comp, own_solid, mesh, names)
        _stresses(inp, solid_blocks)
    size = float(np.linalg.norm(np.ptp(mesh.coords, axis=0)))
    return {"fsi": True, "together": together, "penalty": penalty,
            "floor": FLOW_FLOOR * scale * size**2}  # fmt: skip


def _vector(v) -> dict[str, float]:
    """A vector's components as ADVectorFunction*BC's function_x, _y, _z."""
    return {f"function_{a}": float(v[i]) for i, a in enumerate(AXES)}


def _stresses(inp, solid_blocks) -> None:
    """The structure's stresses, projected per element for the reader's average."""
    from puzzle.adapters.moose.inputfile import STRESS, STRESS_FILE

    index = {"x": 0, "y": 1, "z": 2}
    for c in STRESS:
        inp["AuxVariables"].block(f"stress_{c}", order="FIRST", family="MONOMIAL",
                                  block=solid_blocks)  # fmt: skip
        inp["AuxKernels"].block(f"stress_{c}", type="RankTwoAux", variable=f"stress_{c}",
                                rank_two_tensor="stress", index_i=index[c[0]],
                                index_j=index[c[1]], block=solid_blocks,
                                execute_on="'initial timestep_end'")  # fmt: skip
    inp["Outputs"].block("stresses", type="Exodus", discontinuous=True, file_base=STRESS_FILE,
                         show="'" + " ".join(f"stress_{c}" for c in STRESS) + "'")  # fmt: skip
