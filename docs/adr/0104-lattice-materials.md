# 0104. Lattice materials: a lattice region as a graded, orthotropic material

- Status: Proposed
- Date: 2026-11-22

## Context

A lattice part (gyroid or other sheet TPMS, strut lattices such as BCC or octet) can't be
meshed cell by cell beyond small parts (0100, route A). The usual engineering answer is
homogenisation: inside the lattice region, the material is replaced by an equivalent solid
with the lattice's effective properties. Those properties depend mainly on:
- the relative density ρ* (the solid's share of the volume);
- the cell type, with its symmetry (cubic for most TPMS and strut cells, orthotropic when
  cells are stretched);
- the base material.

They are usually given as laws such as Gibson–Ashby's E*/Eₛ = C ρ*ⁿ, fitted per cell type.

Puzzle already has the pieces:
- graded materials: E and k from fields, elements binned into materials within 0.5 %
  (0044 stage 3, `adapters/graded.py`);
- orthotropic elasticity and anisotropic conductivity, with material axes, written by
  CalculiX and Code_Aster (0020);
- imported fields;
- coordinate systems (0037, 0049);
- design packages that carry a lattice's description and density field (0101).

What's missing:
- a material that is a lattice;
- laws that turn density into properties;
- orthotropic values that vary per element;
- the check that homogenisation is valid at all.

## Decision

1. **A lattice material** is a library entry (0020) with `kind = "lattice"`. It holds:
   - the base material it is made of (a library entry);
   - the cell type (a name such as `gyroid-sheet` or `bcc-strut`), with its symmetry:
     isotropic, cubic or orthotropic;
   - **property laws**, each a function of ρ*: power laws C ρ*ⁿ per constant
     (E₁, E₂, E₃, G₁₂, G₂₃, G₁₃, ν₁₂, ν₂₃, ν₁₃, k₁, k₂, k₃, yield), or tables of ρ*
     against value, interpolated, with the range of ρ* they hold for;
   - a **stress concentration law**: the local peak stress in the cell per unit
     homogenised stress, against ρ*, so the real material's stress can be estimated
     (item 5);
   - where the laws came from: computed by 0105 (its run), or entered from a cited source.

   Puzzle ships no lattice laws until each is computed by 0105 or checked against its
   source. Gibson–Ashby forms are offered as templates with the constants left to fill.

2. **A lattice region** is a body (or bodies) whose component material is a lattice
   material, plus:
   - **relative density:** uniform, or a field (an imported field from a design package,
     0101; or a parameter, so optimisations vary it);
   - **cell axes:** the component's axes, a coordinate system (0049), or later a field of
     directions (conformal lattices);
   - **cell size:** for the validity check (item 4) and for submodels (0106).

   Mass uses ρ* times the base density, element by element, so mass operators and
   optimisation objectives are right.

3. **Graded orthotropic properties in the adapters.** `graded.py` bins elements by their
   density, not by one property, within the same 0.5 % tolerance on every constant. Each
   bin becomes a material: CalculiX `*ELASTIC, TYPE=ENGINEERING CONSTANTS` and
   `*CONDUCTIVITY, TYPE=ORTHO` with `*ORIENTATION`; Code_Aster `ELAS_ORTH` and
   `THER_ORTH` with `AFFE_CARA_ELEM` `MASSIF` angles. Elmer and FEniCSx take isotropic
   lattice materials first and refuse orthotropic ones by name until written
   (`Capabilities.lattice`).

4. **Validity checks before a run** (the Advisor, 0040; problems with codes):
   - **`lattice_cells_few`:** a dimension of the lattice region is less than about five
     cells: homogenisation doesn't hold there; check with route A or a submodel (0106);
   - **`lattice_density_range`:** ρ* outside the laws' range;
   - **`lattice_elements_coarse`:** elements much larger than the density field's
     variation (the grading is lost).

5. **Results:**
   - the homogenised stress and strain (the solver's), labelled as such;
   - a derived result, **estimated local stress**: von Mises of the homogenised stress
     times the stress concentration law at each element's ρ*, against the base material's
     yield and fatigue data (0026);
   - the relative density, drawn as a field.

   The estimate is marked as an estimate, and the Advisor suggests a submodel (0106) at its
   peak.

6. **Twins:**
   - the material builder's Lattice tab (laws, plots against ρ*, sources);
   - MCP `lattice_material` (create, check) and `lattice_check`;
   - the outline's "Lattice core: gyroid-sheet Ti-6Al-4V, ρ* 0.15–0.40 from field";
   - skill `lattices`.

7. **Tests:**
   - ρ* = 1 with laws that are exact there gives the base material's answer;
   - a bar with ρ* graded along it matches ∫F/(E*(x)A)dx within 1 %, as 0044's graded bar
     does;
   - a cubic lattice turned 45° by its cell axes gives the turned tensor's stiffness;
   - mass equals ∫ρ*ρₛ dV;
   - each warning raised;
   - with 0105: a gyroid block at three densities against route A's real geometry, within
     a tolerance set by 0105's fits.

## Consequences

- Lattice parts of any size run as ordinary solids, at the cost of trusting the laws. That
  cost is why 0105 (computing laws) and 0106 (checking cells) come with this record.
- Optimisation over density (uniform, or the parameters of a density field) needs no new
  geometry per point, only new properties: fast, with no remeshing noise.
- Binning grows the number of materials with the density's spread. The 0.5 % tolerance
  bounds the error, and the count is reported.

## Alternatives considered

- **Route A only:** exact, but impractical at size.
- **Isotropic laws only:** what graded materials do now. Wrong for most strut lattices,
  whose shear and axial stiffness differ by orders of magnitude, and for TPMS beyond
  moderate densities.
- **Shipping published laws:** quick, but each depends on the cell's exact geometry and
  the process. Computing them (0105) or citing a checked source keeps "results come only
  from runs" (0015).

## Review questions

1. Which cell types first? (Proposed: gyroid sheet, Schwarz-P sheet, BCC and octet struts.)
2. Elmer and FEniCSx orthotropic graded materials: needed in this record, or later?
