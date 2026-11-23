# 0106. Submodels: a detailed region driven by a coarser model's displacements

- Status: Proposed
- Date: 2026-11-22

## Context

A homogenised lattice (0104) gives the right overall stiffness and the homogenised stress.
The stress in the real cell walls is only estimated, by a stress concentration law. Where the
estimate is high, the real geometry of a few cells has to be checked. The standard method is
**submodelling**:
- cut a small region out of the coarse model;
- build it in detail;
- drive its cut boundary with the coarse model's displacements;
- solve it alone.

The same method serves ordinary parts too: a fillet, a weld toe or a bolt hole meshed finely
inside a coarse assembly. The design review's comparison with commercial tools lists "a
submodelling wizard on the existing field mapping" among its first fifteen gaps (0090,
item 10); this record is that, extended to lattices.

Puzzle has the parts:
- transfers that map a result onto another study's mesh (0009);
- displacements imposed from a field (0044);
- exports that mention submodels (0043: Abaqus decks);
- generators that can build the real geometry of a region (0102).

What's missing:
- a submodel study that ties these together;
- finding its cut boundary;
- checking that it is far enough from the stress peak.

## Decision

1. **A submodel** is a study with a **parent**: a study and its run, whose displacements
   (and temperatures, for thermal stress) drive the submodel's cut boundary. The submodel's
   component may:
   - be a finer mesh of the same geometry region (a box or a selection cut from the parent's
     geometry);
   - have different geometry in the region, which is the lattice case: the real cells built
     by a generator (0102) for a box around a point, from the same design and density field.

2. **The cut boundary is found, not picked.** It is the submodel's faces that lie inside the
   parent's volume, not on its outer surface, within a tolerance. Loads and supports of the
   parent that fall inside the region are carried over by selection names; the rest of the
   boundary is free.

3. **Driving it.** The parent's displacement is mapped onto the cut boundary's nodes (linear
   in the parent's elements, 0009's transfer) and imposed per node, step by step. A
   submodel of a homogenised lattice takes the homogenised displacement. That is the
   standard assumption, valid when the cut lies a few cells from the peak.

4. **Checks:**
   - **`submodel_boundary_stress`:** the submodel's stress at its cut boundary differs from
     the parent's there by more than a set share. The cut is too close to the peak, or the
     models disagree; move it out.
   - **`submodel_outside`:** part of the region lies outside the parent.
   - **Lattice:** the region spans fewer than about three cells round the point of interest.

5. **Results:**
   - the submodel's own results;
   - its peak against the parent's estimate: for a lattice, the real peak against the
     estimated local stress (0104 item 5), so the stress concentration law is checked where
     it matters;
   - the boundary check's numbers.

6. **From the Advisor:** at a homogenised lattice's estimated peak, or at a stress peak on a
   coarse mesh, the Advisor proposes a submodel there (its box, its cell count), as a
   proposal for agents (0015).

7. **Twins:**
   - Model → Studies → New submodel…;
   - `puzzle submodel PROJECT PARENT --box ...`;
   - MCP `submodel_create` (a proposal) and `submodel_check`;
   - skill `submodels`.

8. **Tests:**
   - **consistency:** a submodel of a solid region with the same mesh density as its parent
     reproduces the parent's stresses within the mesh's error;
   - **a fillet:** a coarse plate with a fillet, and a fine submodel round it reaching the
     stress concentration factor of Peterson's charts;
   - **a lattice:** a homogenised gyroid block and a three-by-three-cell submodel of real
     geometry, whose peak is compared with route A's whole-block peak at the same place;
   - the boundary check raised for a cut through the peak.

## Consequences

- Route B gets its check: estimated cell stresses can be confirmed where they matter,
  without meshing the whole lattice.
- Ordinary parts gain submodelling too, which commercial tools users expect.
- Submodels add a second run per check and a dependency between studies. The schematic
  (0058) shows the parent-to-submodel link as a transfer.

## Alternatives considered

- **Route A for the whole part:** exact but often impossible at size.
- **Stress concentration laws alone:** fast, but unchecked at the peak that decides the
  design.
- **Force-driven submodels** (tractions instead of displacements): less sensitive to
  stiffness mismatch between homogenised and real, but harder to balance; possible later as
  an option.

## Review questions

1. Should the submodel's geometry be cut from the parent automatically (a box boolean on the
   parent's geometry) when no generator is involved?
2. Thermal submodels (temperatures driving a detailed thermal model) in scope?
