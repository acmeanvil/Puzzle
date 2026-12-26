---
title: Materials
section: guide
order: 30
keys: kind:material, section:materials
summary: Add a material from the library or make your own, give it to bodies, and check it holds what each study and solver needs.
adrs: 0020, 0091
---

Every body a study solves needs a material, and the material needs the properties that
analysis uses: a modal study needs density, a heat study conductivity. Puzzle tells you
what is missing before a run, per solver.

A project material is a **copy**. Adding one from the library copies it in; later
library changes never reach it, and editing it never changes the library.

## How to add a material from the library

1. Materials → Add material… (or the toolbar, or right-click the Materials heading, Add
   from library…).
2. The picker groups the library by type, group and alloy, with a search.
3. Choose one. Its copy appears under Materials in the tree, where Properties edits it.

Puzzle ships generic materials: structural steel with EN 1993-1-2 temperature tables,
stainless steel, aluminium, titanium, copper, electrical steel, PTFE, air and six gases
at 20 °C and 1 atm, water and sea water. The groups Filler metal and Fastener hold weld
fillers and bolt grades. Your own library loads on top.

## How to give bodies a material

1. Materials → Assign material…, or right-click the component's Material assignments
   folder, Assign material….
2. Choose the material and the bodies (a body selection such as `Bar/Body`).

A body selection's right-click menu has Assign material… too. Each body needs one
assignment; the Problems tab names a body left without one.

## How to make or change a material in the builder

Materials → Material builder… opens your library. Its tabs:

- **Properties:** values by group, each in any unit of the right kind. Table… beside a
  property gives values at several temperatures.
- **Models:** plasticity, Johnson–Cook, failure, orthotropic elasticity, hyperelasticity
  and anisotropic conductivity (below).
- **Fatigue:** S-N curves and a strain-life model, drawn log-log.
- **Solver keywords**, **Sources** and **Completeness** (below).

New, New variant (it inherits from its parent), Remove mine, Remove from library and
Find duplicates… manage the library; Undo takes a change back. Save to my materials keeps
it; Add to project copies it in. Right-click a project material, Save to my materials…,
to keep an edited copy for other projects.

To share a library, Materials → Export material library… writes one file; Materials →
Import material library… reads one into yours.

<!-- key: form:material_group -->
## Every material has a group

A material is filed under a group (Carbon Steel, Stainless Steel, Aluminum, Gas,
Fastener…) and a type (Metal, Fluid…). The checks that follow a material's kind read
the group: the fatigue tool's steel estimate (Shigley's S'e = 0.5 Sut is for steels),
a weld's code by its base metals (AISC 360, AISC 370 or the ADM) and a member's design
code.

- The builder's **Group** is a dropdown of the groups the library knows; type a new one
  if none fits. Save to my materials and Add to project ask for one.
- Importing a library fills a missing group from the material's name where the name
  says its kind ("Aluminium 5083", "AISI 316L", "ASTM A193 B7"). A name that says no
  kind, such as "Alloy 7075", is left without one.
- A project material without a group is a warning in the Problems tab
  (`material_group`). Runs go ahead, and the checks take its kind from its name where
  it says one. Materials → Set group… (or right-click the material) gives it one: a
  group from the list, or A new group… typed.

## How to check what a material still needs

The builder's **Completeness** tab lists, for each solver and analysis, the properties
missing and the models refused. A study whose material lacks a property reports
`incomplete_material` in the Problems tab, and the run is refused until it is filled.

What each analysis needs:

| Physics | Needs |
| --- | --- |
| Solid mechanics | Young's modulus, Poisson's ratio; density for modal, transient, harmonic and body loads; thermal expansion with a temperature load |
| Heat transfer | conductivity; density and specific heat when transient |
| Fluid flow | density, dynamic viscosity |
| Electrostatics | relative permittivity |
| Magnetic fields | relative permeability, electrical conductivity |

## Temperature tables

A property's table holds its value at several temperatures, linear between them and
held constant past the ends. A table for thermal expansion is a secant (mean)
coefficient, measured from its reference temperature.

Heat transfer uses the conductivity, specific heat and density tables by default, which
makes the solve nonlinear. To use the single values, set the heat physics'
temperature-dependent materials setting off.

## Material models

| Model | What | Solvers |
| --- | --- | --- |
| Plasticity | von Mises, isotropic hardening: true stress against equivalent plastic strain | CalculiX, Code_Aster, OpenCourant; MOOSE in static steps (one curve, not curves by temperature) |
| Johnson–Cook | rate-dependent flow stress for impact | OpenCourant |
| Failure | Johnson–Cook strain to failure; failed elements are deleted | OpenCourant |
| Orthotropic elasticity | nine constants in the material axes | CalculiX, Code_Aster |
| Anisotropic conductivity | three conductivities in the material axes | CalculiX, Code_Aster |
| Hyperelasticity | Neo-Hookean, Mooney-Rivlin (C10, C01), Yeoh (C10, C20, C30), Ogden (up to three pairs μ, α), Arruda-Boyce (μ, locking stretch λm); D1 (D1 = 0 fully incompressible) | CalculiX every model and Code_Aster Neo-Hookean, Mooney-Rivlin and Yeoh without C30, with D1 > 0, static and transient steps, always with large deflection (ADR 0111); FEniCSx every model but Ogden in static 3D steps, and D1 = 0 in displacement and pressure (quadratic tetrahedra, every body hyperelastic); MOOSE Neo-Hookean only, static steps (it has no material for the other forms); refused elsewhere |

- Plasticity's Hardening curve… starts at the yield stress at zero plastic strain, with
  strains increasing. Curve builder… makes one from Ramberg-Osgood, the ASME Annex 3-D
  curve or a bilinear fit.
- Hyperelasticity's Fit to test data… finds a strain energy's constants from a rubber's
  uniaxial, equibiaxial and planar (pure shear) tests. Paste each test as two columns,
  strain then stress, or load it from a CSV; a header such as `stress [psi]` names the
  stress's unit. Choose whether the first column is engineering strain, stretch or true
  strain, and whether the stress is nominal or true. Then choose the strain energy (and
  Ogden's number of terms) and Fit. The tests are drawn as points and the fit as lines.
  Each test shows its R², its RMS relative error, and the stretches between which it is
  stable (Drucker's condition, checked from 0.1 to 10). Use these constants fills in the
  fields and adds a line to Sources.

  The fit uses relative error by default, so small strains count as much as large ones;
  Absolute favours the large ones. The tests fix only the shear behaviour, so D1 is 0
  unless you give a Poisson's ratio (D1 = 2/K, with K = 2μ₀(1 + ν)/(3(1 − 2ν))) or D1
  itself. Fitting to one kind of test is warned of: the constants may not follow the
  other kinds.
- Failure needs plasticity (a table or Johnson–Cook), and only explicit runs use it.
- For material axes, give the assignment a coordinate system in Properties
  ([Components](help:guides/components)).

A model is refused only for a study that solves its physics: a plastic steel still
serves a heat study on Elmer or FEniCSx.

## Mistakes to avoid

- Forgetting density for a modal study or a gravity load: `incomplete_material`.
- A material made by hand with no group: the fatigue tool can't take "Alloy 7075" for a
  steel or an aluminium, and a weld on it is refused. Give it a group.
- Editing a project material and expecting the library to change, or the reverse.
- Plasticity on a study run by Elmer or FEniCSx: refused. Use CalculiX, Code_Aster or,
  for static steps, MOOSE.
- Generic values are starting points. Use the supplier's data for a real design.

## For agents and scripts

[materials_library](help:mcp:materials_library) searches the library,
[material_check](help:mcp:material_check) says what a material lacks per solver and
analysis, and [materials_export](help:mcp:materials_export) writes your library inside
the project. Materials are added and assigned with [submit](help:mcp:submit). On the
command line: `puzzle materials-export`, `puzzle materials-import`,
`puzzle materials-remove` and `puzzle materials-duplicates`.

## See also

- [Material properties](help:reference/properties)
- [Components](help:guides/components)
- [Analyses](help:guides/analyses)
- [Studies and solvers](help:guides/studies-and-solvers)
