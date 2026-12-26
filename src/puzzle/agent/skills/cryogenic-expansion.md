---
name: cryogenic-expansion
description: cooling or heating a structure far from room temperature (77 K, 4 K, hundreds of kelvin): expansion as an integrated-strain or mean-coefficient table, bolt preload after a cool-down
adr: 0117
---
A single expansion coefficient is wrong far from room temperature: metals contract
nonlinearly below it and stop near 20 K. 304 stainless's room coefficient says 0.37 %
from 293 K to 77 K; NIST's data say 0.28 %. Read this when a study cools to cryogenic
temperatures (liquid nitrogen 77 K, helium 4 K) or spans a range where the coefficient
changes, above all a preloaded bolted joint of different metals.

## Steps

1. `outline`: the component, its materials and the temperature loads (a body
   temperature, or a thermal study's temperature through a transfer).
2. Give each material its expansion as a table, if it has none. The generic
   "Stainless steel 304", "Aluminium 6061-T6" and "Titanium Ti-6Al-4V" already carry
   NIST's cryogenic tables (`thermal_strain`, 4 K to 300 K). Otherwise one `submit`:
   `{"command": "edit", "object": "<material>", "ops": [{"op": "set", "path":
   "tables.thermal_strain", "value": {"unit": "dimensionless", "points": [{"temperature":
   4, "value": -0.0030004}, {"temperature": 77, "value": -0.0027989}, ...,
   {"temperature": 293.15, "value": 0}]}}]}`: (L - L0)/L0 against T in K, its zero
   anywhere (only differences count). Mean coefficients from a reference instead go in
   `tables.thermal_expansion` with `"unit": "1/K"` and `"reference_temperature": 293.15`.
   Cite the data's source in the material's `sources`.
3. Turn the tables on: the solid mechanics physics' setting
   `temperature_dependent_expansion` = true (`{"op": "set", "path":
   "physics.<i>.settings.temperature_dependent_expansion", "value": true}`). Off (the
   default) every material uses its single `thermal_expansion` value, and a run with a
   cryogenic table (a strain table, or mean coefficients below 200 K) unused warns
   `expansion_table_unused`.
4. Solver: CalculiX or Code_Aster (both write the table; Elmer, FEniCSx and MOOSE refuse
   it, `unsupported`).
5. A preloaded joint: the preload in the first step (Puzzle puts a preload step in front
   of a tightening static step), the cold body temperatures in later steps (`Feature.steps`),
   one step per temperature to follow; the pretension stays locked. Beam bolts (distributing
   ends) take their end faces' temperatures; a modelled bolt needs its own body
   temperature.
6. Read the bolt force per step (`bolt_results` or the bolt table) and check it against
   the joint: F0 + (eps_clamped(T) - eps_bolt(T)) L / C, C = 1/k_bolt + 1/k_clamped.

## Units and conventions

Temperatures in K; strain dimensionless; mean coefficients in 1/K. The strain is
measured from the structural physics' `reference_temperature` (default 293.15 K), where
the parts are stress-free. Both solvers are exact at each table temperature; between
points each interpolates its own way, so put points at the temperatures you care about.
Beyond a table's ends the last secant coefficient holds: the generic structural steel's
table starts at 20 °C, so a cool-down on it is its room coefficient.

## Mistakes to avoid

- A table in use beside plasticity or on shells is refused (`unsupported`): step 1
  measured elastic solids and beam bolts only. Turn the setting off there.
- Leaving the setting off with a table on the material: the warning says so; the room
  coefficient overstates a 304-on-aluminium joint's preload loss at 77 K by a quarter.
- An aluminium or stainless clamp on a stainless bolt cooled to 77 K can lose most of
  its preload (20 kN to 10 kN in ADR 0117's benchmark): check the cold force, not the
  warm one.
- A table on an orthotropic material on Code_Aster: refused.
- Inventing cryogenic data: give only figures with a source.
