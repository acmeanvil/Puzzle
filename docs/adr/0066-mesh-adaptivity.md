# 0066. Mesh convergence, error estimates and adaptive refinement

- Status: Built (2026-11-04; accepted 2026-11-03)
- Date: 2026-11-03

## Context

The Grasshopper review (ADR 0064A, row G3) accepted mesh sizes from a table:
refining where the last run's results say the mesh is too coarse. Several things
behind that are missing today:

- **No mesh convergence check.** ADR 0063 calls it "the honest answer" to mesh noise,
  and the Advisor names it, but nothing runs a study on a sequence of meshes and says
  whether its answer has converged.
- **No error estimate.** A result is shown without any measure of how far the mesh is
  from converged.
- **Sizes are only typed** (ADR 0019): a global size, sizes on selections, refinement
  near a selection, boxes and balls, boundary layers. They are Gmsh fields
  min-combined into a background field (`mesh/generate.py`). No size can come from
  data or a result.

What exists to build on:

- Gmsh can take a background size from a post-processing view (a `PostView` field: a
  size per node of an earlier mesh), combined with today's fields.
- The store keeps every run's mesh (meshes are stored once by content hash) and its
  results.
- Sweeps and optimisations (ADR 0018, 0063) already run one study at many points, each
  a stored, cached run.
- Derived results (ADR 0025) compute fields on demand from stored runs.

## Decision

1. **A mesh convergence study** (the first phase), two ways in (review answer 1):
   - a study's own `convergence` setting, for the quick check;
   - a **mesh study** object (kind `mesh_study`, under Studies, as an optimisation is)
     naming the study, the levels and the quantities, for full control and for
     several studies on one component.

   Either way it runs the study on a sequence of meshes:
   - Each level scales the recipe's sizes by a ratio (default 1.5, at least three
     levels).
   - Each level is a stored run, labelled as a point is ("mesh: 2.5 mm, 41 230
     nodes").
   - The quantities of interest are operators or result tools (ADR 0062, 0032), read
     at each level: a peak stress, a deflection, a reaction, a frequency, a pressure
     drop.
   - From the last three levels, Richardson extrapolation gives the observed order and
     the extrapolated value. Roache's grid convergence index (GCI, a safety factor of
     1.25) gives the uncertainty: "tip deflection 2.041 mm ± 0.3 %, converged".
   - A level whose order falls outside a sensible range, or whose results oscillate, is
     reported as not in the asymptotic range, not as converged.
   - The Advisor's Mesh step asks for it before results are trusted ("not checked",
     "converged within 0.3 %", "not converged: refine").
   - It is shown as a table and a plot of each quantity against elements, with the
     extrapolated value as a line.

2. **Error estimates, solver-neutral**, computed in Puzzle from the stored results,
   whichever solver ran them:
   - **Structural: Zienkiewicz–Zhu recovery.** Each element's stress comes from the
     stored displacement's gradient and the element's material (linear and quadratic
     tets and the other element types Puzzle reads). The recovered stress is the nodal
     average. Their difference in the energy norm gives a per-element error and a
     global relative error, "the energy-norm error is 4.2 %".
   - **Heat**: the same, on the flux from the temperature's gradient.
   - **Other fields (electromagnetics, CFD)**: a gradient-jump indicator on a chosen
     field, its jump across element faces. It gives relative, not absolute, error.
   - The estimate is a derived result field, "error indicator", drawn like any result,
     and a number on the run (the global error). The Advisor reads it: "error 12 % at
     the fillet: refine there".

3. **Sizes from data** (row G3):
   - A mesh recipe's control `size_field` takes a table (ADR 0064: x, y, z and size,
     or ids on an earlier mesh with a size) or a run's error indicator.
   - It becomes a Gmsh `PostView` background field, min-combined with the recipe's
     other controls, so typed controls still hold.
   - Its content hash covers the source (the table's value, or the source run's key),
     as a transfer's does (ADR 0009), so the mesh is reproducible and goes out of date
     when its source changes.

4. **Adaptive refinement**: a study's `adapt` setting repeats solve → estimate →
   new sizes:
   - Each element's new size is the old one × (target error / element error)^(1/p),
     where p is the element order, clamped per pass (at most 4× finer or 2× coarser)
     and between the recipe's minimum and maximum.
   - Each pass is a stored run with its mesh, labelled "pass 2: 63 104 nodes, error
     4.9 %".
   - It stops at a target the user picks (review answer 2): the energy-norm error, or
     a quantity of interest's change between passes, both defaulting to **2 %**. It
     also stops at a budget (passes, elements, time).
   - The passes show as optimisation points do (ADR 0063): a table, and a plot of error
     and the quantities against elements.
   - The final pass is the study's result. Earlier passes' runs are kept for review by
     default; an option deletes them when the run finishes, keeping their table (review
     answer 5).

5. **Solvers and meshers**:
   - **Solvers**: every finite-element adapter, since the estimate is Puzzle's own.
     CFD uses the gradient indicator on velocity or a chosen field; boundary layers
     (ADR 0019) are kept as their own control.
   - **Gmsh**: takes the size field directly.
   - **Netgen**: supported as an adjunct to Gmsh (review answer 3), through its
     mesh-size file of points with sizes; coarser than Gmsh's field, and said so.
   - **Anisotropic adaptation** (review answer 4: now): elements stretched along a
     metric from the field's Hessian, by MMG (`mmg3d`, LGPL as a separate program,
     conda-forge). Gmsh's named groups are carried through by MMG's references, and
     checked after each pass. It is for CFD (boundary and shear layers) and thin
     features.

6. **Twins**:
   - The CLI: `puzzle convergence PROJECT STUDY` and `puzzle adapt PROJECT STUDY`, each
     with `--levels`/`--target`/`--budget`.
   - MCP `mesh_convergence`, `mesh_adapt` (at "act", as runs are) and `error_estimate`.
   - The outline says each study's convergence state.
   - A skill `mesh-convergence`: when to run it, reading the GCI, what an oscillating
     or super-convergent sequence means, and that stress at a re-entrant corner never
     converges.

7. **Tests**:
   - A cantilever's tip deflection converging to Euler–Bernoulli plus shear, with the
     observed order near 2 for quadratic tets.
   - The ZZ estimate falling at the expected rate under uniform refinement.
   - A plate with a hole (Kirsch, Kt = 3) adapted to 2 % error in fewer elements than
     uniform refinement needs.
   - An L-shaped corner's error refusing to converge, reported as a singularity.

8. **Phases**:
   1. Convergence studies (the study setting and the mesh study object) with GCI, the
      table and plot, the Advisor's step.
   2. Error estimates (ZZ structural and heat, gradient jumps), the indicator field.
   3. Sizes from data (tables and runs) and adaptive refinement on Gmsh and Netgen,
      with the 2 % default target and the keep-passes option.
   4. Anisotropic adaptation with MMG, and CFD indicators.

**Built (2026-11-15), decision 7's last two tests** (ADR 0072's list):

- The plate with a hole (`test_adapt_solves.py`
  `test_a_plate_with_a_hole_adapts_where_the_stress_concentrates`, CalculiX): a quarter
  of a 200 × 200 × 5 mm plate with a 20 mm hole at 10 MPa. A plate in tension is mostly
  uniform stress, so 2 % came on the first 12 mm mesh (1.55 %); the test adapts to
  0.5 %: 802, 2214, 2786, 3305 elements at 1.55, 0.62, 0.50, 0.46 %, where a uniform
  mesh of 3998 elements gives 0.89 %. The peak is 3.14 of the gross stress against
  Heywood's 3.03 for the finite width (+3.7 %, held to 5 %: a 5 mm plate's mid-plane
  peak sits above plane stress).
- The singularity: `convergence.verdicts` reports a quantity **diverging** when each
  finer mesh moves it as much as the last did, the same way (no order or GCI), the
  stress at a re-entrant corner growing as h^(λ−1) with Williams' λ = 0.5445 at 270°
  (`tests/test_convergence.py`). Adaptivity in the energy norm still converges there;
  it is the peak that doesn't.
- Also fixed: 2D meshes' refinement ratio (a square root, not a cube root) and adaptive
  passes on 2D meshes and on a named field (ADR 0072).

## Consequences

- Results come with a stated discretisation error, and the Advisor can say whether a
  mesh is fine enough instead of leaving it to judgement.
- Adaptive runs store several meshes and runs per study, and the store grows with
  them; the passes are deletable like any runs.
- A solver-neutral estimate needs each element type's shape-function gradients in
  Puzzle (not only the solvers'). This is work per element family, but it is checked
  against closed forms like everything else.
- Singularities (re-entrant corners, point loads) make convergence studies say "not
  converged" forever. The skill and the Advisor must explain that this is the model,
  not the mesh.

## Alternatives considered

- **Solvers' own estimators** (Code_Aster's `ERME_ELEM`, Elmer's adaptive meshing):
  real, but different on each solver, and missing on CalculiX and FEniCSx. Puzzle's
  own estimate compares like with like across a shoot-out.
- **Uniform refinement only**: simple, and enough for the convergence check (item
  1). It wastes elements away from the stress raisers, which is what adaptive
  refinement fixes.
- **MMG remeshing** (LGPL, conda-forge): strong for anisotropic metrics, but it
  remeshes outside Gmsh's named groups. That is question 4, not the default.

## Review questions

1. A convergence study as a study setting (`convergence`, as proposed) or its own
   object (like an optimisation)?
2. The default target for adaptive refinement: 5 % energy-norm error, or a quantity of
   interest's change (say 1 %)?
3. Netgen: coarser support through its size file, or adaptive refinement on Gmsh only?
4. Anisotropic adaptation (MMG, metric from the Hessian) for CFD and thin features:
   now, later or never?
5. Should passes before the final one be kept as runs, or deleted when the adaptive
   run finishes (keeping only their table)?

## Review (2026-11-03)

The maintainer's answers:

1. Both: a study's `convergence` setting and a mesh study object (item 1).
2. The target is the user's choice (energy-norm error or a quantity's change),
   defaulting to 2 % (item 4).
3. Netgen supported, as an adjunct to Gmsh (item 5).
4. Anisotropic adaptation now, with MMG (item 5, phase 4).
5. Earlier passes: kept for review by default, deleting them an option (item 4).

## Phase 1 (built, 2026-11-04)

- `puzzle/convergence.py`: `levels` plans the meshes (each recipe size divided by
  ratio^k; transfinite counts multiplied; Gmsh's `Mesh.MeshSizeFactor` when the recipe
  has no global size; Netgen refused without one). `run` solves each level as the
  study's own stored run (labels `mesh: level 2: 4 mm`, cached by run key, so a check
  resumes) or, `read_only`, reads back what ran. `verdicts` applies Roache's GCI to the
  three finest: refinement ratios from the element counts, observed order by
  fixed-point iteration, extrapolated value, GCI with safety 1.25, and states
  converged, not converged, oscillating, not in the asymptotic range (order outside
  0.5 to 6) and too few levels. `settings`, `report` and `lines` are shared by the
  clients.
- Schema: `Convergence` (levels, ratio, target, quantities as `DesignOutput`s) on
  `Study.convergence` (left out of the study's hash), and `MeshStudy` (kind
  `mesh_study`) for several checks of one study. The default quantity is the largest
  value of the study's first result.
- The Advisor's Mesh convergence step reads the verdicts, never solves: "1 of 3 meshes
  run", "converged within 0.03 % (GCI)", or "needed" with Check mesh convergence….
- CLI `puzzle convergence PROJECT STUDY [--levels] [--ratio] [--target] [--points]
  [--json]` (exit 0 only when converged); MCP `mesh_convergence` (solving needs "act");
  GUI: a study's Check mesh convergence… (one form; the settings kept on the study as
  one Edit), run in the background, and the Convergence panel (`gui/convergence_panel.py`:
  the meshes' table in display units to six digits, each quantity plotted against
  elements with its extrapolated line, the verdicts, Run the rest). Skill
  `mesh-convergence`. The outline gives each check's settings and the meshes run;
  the schematic draws a mesh study right of its study ("drives"), with the meshes run
  and the verdict.
- Benchmark `tests/integration/test_mesh_convergence.py` (CalculiX): the 200 × 20 × 6
  mm steel cantilever on second-order tets from 8 mm converges with observed order
  4.1 and GCI 0.03 %, extrapolated 3.5013 mm against Timoshenko's 3.5297 mm (−0.8 %,
  the wide beam's Poisson stiffening). First-order tets from 4 mm lock and are
  reported not converged (GCI 26 %), their extrapolation nearer the answer than the
  finest mesh.

## Phase 2 (built, 2026-11-04)

- `puzzle/post/estimates.py`, solver-neutral, from the stored nodal field, the mesh and
  the component's materials (isotropic E and ν, or k; a material's single values, not
  its temperature tables):
  - Zienkiewicz–Zhu: each element's stress (Voigt) or flux −k∇T from the field's
    gradient at its nodes, recovered by a volume-weighted nodal average per material
    (an interface's jump is not an error), and the difference in the energy norm per
    element. The rule is 4-point Gauss on linear tets, and the 4-point rule on the
    eight sub-tetrahedra (32 points) on quadratic ones. The model's
    η = √(Σe² / (Σe² + ΣU²)).
  - The gradient jump across each interior face, ½ Σ h_F A_F |[σ n]|² / E (heat: / k),
    vectorised over the faces; boundary faces are left out (their loads are not
    known). On any nodal field (`field` mode: each component's gradient, unit
    weight), as the relative indicator for other physics.
  - `Estimate.ratio(target)` is Zienkiewicz–Zhu's refinement ratio, and
    `sizes(target)` gives h ξ^(−1/p) (phase 3 meshes from it). `fields` gives element
    fields `error_estimate`, `error_ratio`, `error_jump` and the global
    `error_relative`. `of_run` reads a run.
  - Linear and quadratic tets; other element types are left out with a note.
  - `hot_spots` (the largest errors with their centres and the selections they
    touch), `summary` and `words` ("error 4.2 % (energy norm), largest at
    B/Fillet: refine there").
- Shown: a derived result of method `error_estimate` (`source`, `error_target`, a
  `quantity` for another field; ADR 0025) draws the element fields in the results
  view ("Error estimate (energy norm)", "Refinement ratio (above 1: refine)",
  "Gradient jump indicator"), with the relative error as its note. The GUI makes it
  from a study's or run's New error estimate… (one form; its fields from the run). The
  Advisor's Results step says the newest run's estimate (cached per run; left out
  past 100 000 elements). CLI `puzzle error-estimate`, MCP `error_estimate`; the
  skill `mesh-convergence` covers both.
- Verified (`tests/test_estimates.py`, on a cube of Kuhn tets with exact fields):
  - zero error for linear fields;
  - effectivity 1.01 against the exact energy-norm error of u = (x², 0, 0) on linear
    tets;
  - observed orders 1.0 (linear tets) and 1.96 (quadratic tets);
  - no false error at a conductivity interface.

  On CalculiX (`tests/integration/test_error_estimates.py`), the cantilever's η goes
  3.17, 2.23, 2.12 % on quadratic tets (flattening at the clamped root's singular
  edges, where the largest element errors sit) and 64, 54, 43 % on linear tets
  (locking). The jump indicator reads about 4× the exact error: an indicator, not a
  measure.

## Phase 3 (built, 2026-11-04)

- `puzzle/mesh/size_field.py`: `Sizes` (points, sizes, tetrahedra).
  - Sources: `from_estimate` (an estimate's h ξ^(−1/p), clamped 4× finer and 2×
    coarser per pass and to the recipe's sizes, each corner node taking the smallest
    of its elements) and `from_points` (a table's points, joined by Delaunay).
  - `gmsh_field`: a list-based "SS" view read by a PostView field, min-combined with
    the other controls.
  - `netgen_file`: Netgen's `meshsizefilename` of points and sizes, each at most the
    recipe's size.
  - `resolve`: a control's sizes from its run or its table operator (x, y, z and
    size columns).
- The mesh control `size_field` (`run` or `table`, `target`, `field`, `finer`,
  `coarser`) carries the source run's id, which is part of the recipe's hash.
- `puzzle/adapt.py` and `Study.adapt` (`Adapt`: target, criterion `energy` or
  `quantity` with quantities, passes, max elements, keep passes; left out of the
  study's hash): pass 1 is the study's own recipe. Each later pass adds one size
  field from the pass before's run, and each pass is a stored run labelled
  `adapt: pass k`, found again by its run key (resume). It stops when the criterion
  holds or at the budget. The table goes to `results/adapt/<study id>.json`, and
  earlier passes' runs are deleted when asked.
- CLI `puzzle adapt PROJECT STUDY [--target] [--budget] [--max-elements]
  [--delete-passes] [--points] [--json]`; MCP `mesh_adapt` (solving needs "act");
  GUI a study's Adapt the mesh… (one form, the settings kept on the study) and the
  Convergence panel's passes view (from the kept table, so deleted passes still
  show); the outline says each study's adaptive settings and passes run; skill
  `mesh-convergence`.
- Verified:
  - `tests/test_size_field.py`: a table grading a Gmsh box from 0.02 to 0.2 m, and
    Netgen's file.
  - `tests/test_adapt.py`: the loop on a stand-in, converging in three passes,
    resuming, deleting and the quantity criterion.
  - `tests/integration/test_adapt_solves.py` (CalculiX): the cantilever adapted with Gmsh to
    1.24 % in 1273 elements (uniform refinement took 3037 for 2.12 %), the tip within
    0.2 % of the converged value; with Netgen 3.94 → 1.71 % over its passes.

## Phase 4 (built, 2026-11-04)

- `puzzle/mesh/mmg.py`: anisotropic adaptation with MMG (`mmg3d_O3` from the pixi
  `mmg` environment through conda-forge's `mmgpy` on linux-64, osx-64 and win-64, and
  its `mmgsuite` (MMG 5.8.0 itself, no VTK) on osx-arm64, where mmgpy has no build
  (2026-12-13); not on linux-aarch64; or `PUZZLE_MMG`), run as a separate program on
  Medit files.
  - The metric is built from the field's Hessian: its gradient recovered at the
    nodes, then the gradient of that, symmetrised. Eigenvalues are
    λ = (2/9) |μ| / (target × range), clamped to the sizes and to a `stretch` aspect
    ratio. The `.sol` holds the tensor in Medit's order (m11 m12 m22 m13 m23 m33),
    checked against an elongated metric.
  - Gmsh's entities become MMG's references: bodies on tetrahedra, faces on
    triangles (interfaces between bodies too), curves as ridges, geometric points as
    required corners. The mesh read back is rebuilt by them into the same blocks and
    named groups.
  - Second order adds edge midpoints, since MMG's elements are straight-sided. Other
    volume elements (a boundary layer's prisms) are refused.
- `Adapt.method = "anisotropic"`: each pass after the first remeshes the pass
  before's mesh by MMG, along `field`'s Hessian (a vector's magnitude; default the
  run's displacement, velocity or temperature) and hands it to `run_study(meshed=)`.
  Its run key comes from the study's, the source run and the settings, so it resumes.
- CFD: a finite-volume run's cell values are averaged to the nodes by volume
  (`estimates.nodal`), so the jump indicator and MMG's metric work on OpenFOAM and
  Code_Saturne results.
- GUI: the Adapt the mesh… form's Elements choice; CLI `adapt --anisotropic`; MCP
  `mesh_adapt(method=)`.
- Verified:
  - `tests/test_mmg.py`: a tanh layer on a cube gives elements 4:1 across it in two
    passes, with the named face kept on its face, at first and second order.
  - `tests/integration/test_adapt_solves.py`: a steel bar heated at one end for 2 s (an erfc
    layer) from 10 mm tets, adapted to 0.2 %. MMG reached 0.041 % in 2056 elements and
    isotropic Gmsh 0.180 % in 1711 (measured again 2026-11-16 with the 3D constant 9/32), each in two passes, within 0.6 K of the erfc
    solution (the rest is the time step's).
  - On the cantilever, MMG brings nothing: displacement has no layer to stretch
    along, so structural studies should stay isotropic.

## Amended (2026-11-17, ADR 0090 package 9)

Adaptive refinement is for 3D tetrahedral meshes: 2D and other meshes are refused before anything is solved. Deleting passes keeps the last pass that ran.
