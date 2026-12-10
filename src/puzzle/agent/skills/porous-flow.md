---
name: porous-flow
description: groundwater and seepage on MOOSE: Darcy flow through a porous body, held pore pressures, inflows, permeability and porosity, steady or transient drainage
adr: 0111
---
Read this before setting up seepage, groundwater or any fluid flowing slowly through a
porous body (soil, rock, a filter, concrete) by Darcy's law.

Puzzle solves one fluid in a porous medium on MOOSE (ADR 0111, its PorousFlow module):
the pore pressure p above hydrostatic (gravity is left out), steady or transient, with
the Darcy velocity -(k/mu) grad p as a result. Alone, the skeleton does not move; with
`solid_mechanics` beside it and the `poroelasticity` coupling it does (Biot:
consolidation, below).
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

## Consolidation (poroelasticity)

A wet soil or rock loaded: the water takes the load first, then drains while the
skeleton settles.

1. Add `solid_mechanics` with its supports and loads (`fixed`, `displacement`, `force`,
   `pressure`) and set `{"op": "set", "path": "couplings", "value":
   ["poroelasticity"]}` on the component, in the same batch.
2. The material also needs `youngs_modulus` and `poissons_ratio` (the drained skeleton);
   `biot_coefficient` must be the same for every body. No `density` (it is
   quasi-static).
3. A `transient` step is consolidation; a `stationary` one the long-term, drained
   answer (p from the flow alone, the skeleton under the whole load).
4. Results add `displacement` and `stress`: the effective stress sigma' (tension
   positive); the total stress is sigma' - alpha p.
5. A load put on suddenly is carried by the water at first: p0 = q m / (S + m) with m
   the confined compressibility 1/(K + 4G/3) and S the storativity. It then drains at
   c = (k/mu) / (S + m): choose `time_step` so a few steps fall within L²/(100 c).

MOOSE solves it linearly, one solve per step, so `tolerance` and `max_iterations` are
refused there. Small strain and linear elastic only; no gravity or other body loads, no
contacts, no reaction forces yet. Verified against Terzaghi
(`tests/integration/test_consolidation.py`): pressure and settlement within 0.4 % at the
start, 0.03 % later.

## Units and checks

- The pressure diffuses at c = k M / mu with 1/M = phi/K_f + (alpha - phi)(1 - alpha)/K:
  water in a sand drains a metre in about a second, a clay over days. Pick `time_step`
  to see the front: a few steps per L²/(10 c).
- Verified (`tests/integration/test_porous_flow.py`): a steady column linear to 1e-9 of
  p0, the Darcy velocity to nine digits, an inflow's pressure q mu L / k exact, a
  drained column within 0.3 % of the series (backward Euler at dt = 0.1 ms).

## Mistakes

- Hydraulic conductivity (m/s) typed as permeability (m²): out by about 1e7 for water.
- Porous flow beside physics other than the structure, or beside the structure without
  the `poroelasticity` coupling: refused.
- Reading `stress` as the total stress: it is the effective one.
- Other solvers: only MOOSE claims `porous_flow`.
