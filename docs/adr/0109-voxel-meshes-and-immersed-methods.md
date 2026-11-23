# 0109. Voxel meshes now, immersed methods researched

- Status: Proposed (voxel meshes); research (immersed methods)
- Date: 2026-11-22

## Context

Implicit geometry is a field: the part is wherever f(x, y, z) ≤ 0. Meshing it with elements
that follow its surface (route A) means turning the field into triangles, then meshing
again. For intricate or fast-changing designs (every field-loop iteration, 0108), that is
slow and can fail. Two families avoid a fitted mesh (0100, route D):
- **Voxel meshes:** the occupied cells of a regular grid become hexahedra. They're simple,
  robust and immediate from a field. The boundary is stair-stepped; smoothing the boundary
  nodes onto the field's zero level reduces that.
- **Immersed (fictitious-domain) methods:** finite cell, CutFEM, shifted boundary. A
  background grid with the boundary handled inside the cut cells. Accurate without a fitted
  mesh, but they are a new kind of solver, not an input to Puzzle's existing ones.

Puzzle will have volume mesh import (0103) and homogenisation (0104, 0105). Its solvers
handle hexahedra (0082). No adapter has an immersed method.

## Decision

1. **Voxel meshes, as a mesh part (0103).** A design package (0101) may carry an implicit
   part as a **voxel grid**: VTI image data with either occupancy (0/1) or the signed
   distance at grid points, with the grid's spacing and origin. Puzzle turns it into
   hexahedra:
   - every cell whose centre is inside (distance ≤ 0), linear hexahedra by default,
     quadratic on request;
   - **boundary smoothing** (with a distance field): boundary nodes moved toward the zero
     level, a set number of passes, each checked by the quality floor (0019). A node whose
     move would invert or degrade an element stays;
   - selections: the voxel boundary grouped by orientation and by the design's named
     regions where the package gives them per cell.

2. **Voxel size is a convergence question.** Mesh convergence (0066) runs on voxel parts by
   asking the generator (0102) for grids at several spacings, and the convergence check
   (GCI) reports as it does for recipes. A voxel part with no generator can't converge, and
   says so.

3. **Hexahedral elements per solver:** CalculiX C3D8I or C3D20R, Code_Aster HEXA8 or HEXA20,
   Elmer and FEniCSx hexahedra (0082's element choice). Fully integrated linear bricks are
   refused for bending-dominated parts by the existing element advice.

4. **Immersed methods are research,** recorded here so the choice is made by evidence:
   - **candidates:**
     - the finite cell method or CutFEM on FEniCSx (custom PDEs, 0012; needs cut-cell
       quadrature, not in dolfinx itself);
     - the shifted boundary method on MFEM (BSD; a new adapter);
     - a commercial engine's approach (Intact Solutions) as the reference for what is
       possible;
   - **criteria to adopt one:**
     - beats voxel meshes with smoothing on accuracy per degree of freedom on the
       benchmarks below;
     - handles Dirichlet supports on curved boundaries;
     - runs on the platforms Puzzle supports (0013);
     - can be packaged.
   - Until then, nothing is built beyond a prototype outside Puzzle.

5. **Twins:**
   - voxel parts import through `design_import` (0101) and `mesh_import` (0103);
   - `puzzle voxel-mesh FILE --smooth N` to preview the mesh and its quality;
   - skill `meshing` (voxel section).

6. **Tests:**
   - a voxelised cantilever converging to Timoshenko's tip deflection as the spacing halves,
     with and without smoothing (smoothing reaching a given error at a coarser spacing);
   - a voxelised plate with a hole reaching Kirsch's stress concentration more slowly
     without smoothing (the stair-step error shown);
   - a smoothed boundary never below the quality floor;
   - a gyroid block voxelised against route A and route B (0104), the three-way comparison
     0100 asks for.

## Consequences

- Any implicit design can be simulated at once at some accuracy, with no surface meshing.
  That's valuable inside fast loops (0108) and for designs too intricate to triangulate
  well.
- Voxel meshes are large for thin features (several voxels across each wall). For thin-walled
  lattices, route B or C remains the practical answer, and the skill says which to use when.
- Immersed methods stay out of Puzzle until a prototype proves itself on the benchmarks.

## Alternatives considered

- **Building an immersed solver now:** the most accurate route D, but a new solver kind with
  its own maintenance; voxels with smoothing cover most needs first.
- **Octree (adaptive) voxels:** fewer elements, but hanging nodes need constraints in every
  solver; possible later through 0103 if the design program makes conforming transitions.
- **Marching cubes and tetrahedral meshing of the result:** that is route A, already
  covered.

## Review questions

1. Should voxel meshes also support the homogenisation of voxelised unit cells (0105) through
   FFT-based methods, or stay FE only?
2. Is an MFEM adapter worth a prototype now, or only after voxels have been measured?
