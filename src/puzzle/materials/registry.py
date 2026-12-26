"""Every material property Puzzle knows, and what needs it (ADR 0020).

One place defines a property: its key (the name adapters read), a readable name, the
kind of unit it is in (`units.DIMENSIONS`, for display), its SI unit, whether it may
be a temperature table, and the physics that use it. `needs` says which properties a
study needs from the materials it uses; adapters may add their own
(`Adapter.material_needs`). A test checks that every property an adapter reads is
registered here.

Material models beyond single values (plasticity, orthotropic elasticity,
hyperelasticity, anisotropic conductivity) live in `Material.models`; `MODELS` names
them for people, and each adapter's capabilities list the ones it writes.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class PropertyDef:
    key: str
    label: str
    unit: str  # SI
    kind: str | None  # units.DIMENSIONS kind, for display; None: shown as stored
    group: str  # what it is for, as the builder groups it
    table: bool = True  # may vary with temperature
    help: str = ""


PROPERTIES: list[PropertyDef] = [
    PropertyDef("density", "Density", "kg/m^3", "density", "General"),
    PropertyDef("youngs_modulus", "Young's modulus", "Pa", "pressure", "Structural"),
    PropertyDef("poissons_ratio", "Poisson's ratio", "dimensionless", None, "Structural"),
    PropertyDef(
        "yield_strength",
        "Yield strength",
        "Pa",
        "pressure",
        "Structural",
        help="0.2 % offset; the curve builder and fatigue corrections use it",
    ),
    PropertyDef(
        "tensile_strength",
        "Tensile (ultimate) strength",
        "Pa",
        "pressure",
        "Structural",
        help="Engineering ultimate; the curve builder and fatigue use it",
    ),
    PropertyDef(
        "welded_tensile_strength",
        "Welded tensile strength",
        "Pa",
        "pressure",
        "Structural",
        help="F_tuw, an aluminium's ultimate in the weld-affected zone (ADM Table A.3.3)",
    ),
    PropertyDef(
        "compressive_yield_strength",
        "Compressive yield strength",
        "Pa",
        "pressure",
        "Structural",
        help="F_cy, the Aluminum Design Manual's (Table A.3.4); unset: the yield strength",
    ),
    PropertyDef(
        "proof_strength",
        "Proof strength",
        "Pa",
        "pressure",
        "Structural",
        help="A fastener's proof stress (ISO 898-1, SAE J429, ASTM); preloads and checks use it",
    ),
    PropertyDef(
        "thermal_expansion",
        "Thermal expansion coefficient",
        "1/K",
        "expansion",
        "Structural",
        help="Secant (mean) coefficient from the reference temperature",
    ),
    PropertyDef(
        "thermal_strain",
        "Thermal strain (integrated)",
        "dimensionless",
        None,
        "Structural",
        help="(L - L0)/L0 against temperature, a table (ADR 0117: cryogenic data are "
        "published so); used with the structural physics' temperature-dependent expansion",
    ),
    PropertyDef(
        "thermal_conductivity", "Thermal conductivity", "W/(m*K)", "conductivity", "Thermal"
    ),
    PropertyDef("specific_heat", "Specific heat", "J/(kg*K)", "specific_heat", "Thermal"),
    PropertyDef("dynamic_viscosity", "Dynamic viscosity", "Pa*s", None, "Fluid"),
    PropertyDef(
        "relative_permittivity", "Relative permittivity", "dimensionless", None, "Electromagnetic"
    ),
    PropertyDef(
        "relative_permeability", "Relative permeability", "dimensionless", None, "Electromagnetic"
    ),
    PropertyDef(
        "electrical_conductivity", "Electrical conductivity", "S/m", None, "Electromagnetic"
    ),
    PropertyDef(
        "loss_tangent",
        "Dielectric loss tangent",
        "dimensionless",
        None,
        "Electromagnetic",
        help="tan δ: the dielectric's loss per cycle (ADR 0111, electromagnetic waves)",
    ),
    PropertyDef(
        "displacement_threshold",
        "Displacement threshold energy",
        "eV",
        None,
        "Radiation",
        help="E_d for NRT dpa (ADR 0112 step 4): the energy to displace an atom for good. "
        "Unset: its elements' (ASTM E521: Fe, Cr, Ni 40 eV, W 90 eV)",
    ),
    # ADR 0111, porous flow (MOOSE): the porous medium's, the fluid's on the physics
    PropertyDef(
        "permeability",
        "Permeability (intrinsic)",
        "m^2",
        None,
        "Porous media",
        table=False,
        help="k in Darcy's law q = -(k/mu) grad p: the rock's or soil's, whatever the fluid "
        "(1 darcy = 9.869e-13 m²)",
    ),
    PropertyDef(
        "porosity",
        "Porosity",
        "dimensionless",
        None,
        "Porous media",
        table=False,
        help="The pore volume's share of the whole; with the fluid's bulk modulus, how much "
        "fluid a rise in pressure stores",
    ),
    PropertyDef(
        "biot_coefficient",
        "Biot coefficient",
        "dimensionless",
        None,
        "Porous media",
        table=False,
        help="α, between the porosity and 1: how much of the pore pressure the skeleton "
        "carries. Unset: 1 (incompressible grains)",
    ),
]
BY_KEY = {p.key: p for p in PROPERTIES}
GROUPS = list(dict.fromkeys(p.group for p in PROPERTIES))

# The physics each material model belongs to: a solver refuses a model only for a study
# that solves its physics (a plastic steel can still be used for heat transfer).
MODEL_PHYSICS = {
    "plasticity": "solid_mechanics",
    "johnson_cook": "solid_mechanics",
    "failure": "solid_mechanics",
    "orthotropic_elasticity": "solid_mechanics",
    "hyperelasticity": "solid_mechanics",
    "anisotropic_conductivity": "heat_transfer",
}
# Material models (Material.models) in words.
MODELS = {
    "plasticity": "Plasticity (isotropic hardening)",
    "johnson_cook": "Johnson–Cook plasticity (strain rate)",
    "failure": "Failure and erosion (Johnson–Cook)",
    "orthotropic_elasticity": "Orthotropic elasticity",
    "hyperelasticity": "Hyperelasticity",
    "anisotropic_conductivity": "Anisotropic thermal conductivity",
}


# Not a property but a requirement like one (ADR 0112): Material.composition.
COMPOSITION = "composition"


def needs_for(
    physics: str, steps: set[str], present: set[str] = frozenset(), thermal_strain: bool = False
) -> set[str]:
    """The properties one physics needs for these step types. `present`: the other
    physics in the component (flow with heat needs cp); `thermal_strain`: a temperature
    load or the thermal-expansion coupling."""
    need: set[str] = set()
    if physics == "solid_mechanics":
        need |= {"youngs_modulus", "poissons_ratio"}
        if steps & {"modal", "transient", "frequency_domain", "explicit"}:
            need.add("density")
        if thermal_strain:
            need.add("thermal_expansion")
    elif physics == "heat_transfer":
        need.add("thermal_conductivity")
        if "transient" in steps or "fluid_flow" in present:
            need |= {"density", "specific_heat"}
    elif physics == "fluid_flow":
        need |= {"density", "dynamic_viscosity"}
    elif physics == "electrostatics":
        need.add("relative_permittivity")
    elif physics == "magnetic_fields":
        need |= {"relative_permeability", "electrical_conductivity"}
    elif physics == "electromagnetic_waves":
        need.add("relative_permittivity")
    elif physics == "electric_currents":
        need.add("electrical_conductivity")
    elif physics == "radiation_transport":  # ADR 0112: what it is made of, and how dense
        need |= {"density", COMPOSITION}
    elif physics == "porous_flow":  # ADR 0111: Darcy; stored fluid as pressure changes
        need.add("permeability")
        if "transient" in steps:
            need.add("porosity")
    return need


def needs(component, study, transfers=()) -> dict[str, set[str]]:
    """Physics name -> the properties every material of the component needs for this
    study (the steps it solves, its couplings, temperature loads transferred in)."""
    present = {p.type for p in component.physics}
    thermal_strain = "thermal_expansion" in component.couplings or any(
        t.field == "temperature" and t.role == "load" for t in transfers
    )
    out: dict[str, set[str]] = {}
    for physics in present:
        steps = {s.type for s in study.solve_steps() if s.solves(physics)}
        need = needs_for(physics, steps, present, thermal_strain) if steps else set()
        body_loads = {"gravity", "acceleration", "rotation"}  # ADR 0037: rho times a field
        statics = steps - {"modal"}
        if (
            physics == "solid_mechanics"
            and statics
            and any(f.type in body_loads for ph in component.physics for f in ph.features)
        ):
            need = need | {"density"}
        elif physics == "solid_mechanics" and "poroelasticity" in component.couplings:
            # ADR 0111: a transient beside porous flow is consolidation, quasi-static
            need = need - {"density"} if steps <= {"stationary", "transient"} else need
        if need:
            out[physics] = need
    return out


ANALYSES = {  # (physics, step type) -> how the builder names the analysis
    ("solid_mechanics", "stationary"): "Static structural",
    ("solid_mechanics", "modal"): "Modal",
    ("solid_mechanics", "transient"): "Transient structural",
    ("solid_mechanics", "explicit"): "Explicit dynamics",
    ("heat_transfer", "stationary"): "Steady heat",
    ("heat_transfer", "transient"): "Transient heat",
    ("fluid_flow", "stationary"): "Steady flow",
    ("electrostatics", "stationary"): "Electrostatics",
    ("magnetic_fields", "stationary"): "Magnetostatics",
    ("electromagnetic_waves", "modal"): "Electromagnetic eigenmodes",
    ("electric_currents", "stationary"): "Electric currents (DC)",
    ("porous_flow", "stationary"): "Steady porous flow",
    ("porous_flow", "transient"): "Transient porous flow",
    # ADR 0111: its constants are the physics', so a phase field needs no property
    ("phase_field", "transient"): "Phase field",
    # ADR 0111: a level set is carried by its velocity alone, so it needs no property
    ("level_set", "transient"): "Level set",
}


def completeness(material) -> list[dict]:
    """For each solver and each analysis it runs: what this material lacks, and the
    material models that solver would refuse. What the builder shows."""
    from puzzle.adapters import available_adapters

    out = []
    for solver, cls in sorted(available_adapters().items()):
        caps = cls.capabilities
        for (physics, step), analysis in ANALYSES.items():
            if step not in caps.physics.get(physics, frozenset()):
                continue
            lacking = missing(material, needs_for(physics, {step}))
            refused = [
                m
                for m in material.models.used()
                if MODEL_PHYSICS.get(m) == physics and m not in caps.material_models
            ]
            out.append(
                {"solver": solver, "analysis": analysis, "missing": lacking, "refused": refused}
            )
    return out


VOID = "Void"  # a material's info type for empty space (ADR 0112: radiation transport)


def is_void(material) -> bool:
    """Empty space: the library's Vacuum (void), or any material whose type is Void."""
    return (getattr(material, "info", None) or {}).get("type") == VOID


FLUID = "Fluid"  # a material's info type for liquids and gases (the library's water, air)


def is_fluid(material) -> bool:
    """A liquid or gas: its type is Fluid, or it has a viscosity and no Young's modulus.
    Fluid–structure interaction (ADR 0111) tells its fluid bodies from its solid ones so."""
    if (getattr(material, "info", None) or {}).get("type") == FLUID:
        return True
    props = getattr(material, "properties", {}) or {}
    return "dynamic_viscosity" in props and "youngs_modulus" not in props


# Couplings whose two physics each solve their own bodies, told apart by `is_fluid`
SPLIT_BODIES = {"fluid_structure_interaction": {"fluid_flow": True, "solid_mechanics": False}}


def applies(physics: str, material, component) -> bool:
    """Whether a physics needs this material's properties: under fluid–structure
    interaction the flow needs only the fluid's, the structure only the solids'."""
    for coupling, sides in SPLIT_BODIES.items():
        if coupling in component.couplings and physics in sides:
            return is_fluid(material) == sides[physics]
    return True


def missing(material, wanted: set[str], expansion_tables: bool = True) -> list[str]:
    """The wanted properties a material has neither as a value nor as a table. An
    expansion table stands in for the single coefficient only where the component
    uses expansion tables (`expansion_tables`, ADR 0117); else the writers want the
    value. A
    hyperelastic material's constants are its elasticity (ADR 0111): it needs no
    Young's modulus or Poisson's ratio. A void (ADR 0112) needs no density or
    composition to transport particles through."""
    if is_void(material):
        wanted = set(wanted) - {"density", COMPOSITION}
    models = getattr(material, "models", None)
    if models is not None and models.hyperelasticity is not None:
        wanted = set(wanted) - {"youngs_modulus", "poissons_ratio"}
    have = set(material.properties) | set(material.tables)
    if not expansion_tables:  # ADR 0117: tables written only with the setting on
        have -= {"thermal_expansion", "thermal_strain"}
        have |= {"thermal_expansion"} & set(material.properties)
    elif "thermal_strain" in material.tables:  # expansion as integrated strain
        have.add("thermal_expansion")
    if getattr(material, "composition", None) is not None:
        have.add(COMPOSITION)
    return sorted(k for k in wanted if k not in have)


def label(key: str) -> str:
    if key == COMPOSITION:
        return "Composition"
    p = BY_KEY.get(key)
    return p.label if p else key.replace("_", " ")
