"""Porous flow on MOOSE (ADR 0111, MOOSE's other modules: PorousFlow).

One fluid filling a porous medium, Darcy's law, through MOOSE's `PorousFlowBasicTHM`
action (`coupling_type = Hydro`, `multiply_by_density = false`), which solves

    (1/M) dp/dt - div((k/mu) grad p) = 0,    1/M = phi/K_f + (alpha - phi)(1 - alpha)/K

for the pore pressure p above hydrostatic (gravity is left out: `GRAVITY`). k is the
body's permeability, phi its porosity and alpha its Biot coefficient (1 when unset), K
its drained bulk modulus from E and nu (needed only when alpha < 1); the fluid's viscosity
mu and bulk modulus K_f are the physics' settings (`catalog.PHYSICS_DEFAULTS`: water).
Features: `pore_pressure` (p, Pa) and `fluid_flux` (q, the Darcy flux into the body,
m/s) on faces; a face left alone is impermeable. Results: `pore_pressure` at the nodes,
`darcy_velocity` per element (BasicTHM's own `darcy_vel_*`, constant in each element).
"""

from __future__ import annotations

from puzzle.adapters.common import InputError
from puzzle.model.catalog import PHYSICS_DEFAULTS
from puzzle.model.schema import Material

FEATURES = frozenset({"pore_pressure", "fluid_flux"})
PRESSURE = "porepressure"  # MOOSE's variable
DARCY = ("darcy_vel_x", "darcy_vel_y", "darcy_vel_z")  # BasicTHM's add_darcy_aux
GRAVITY = "'0 0 0'"  # the pressure above hydrostatic


def settings(physics) -> dict[str, float]:
    """The physics' fluid and starting pressure in SI, its defaults where unset."""
    out = {}
    for key, (value, unit) in PHYSICS_DEFAULTS["porous_flow"].items():
        given = physics.settings.get(key)
        if given is None:
            from puzzle.model.schema import Quantity

            given = Quantity(value=value, unit=unit)
        out[key] = float(given.to_si() if hasattr(given, "to_si") else given)
    if out["fluid_viscosity"] <= 0 or out["fluid_bulk_modulus"] <= 0:
        raise InputError("porous flow's fluid viscosity and bulk modulus are positive",
                         code="invalid_input")  # fmt: skip
    return out


def write(
    inp, project, comp, step, features, names: dict[str, str], order: str, mechanical: bool = False
) -> None:
    """The pore pressure, its action, the fluid, each body's porous medium and the
    boundaries into `inp` (the executioner is the caller's). `mechanical`: Biot's
    coupling with the structure (the `poroelasticity` coupling): the action's
    HydroMechanical form adds the skeleton's stress divergence, the -alpha p on it and
    alpha d(eps_v)/dt in the fluid's storage; the skeleton's materials are the caller's
    (`inputfile._poro_solid`)."""
    physics = next(p for p in comp.physics if p.type == "porous_flow")
    fluid = settings(physics)
    transient = step.type == "transient"
    inp["GlobalParams"].set(PorousFlowDictator="dictator")
    inp["Variables"].block(PRESSURE, order=order, family="LAGRANGE",
                           initial_condition=fluid["initial_pressure"])  # fmt: skip
    action = {"coupling_type": "Hydro"}
    if mechanical:  # one Biot coefficient: the action's effective stress takes one number
        alphas = {float(project.get(a.material, Material).properties["biot_coefficient"].to_si())
                  if "biot_coefficient" in project.get(a.material, Material).properties else 1.0
                  for a in comp.materials}  # fmt: skip
        if len(alphas) > 1:
            raise InputError("MOOSE's poroelasticity takes one Biot coefficient for every "
                             "body: give them the same", code="unsupported")  # fmt: skip
        action = {"coupling_type": "HydroMechanical",
                  "displacements": "'disp_x disp_y disp_z'",
                  "biot_coefficient": alphas.pop() if alphas else 1.0,
                  # its stresses are constant per element; Puzzle's are projected
                  # (`inputfile._poro_solid`) under the same names
                  "add_stress_aux": False}  # fmt: skip
    inp["PorousFlowBasicTHM"].set(
        porepressure=PRESSURE, gravity=GRAVITY, fp="fluid", multiply_by_density=False,
        simulation_type="transient" if transient else "steady", **action)  # fmt: skip
    inp["FluidProperties"].block("fluid", type="SimpleFluidProperties",
                                 viscosity=fluid["fluid_viscosity"],
                                 bulk_modulus=fluid["fluid_bulk_modulus"],
                                 thermal_expansion=0.0)  # fmt: skip
    mats = inp["Materials"]
    for a in comp.materials:
        m = project.get(a.material, Material)
        p = {k: q.to_si() for k, q in m.properties.items()}
        block = names[a.selection]
        if "permeability" not in p:
            raise InputError(f"material '{m.name}' is missing permeability")
        k = float(p["permeability"])
        if k <= 0:
            raise InputError(f"material '{m.name}': permeability is positive",
                             code="invalid_input")  # fmt: skip
        alpha = float(p.get("biot_coefficient", 1.0))
        if transient and "porosity" not in p:
            raise InputError(f"material '{m.name}' is missing porosity")
        # in a steady flow nothing is stored: the porosity and Biot modulus are unread
        phi = float(p.get("porosity", 1.0))
        if not 0 < phi <= 1 or not phi <= alpha <= 1:
            raise InputError(f"material '{m.name}': porosity in (0, 1] and the Biot "
                             "coefficient between it and 1", code="invalid_input")  # fmt: skip
        compliance = 0.0
        if alpha < 1 and transient:  # (alpha - phi)(1 - alpha)/K: the grains' compliance
            if "youngs_modulus" not in p or "poissons_ratio" not in p:
                raise InputError(f"material '{m.name}': a Biot coefficient below 1 needs "
                                 "Young's modulus and Poisson's ratio (the skeleton's bulk "
                                 "modulus)", code="invalid_input")  # fmt: skip
            e, nu = float(p["youngs_modulus"]), float(p["poissons_ratio"])
            compliance = 3 * (1 - 2 * nu) / e
        mats.block(f"porosity_{block}", type="PorousFlowPorosityConst", block=block,
                   porosity=phi)  # fmt: skip
        mats.block(f"biot_{block}", type="PorousFlowConstantBiotModulus", block=block,
                   biot_coefficient=alpha, fluid_bulk_modulus=fluid["fluid_bulk_modulus"],
                   solid_bulk_compliance=compliance)  # fmt: skip
        mats.block(f"permeability_{block}", type="PorousFlowPermeabilityConst", block=block,
                   permeability=f"'{k:.12g} 0 0  0 {k:.12g} 0  0 0 {k:.12g}'")  # fmt: skip
    bcs = inp["BCs"]
    for i, f in enumerate(features, start=1):
        v = {key: q.to_si() for key, q in f.values.items()}
        if f.type == "pore_pressure":
            bcs.block(f"pore_pressure_{i}", type="DirichletBC", variable=PRESSURE,
                      boundary=names[f.selection], value=float(v.get("p", 0.0)))  # fmt: skip
        else:  # the Darcy flux into the body: (k/mu) grad p . n on the face
            bcs.block(f"fluid_flux_{i}", type="NeumannBC", variable=PRESSURE,
                      boundary=names[f.selection], value=float(v.get("q", 0.0)))  # fmt: skip
    inp["Preconditioning"].block("smp", type="SMP", full=True)
