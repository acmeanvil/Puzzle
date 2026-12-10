---
name: porous-flow
description: groundwater and seepage on MOOSE: Darcy flow through a porous body, held pore pressures, inflows, permeability and porosity, steady or transient drainage
adr: 0111
---
Read this before setting up seepage, groundwater or any fluid flowing slowly through a
porous body (soil, rock, a filter, concrete) by Darcy's law.

Puzzle solves one fluid in a porous medium on MOOSE (ADR 0111, its PorousFlow module):
the pore pressure p above hydrostatic (gravity is left out), steady or transient, with
the Darcy velocity -(k/mu) grad p as a result. The skeleton does not move in this
physics; consolidation (the skeleton deforming with the pressure) is a coupling to come.
MOOSE runs in its container; `solvers_list` says whether it can run here.

## Steps

1. The geometry is the porous body, with face selections where the pressure is held
   and where fluid comes in. A face with no feature is impermeable.
2. The material needs `permeability` (m², intrinsic, not hydraulic conductivity: k =
   K_h mu / (rho g), about 1e-12 m² for a fine sand) and, for a transient, `porosity`
   (0..1). `biot_coefficient` (porosity..1, default 1) below 1 also needs
   `youngs_modulus` and `poissons_ratio`: the skeleton's bulk modulus enters the
   storage. Set them with `set_material_property`; `material_check` says what's missing.
3. The physics, in one edit: `{"op": "append", "path": "physics", "value": {"type":
   "porous_flow", "settings": {...}, "features": [...]}}`. Settings (defaults: water):
   `fluid_viscosity` (Pa·s, 1.002e-3), `fluid_bulk_modulus` (Pa, 2.2e9),
   `initial_pressure` (Pa, 0; the transient's start). Features:
   - `pore_pressure` on a face: `p` (Pa), the pressure held there (a drain at 0, a
     reservoir at rho g h).
   - `fluid_flux` on a face: `q` (m/s), the Darcy flux into the body (volume per area
     per time); negative draws fluid out.
4. A study with `solver: "moose"` and a `stationary` step, or a `transient` step with
   `time_step` and `end_time`. A steady problem needs at least one `pore_pressure`, or
   the pressure has no level.
5. Run it (`run_study`). Results: `pore_pressure` at the nodes, `darcy_velocity` (m/s, a
   vector, constant per element). The Darcy velocity is the flux per total area; the
   speed in the pores is that over the porosity.

## Units and checks

- The pressure diffuses at c = k M / mu with 1/M = phi/K_f + (alpha - phi)(1 - alpha)/K:
  water in a sand drains a metre in about a second, a clay over days. Pick `time_step`
  to see the front: a few steps per L²/(10 c).
- Verified (`tests/integration/test_porous_flow.py`): a steady column linear to 1e-9 of
  p0, the Darcy velocity to nine digits, an inflow's pressure q mu L / k exact, a
  drained column within 0.3 % of the series (backward Euler at dt = 0.1 ms).

## Mistakes

- Hydraulic conductivity (m/s) typed as permeability (m²): out by about 1e7 for water.
- Porous flow beside other physics in one component: refused for now (one physics per
  MOOSE study here; consolidation will be a coupling).
- Other solvers: only MOOSE claims `porous_flow`.
