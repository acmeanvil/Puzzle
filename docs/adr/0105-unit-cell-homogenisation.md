# 0105. Unit-cell studies: computing a lattice's effective properties

- Status: Proposed
- Date: 2026-11-22

## Context

Lattice materials (0104) need laws that turn relative density into effective properties.
Published laws exist for common cells, but they depend on the exact cell geometry (wall or
strut shape, node fillets) and are often fitted over a narrow density range. The reliable way
is to compute them: mesh one periodic cell, apply each unit strain with periodic boundary
conditions, and average the stress. That gives the full stiffness tensor. The same works for
conductivity.

Puzzle already has:
- linear periodic symmetry by translation on CalculiX (solid, heat) and Code_Aster (solid)
  (0081);
- sweeps and generators that produce a cell at each density (0018, 0102);
- results integrals (0015's `result_integral`);
- orthotropic materials (0020).

What's missing:
- periodic meshes: matching nodes on opposite faces, which 0081's node pairs need;
- a study that applies the six strain cases and averages;
- fitting the laws.

## Decision

1. **A homogenisation study** (a study step `homogenisation`, solid mechanics and heat) on a
   component that is one cell (a periodic box), from a generator (0102) or any geometry. It
   runs:
   - **elastic:** six load cases, the unit macroscopic strains ε₁₁, ε₂₂, ε₃₃, γ₁₂, γ₂₃,
     γ₁₃, each applied through periodic conditions with the corner node held. The
     volume-averaged stress of each gives one column of the 6×6 effective stiffness tensor
     C*;
   - **heat:** three unit macroscopic gradients, giving the 3×3 conductivity tensor k*;
   - **stress concentration:** each case's peak von Mises in the cell over the averaged
     stress's von Mises.

   Averages are over the whole cell's volume (voids count as zero), by 0015's integrals.

2. **Periodic meshes.** A recipe control `periodic` (box faces by pairs: x−/x+, y−/y+,
   z−/z+) makes Gmsh mesh opposite faces as copies (`setPeriodic`), so every node has its
   partner. A cell that isn't periodic (faces don't match within a tolerance) is refused with
   the largest mismatch.

3. **Solvers:** CalculiX and Code_Aster first, through 0081's periodic equations extended
   from symmetry to an imposed macroscopic strain (the equations' right-hand sides).
   FEniCSx with `dolfinx_mpc` when that joins Puzzle's environment.

4. **Results:**
   - C* and k*, with their symmetry checked: the tensor's asymmetry, and whether it is
     isotropic, cubic or orthotropic within a tolerance;
   - engineering constants (E₁…ν₁₃) from C*;
   - the stress concentration factors;
   - reported in a table and stored with the run.

5. **Fitting laws.** A homogenisation study swept over relative density (by a generator
   parameter or sweep, 0102 and 0018) fits each constant's law against ρ*:
   - a power law C ρ*ⁿ by least squares in log-log;
   - or a table;
   - with the fit's error shown, as response surfaces show theirs (0063).

   **Save as lattice material** writes a 0104 entry with the cell type, the base material,
   the laws, their range, and the runs they came from.

6. **Twins:**
   - `puzzle homogenise PROJECT STUDY [--fit] [--save NAME]`;
   - MCP `homogenisation_results` and `lattice_fit` (saving is a proposal at "propose");
   - skill `lattices` (shared with 0104).

7. **Tests (closed forms and bounds):**
   - a solid cell (ρ* = 1) returns the base material's C exactly (to solver precision);
   - a layered cell of two materials gives the Voigt (along the layers) and Reuss (across)
     values exactly;
   - every computed C* lies within the Hashin–Shtrikman bounds for its ρ*;
   - a simple cubic strut cell at low density approaches Gibson–Ashby's stretch-dominated
     slope (n → 1);
   - the conductivity of the layered cell matches series and parallel values;
   - a non-periodic cell is refused.

## Consequences

- Lattice laws become Puzzle runs, traceable to their meshes and solvers, so route B's
  answers rest on computed numbers, not on borrowed ones.
- A density sweep of a TPMS cell is tens of solves on fine meshes (thin walls need small
  elements). A mesh convergence check (0066) on one density belongs to the procedure; the
  skill says so.
- 0081's periodic conditions gain a second use, and its benchmarks cover both.

## Alternatives considered

- **Published laws only:** quick but unverifiable for a given cell (0104).
- **Asymptotic or FFT-based homogenisation** (fast on voxels): attractive for 0109's voxel
  grids, but a new solver type; periodic FE uses what Puzzle has. Revisit with 0109.
- **Kinematic (affine) boundary conditions instead of periodic:** simpler, but they
  over-stiffen the cell; periodic conditions are the standard.

## Review questions

1. Is the heat case (k*) needed now, or after the elastic one?
2. Should plastic and fatigue behaviour of cells (yield surfaces) be in scope, or only the
   elastic and thermal tensors with stress concentration?
