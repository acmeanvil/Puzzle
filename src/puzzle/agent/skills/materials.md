---
name: materials
description: adding a material to a project, assigning it to bodies, checking it has what a study needs, temperature tables, plasticity and orthotropic models
adr: 0020
---
Read this before adding or assigning a material, when a problem says
`incomplete_material` or `material_group`, or when the user asks for plasticity, orthotropic or
temperature-dependent properties.

A project material is a copy. Adding one from the library copies it in; later library
changes never reach it. Puzzle ships generic materials (structural steel with EN
1993-1-2 temperature tables, stainless 304, aluminium 6061-T6, Ti-6Al-4V, copper,
electrical steel, PTFE, air, helium, nitrogen, carbon dioxide, argon, neon and
hydrogen (gases at 20 °C and 1 atm), water, sea water, and fastener grades in the group Fastener). The
user may have their own library on top. Agents never write the library: the user does
that in the Material builder (toolbar Material builder…). To share the user's library,
`materials_export(path="exports/materials.json")` writes it inside the project (scope
`yours`, `user` or `all`); importing one, removing library materials and Find
duplicates… are the user's (Materials → Import material library…, the builder's Remove
from library), so suggest them rather than doing them.

A component uses a material through an assignment: a material and a selection, usually
a part's body (`"Bar/Body"`).

## Steps

1. `outline(ids=true)`: the component, its parts and body selections, and the
   project's materials with their ids.
2. Find a library material: `materials_library(text="steel")` gives `key` and `name`.
   The text matches the name, group or specification.
3. Check it before adding: `material_check(material="structural_steel")` (a library key
   or a project material's name). It returns `models` (the material models it has) and
   `analyses`: for each solver and analysis, `missing` properties and `refused` models.
4. Add it: `{"command": "add_library_material", "key": "structural_steel"}`, with
   `"name"` to rename the copy. The result gives the new material's `id`.
5. Assign it (the material by id, not name):
   `{"command": "edit", "object": "<component>", "ops": [{"op": "append", "path":
   "materials", "value": {"material": "<material id>", "selection": "Bar/Body"}}]}`.
   Each body needs one assignment; check every part has one.
6. `problems()`: `incomplete_material` names the material, the study and the missing
   property keys.

## A material of your own

`{"command": "create", "kind": "material", "data": {"name": "Cast iron",
"properties": {"density": {"value": 7200, "unit": "kg/m^3"},
"youngs_modulus": {"value": 110, "unit": "GPa"}, "poissons_ratio": {"value": 0.26}}}}`.
Add one property later: `{"op": "set", "path": "properties.yield_strength", "value":
{"value": 250, "unit": "MPa"}}`.

Give it a group in `info` (ADR 0091 item 3): `"info": {"type": "Metal", "group": "Cast
Iron"}` in the create, or later `{"op": "set", "path": "info", "value": {...its info,
"group": "Carbon Steel", "type": "Metal"}}` (set the whole `info`, keeping its other
keys). Use a group the library uses where one fits (`materials_library` shows them:
Carbon Steel, Low Alloy Steel, Stainless Steel, Aluminum, Titanium, Copper, Fastener,
Filler metal, Gas, Liquid...). The checks that follow a material's kind read it:
fatigue's steel estimate, a weld's code (carbon and low-alloy steel, stainless,
aluminium), a member's code. A material with none is the warning `material_group`
(runs go ahead; the checks take the kind its name says, `details.inferred`, or none).

Property keys: `density`, `youngs_modulus`, `poissons_ratio`, `yield_strength`,
`tensile_strength`, `proof_strength`, `thermal_expansion`, `thermal_conductivity`,
`specific_heat`, `dynamic_viscosity`, `relative_permittivity`,
`relative_permeability`, `electrical_conductivity`.

What a study needs:

- solid mechanics: Young's modulus, Poisson's ratio; density for modal, transient,
  harmonic and body loads (gravity, acceleration, rotation); thermal expansion with a
  temperature load or the thermal expansion coupling;
- heat transfer: conductivity; density and specific heat when transient or with flow;
- fluid flow: density, dynamic viscosity;
- electrostatics: relative permittivity; magnetics: relative permeability and
  electrical conductivity; electric currents: electrical conductivity.

## Temperature tables

`tables` holds a property against temperature:
`{"op": "set", "path": "tables.thermal_conductivity", "value": {"unit": "W/(m*K)",
"points": [{"temperature": 293.15, "value": 53.3}, {"temperature": 873.15, "value":
34.0}]}}`. Temperatures are in kelvin; values are in the table's `unit`. Values are
held constant past the ends. A table for thermal expansion is a secant (mean)
coefficient; set `reference_temperature` (K) to the temperature it is measured from.

Heat transfer uses the conductivity, specific heat and density tables by default,
which makes the solve nonlinear. To use the single values, set the heat physics'
`temperature_dependent_materials` to false:
`{"op": "set", "path": "physics.<i>.settings.temperature_dependent_materials",
"value": false}` on the component.

## Material models

In `models`, each a typed block. Values are SI numbers (Pa, W/(m K)), not quantities.

- `plasticity`: von Mises, isotropic hardening. `{"op": "set", "path":
  "models.plasticity", "value": {"curves": [{"points": [[0, 250e6], [0.05, 320e6]]}]}}`:
  (equivalent plastic strain, true stress in Pa), starting at zero strain (the yield
  stress), strains increasing. CalculiX and Code_Aster, in static and transient steps
  (a yielding CalculiX transient steps automatically; `test_plasticity.py`'s slow pull
  in time); modal, buckling and harmonic steps use the elastic constants. MOOSE in
  static steps (ADR 0111 step 6: one hardening curve, not curves by temperature; small
  or large deflection; ten load increments unless the step's `increments` says). The
  `plastic_strain` tensor is the mechanical strain's plastic part (thermal strain left
  out, `test_plasticity.py`'s heated bar) and zero on bodies of elastic materials.
- `orthotropic_elasticity`: `e1`, `e2`, `e3`, `nu12`, `nu13`, `nu23`, `g12`, `g13`,
  `g23`, `axis1`, `axis2`. CalculiX and Code_Aster.
- `anisotropic_conductivity`: `k1`, `k2`, `k3`, `axis1`, `axis2`. CalculiX and
  Code_Aster.
- `hyperelasticity` (ADR 0111): `model` Neo-Hookean (`c10`), Mooney-Rivlin (`c10`, `c01`), Yeoh (`c10`, `c20`, `c30`), Ogden (`mu1`, `alpha1`, up to `mu3`, `alpha3`; shear modulus mu1 + mu2 + mu3) or Arruda-Boyce (`mu`, `lambda_m` > 1), Pa, with `d1` in 1/Pa (the bulk modulus is 2/d1: about 1000 times the shear modulus, 2 (c10 + c01), for a rubber). Yeoh, Ogden and Arruda-Boyce: CalculiX writes all three; Code_Aster Yeoh with c30 = 0 only; FEniCSx Yeoh and Arruda-Boyce (not Ogden); MOOSE none (it has no material for them, and its refusal names the solvers that write each: ADR 0111). CalculiX (`*HYPERELASTIC`) and Code_Aster (`ELAS_HYPER`) in static and transient steps, always solved with large deflection; d1 = 0 (fully incompressible) is refused there (FEniCSx solves it, below), as are modal and buckling steps, plasticity or material axes on the same material, and (Code_Aster) thermal expansion. Such a material needs no Young's modulus or Poisson's ratio. MOOSE (ADR 0111 step 6) writes Neo-Hookean only, in static steps, as its compressible `ComputeNeoHookeanStress` with the same shear modulus 2 c10 and bulk modulus 2/d1; it refuses Mooney-Rivlin, thermal expansion and plasticity in the same model. FEniCSx (ADR 0111) writes both models in static 3D steps by Newton on the same strain energy, the loads in `increments` (10 by default); d1 = 0 there is solved in displacement and pressure (Taylor-Hood, quadratic tetrahedra, every body hyperelastic), J = 1 held exactly: the solver for a fully incompressible rubber. Benchmark: a rubber bar stretched to 1.5 and pressed to 0.7, within 0.07 % of the closed form for every model on each solver that writes it; fully incompressible on FEniCSx, the closed form to 1e-14.

Constants from test data: `material_fit_hyperelastic`. Use it when the user has a
rubber's test curves rather than its constants.

- **`tests`**: a list of `{mode: uniaxial|equibiaxial|planar, data: "strain, stress"
  lines}`, or `file` for a CSV in the project.
  - `strain` is `engineering` (the default), `stretch` or `true`.
  - `stress_unit` is MPa by default; a header such as `stress [psi]` overrides it.
  - Set `true_stress: true` when the second column is true stress.
- **`model`**: the strain energy. For Ogden, `terms` gives the number of pairs (1-3).
- **Compressibility**: `poisson` (for example 0.49) or `d1`; with neither, D1 is 0.
- **What it returns**:
  - the constants in SI;
  - R² and RMS relative error for each test;
  - `stable_stretch`, the Drucker-stable range of each test within 0.1 to 10;
  - warnings.
- **With `material`**, it also returns `command`, an edit that sets that material's
  hyperelasticity; submit it.

Mistakes:
- Fitting many constants to one kind of test (Ogden's three terms to a uniaxial curve
  alone): the fit follows that test and can be wrong, even unstable, in others. Give
  uniaxial plus equibiaxial or planar data where it exists; one kind alone is warned of.
- Using constants whose stable range ends inside the strains the model will reach.
- Treating strain in % as a fraction. Divide it by 100 first.

Elmer and FEniCSx refuse these models, but only for a study that solves the model's
physics: a plastic steel still serves a heat study there. For the material axes, give
the assignment an `axes` (a coordinate system's id); without it, `axis1` and `axis2`
are used. Directions are written on solid bodies only: CalculiX refuses an orthotropic
or anisotropic material whose axes aren't the global ones on a 2D region, a shell or a
beam, and Code_Aster refuses directions outside 3D models (ADR 0090 CCX-6).

## Units

A property is a quantity, `{"value": 210, "unit": "GPa"}`; any unit pint knows works,
and Puzzle converts to SI for solvers. A unitless one (Poisson's ratio, relative
permittivity) is `{"value": 0.3}`. Tables and models are SI numbers, temperatures in K.

## Mistakes to avoid

- Assigning by the material's name: `material` is the id.
- A material made with no group: the problem `material_group`. A name such as
  "Alloy 7075" tells the checks nothing, and a weld on it is refused.
- Editing a project material and expecting the library to change, or the reverse.
- Forgetting density for a modal study or a gravity load: `incomplete_material`.
- A table in °C: table temperatures are kelvin (20 °C = 293.15 K).
- Writing plasticity for a study on Elmer or FEniCSx: it is refused; use CalculiX,
  Code_Aster or (static steps) MOOSE.
- Generic values are starting points: say so when a result depends on them, and ask
  for the supplier's data for a real design.
