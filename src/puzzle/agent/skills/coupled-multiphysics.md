---
name: coupled-multiphysics
description: Several physics of one component solved together: thermal expansion, temperature-dependent elasticity, Joule heating, fluid-structure interaction (MOOSE; some on CalculiX, Elmer, FEniCSx) (ADR 0111)
adr: 0111
---
Read this when one physics drives another inside the same part and the user wants
them solved together: thermal stress from a temperature that is itself being solved,
or a conductor heated by the current through it.

## Two ways, and when each fits

- **A transfer** (the usual way, every solver): solve heat in one study, pass the
  temperature on as a load to a structural study (Model → Studies → New transfer…).
  Right whenever the second physics doesn't act back on the first.
- **Solved together** (one study, one step: MOOSE and CalculiX for thermal expansion;
  MOOSE, Elmer and FEniCSx for Joule heating):
  the component carries the coupling in `couplings`, and the step names no physics
  (or every physics), so it solves them all. Needed when they act on each other; for
  one-way problems it gives the same answer as a transfer (the bending bar: equal to
  3e-6 on the same mesh), in one run.

## The couplings

- `thermal_expansion` (heat_transfer + solid_mechanics): the structure's strain less
  α (T − T_ref), α the material's secant `thermal_expansion`, T_ref the structural
  physics' `reference_temperature` (default 20 °C). Static structure; the heat steady
  (transient heat with a structure is not written yet).
- `temperature_dependent_elasticity` (heat_transfer + solid_mechanics; MOOSE only): E
  and ν read from the material's `youngs_modulus` and `poissons_ratio` temperature tables
  at the temperature solved (linear between points, held beyond the ends; a property
  without a table keeps its value). On its own the structure is softened but not
  expanded; with `thermal_expansion` too, both. Elastic materials under small
  deflection only (refused with plasticity, hyperelasticity or
  `geometric_nonlinearity`), and refused (`invalid`) when no material has either table,
  since it would do nothing. Structural steel ships with an E table (EN 1993-1-2:
  210 GPa to 100 °C, 126 GPa at 500 °C). Independent of the heat physics'
  `temperature_dependent_materials`, which is about conductivity and heat capacity.
- `joule_heating` (electric_currents + heat_transfer): the physics `electric_currents`
  with `electric_potential` (V) and `ground` faces, every other face insulated; σ |∇V|²
  heats the temperature. Every material needs `electrical_conductivity` and
  `thermal_conductivity`. Results: `electric_potential` and `temperature`, and
  Puzzle's own `current_density` (A/m², J = −σ∇V at the nodes) and `terminal_current`
  (A, global, one component per electric potential or ground face, named by its
  selection: the current into the conductor there, so the ground's is negative). The
  resistance is the potential difference over the terminal current.
- `fluid_structure_interaction` (fluid_flow + solid_mechanics; MOOSE only): the flow's
  pressure and friction load the structure and its motion moves the fluid's boundary,
  steady or in time; laminar, linear elastic, small strain, first-order meshes. Skill
  `fluid-structure-interaction`.
- Joule heating with thermal expansion at once: all three physics with both couplings.
- Each physics' own features as usual (heat: temperature, heat_flux, convection;
  structure: fixed, displacement, force, pressure). Single-value materials: set the heat
  physics' `temperature_dependent_materials` to false.

## Steps

1. Add the coupling with `couplings(component, add=["joule_heating"])`: it lists every
   coupling (what it does, the physics it joins, whether it is held, the solvers that
   solve it together) and adds or removes them (`remove=[...]`) in one edit, with any
   physics a new one needs. By hand it is an Edit of the component's `couplings`, in one
   `submit` batch with the physics: `{"command": "edit", "object": "<component>",
   "ops": [{"op": "append", "path": "physics", "value": {"type": "electric_currents"}},
   {"op": "set", "path": "couplings", "value": ["thermal_expansion", "joule_heating"]}]}`
   (`set` replaces the whole list: keep the couplings already there). The user does the
   same with Model → Physics and loads → Couplings… (tick boxes), or in the schematic by
   a wire from one physics node's coupling socket to the other's; `schematic` lists the
   physics as nodes of kind `physics` and each coupling as a data wire between them.
   A new geometry can start coupled: `analysis_new(geometry, "thermal_stress")` makes
   heat transfer, solid mechanics, the `thermal_expansion` coupling and a stationary
   study in one batch (structural steel; CalculiX unless `solver="moose"`).
2. A study with solver `moose` (or another that claims every coupling: `next_steps()`'s
   Study step names them, its action `solver:<key>`) and one `stationary` step with no
   physics set.
3. Run it; read `temperature`, `displacement`, `stress`, `electric_potential`,
   `current_density` and `terminal_current` with the result tools.

## Mistakes

- Two physics in one step without their coupling: refused (`unsupported`), saying which
  coupling is missing.
- A study on a solver that doesn't claim a coupling (Code_Aster, or CalculiX with Joule
  heating) is refused, the message naming the solvers that do: change the study's
  `solver` (one Edit), don't drop the coupling.
- `electromagnetic_force` and `non_isothermal_flow` are in the schema but no solver
  solves them together yet: use a transfer (Lorentz force to a structural body force).
- Reading J at a node where two conductors meet: it is the mean of both sides (the
  normal part is continuous, the tangential part is not); `terminal_current` is exact.
- Temperature tables: MOOSE's heat takes single values so far (Elmer and FEniCSx take
  the tables; σ stays one value on all three, so the heating is one-way); its structure
  takes the E and ν tables through `temperature_dependent_elasticity` only.
- Expecting a transfer to soften the structure: a transferred temperature load uses the
  room-temperature E and ν on every solver; only the coupling reads the E table.
- Elmer needs `density` for Joule heating (its heat source is per mass).
