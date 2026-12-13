# 0111. Add MOOSE for coupled multiphysics and Palace for full-wave electromagnetics

- Status: Accepted as written (maintainer, 2026-12-03), with the amendment at the end;
  being built: hyperelasticity on CalculiX and Code_Aster, step 0, MOOSE single physics
  (step 2) and Palace eigenmodes (step 3) begun; steps 4 and 5 built in part; step 6
  (MOOSE's large deflection, plasticity, Neo-Hookean) built 2026-12-06; step 2 completed
  and the way in (New analysis, solver choice, the Advisor), MOOSE's body loads, settings
  and pass-through, and temperature-dependent elasticity built 2026-12-07
- Date: 2026-12-03

## Context

Two things Puzzle's eight solvers (ADR 0012 as amended) do not do:

- **Physics solved together.** A Puzzle study solves one physics; physics meet through
  transfers (ADR 0009), one way, one study after another. `Component.couplings` are
  read by CalculiX alone and the other adapters refuse them (ADR 0090 package 5).
  Thermo-mechanical contact whose gap conductance follows the pressure, Joule heating
  in a part that deforms, a temperature that changes the stiffness that changes the
  temperature: none can be run as one solve. ADR 0072 lists two-way coupling as a
  later decision.
- **Electromagnetic waves.** Magnetics here is low frequency (ADR 0047: A–V, lowest-order
  edge elements on tetrahedra, displacement current neglected). Resonant cavities,
  ports, S-parameters and radiation are outside every adapter. ADR 0012 set Palace
  aside "for now".

The maintainer asked (2026-12-03) for MFEM, deal.II and MOOSE to be weighed against
the line-up. MFEM and deal.II are C++ libraries: an adapter would be a driver of ours
with every physics written and benchmarked by us, deal.II's compiled, and MFEM through
PyMFEM would repeat FEniCSx's role. Two programs built on such libraries are ordinary
adapters instead (an input file, a mesh, a run, results), and each fills one gap:

**MOOSE** (Idaho National Laboratory; checked 2026-12-03, by search, not yet by a run):

- LGPL 2.1; built on libMesh and PETSc, with an optional MFEM backend this ADR does not
  use;
- a combined program holding its physics modules (solid mechanics, contact, heat
  transfer, electromagnetics, Navier–Stokes, phase field, porous flow, level set,
  fluid–structure interaction and others), every variable in one Newton solve, or
  several inputs coupled by its MultiApps and Transfers;
- contact: frictionless, frictional and glued, node-on-face and mortar; whether mortar
  friction holds on 3D second-order meshes is not confirmed;
- driven by a text input file (`.i`); to confirm in step 0: reading Gmsh `.msh` or
  Puzzle's Exodus II with named side sets, and which of its outputs (Exodus, VTK, CSV)
  Puzzle reads back by node id;
- runs: an official image `idaholab/moose` (about 1.8 GB), Apptainer definitions, conda
  packages from INL's own channel for Linux and both Macs (dated builds, not
  conda-forge); no native Windows (WSL, called experimental).

**Palace** (AWS; checked 2026-12-03, by search, not yet by a run):

- a parallel finite-element program on MFEM for 3D electromagnetics; documentation up
  to v0.16.0; licence believed Apache-2.0, to confirm in step 0;
- problem types `Eigenmode`, `Driven` (frequency domain), `Transient`, `Electrostatic`,
  `Magnetostatic` (and `BoundaryMode`); excitation by lumped ports, numeric wave ports
  or surface currents;
- driven by one JSON file and a mesh (Gmsh among its formats, to confirm); output as
  CSV (`port-S.csv`, `port-V.csv`/`port-I.csv`, `terminal-C.csv`, `terminal-M.csv`,
  eigenfrequencies and quality factors) and fields under `paraview/`;
- no official image found: its documentation builds one with Spack
  (`spack install palace`, `spack containerize`); no conda package, no Windows build.

Constraints that shape the decision: macOS's installer already links its solver
environments after installing because linking them took too long (ADR 0068 decision
10), so the installers must not grow; neither program runs natively on Windows; and an
adapter claims a capability only once its benchmark passes (ADR 0006).

## Decision

### 1. Two adapters, each a separate program

`moose` and `palace` join the plug-in entry point (`puzzle.adapters`). Neither is
linked or modified, so Puzzle's GPL-3.0-or-later is unaffected; `puzzle.licences`
names each program, its licence and its source, and Help → Licences shows them.

| Adapter | Role | Shoot-out partners |
| --- | --- | --- |
| `moose` | Several physics of one component solved together; alone, a further structural and thermal solver | CalculiX, Code_Aster, Elmer, FEniCSx on single physics |
| `palace` | Electromagnetic waves: eigenmodes, driven and transient ports; capacitance and inductance matrices | Elmer and FEniCSx on electrostatics and magnetostatics; none yet on waves |

### 2. Runtimes: containers first, the installers unchanged

- **MOOSE**: the official image pinned by digest, listed in
  `jobs.runtime.PUBLISHED_IMAGES` (pulled on first use where an engine answers, as
  OpenCourant's) and in `CONTAINER_FIRST` on every platform.
- **Palace**: Puzzle's own image, `containers/palace/` (built from a pinned release,
  MPI, its direct and eigenvalue solvers), built and cached by `solvers.yml` like
  Elmer's. Publishing it to a registry so users pull instead of build is an outward
  publish and waits for the maintainer's word; until then `puzzle solvers` says how to
  build it.
- **Windows without Docker**: Puzzle's WSL machine (`jobs/machine.py`), a distribution
  per solver imported from the image.
- **A build of the user's own**: `PUZZLE_MOOSE_PATH`, `PUZZLE_PALACE_PATH`; MOOSE's
  conda environment is found this way and is not a pixi environment (a second channel
  in `pixi.lock` is not taken on).
- **Remote hosts and the job runner** (ADR 0021, 0067): Apptainer or a native install;
  warm containers (ADR 0072) in sweeps and optimisations.
- **Parallel runs**: Parallel processes per run becomes `mpiexec -n P` for both, cores
  shared as elsewhere (ADR 0053).
- Nothing is added to the installers. Native packaging is not part of this ADR.

### 3. MOOSE: a coupled study is the existing model, solved together

No new study kind. The model already says what is coupled:

- a study whose component carries several physics and `Component.couplings` between
  them is written as **one MOOSE input**, every unknown in one solve; on the other
  adapters such a study stays refused, with the refusal naming MOOSE;
- couplings claimed in order, each with its benchmark: thermal expansion (heat and
  solid mechanics), contact whose heat passes by gap conductance, Joule heating
  (electric conduction, heat, then solid mechanics), temperature-dependent elastic
  properties;
- single physics first, since it proves the chain: static, steady and transient heat,
  then modal if its eigen-solver proves usable; fixed, displacement, force, pressure,
  temperature, heat flux, convection, body loads; bonded, frictionless and frictional
  contact; plasticity from the material's table; large deflection;
- hyperelasticity (refused everywhere today) is claimed here first if its benchmark
  passes; writing it for CalculiX and Code_Aster as well goes on ADR 0072's list;
- written: `job.i` (blocks and side sets by Puzzle's safe group names, SI throughout,
  only settings that are set), the mesh in whichever format step 0 proves, `run.sh`;
  read: fields mapped back by node id, reactions, contact pressure and gap, a step per
  output time;
- shared settings through `settings_schema()`, pass-through as input-file overrides by
  block path (`moose/expert.py`, checked: placed or refused, never dropped);
- MultiApps (several inputs exchanging fields) are not written in this ADR: one input,
  one solve.

### 4. Palace: a new physics, `electromagnetic_waves`

- **Physics and features** (`model/catalog.py`, so the add menus follow):
  `lumped_port` (impedance, direction, excited or not), `wave_port`,
  `perfect_conductor`, `absorbing_boundary`, `surface_impedance` (a wall's conductivity
  and thickness), `surface_current`, `terminal`; an open boundary left alone is a
  perfect magnetic wall, said in the form.
- **Material properties** (`materials/registry.py`): relative permittivity and
  permeability, loss tangent, conductivity; `needs_for` makes them required here.
- **Steps**, the existing kinds:
  - `modal` → `Eigenmode` (modes, a lowest frequency, which is required and non-zero);
  - `frequency_domain` → `Driven` (the same `frequencies` settings as harmonic steps);
  - `transient` → `Transient` (an `Amplitude` on the excited port);
  - `stationary` in `electrostatics` or `magnetic_fields` → `Electrostatic` or
    `Magnetostatic` with terminals, Puzzle's existing features mapped where they fit
    and the rest refused.
- **Results**: `electric_field`, `magnetic_flux_density`, energies as global fields;
  a step per mode (value = frequency, with its quality factor) or per frequency;
  S-parameters, port voltages and currents as global fields per step and as a table
  kept in the run folder; capacitance and inductance matrices as tables.
- **Order**: Palace's polynomial order is a solver setting (default 2); fields are read
  back at Puzzle's nodes. How its high-order ParaView output maps onto Puzzle's mesh is
  step 0's question.
- **A mesh check before solving**, beside the skin-depth one (`puzzle/magnetics.py`):
  elements per wavelength in each material at the highest frequency, a warning below
  the count the order needs.

### 5. Infrastructure every adapter brings

- `Capabilities` for both; the written-or-refused matrix (ADR 0090 package 5) picks the
  new features up from the catalog and both adapters must pass it.
- Progress (ADR 0054): MOOSE's nonlinear and linear residuals per time step, Palace's
  frequency or mode count and solver residuals; `solver_logs.classify` markers for
  each; `progress.diagnose` for a diverged coupled solve. MOOSE's built 2026-12-06
  (`adapters/moose/progress.py`): time steps, a cut-back as the same step again,
  Newton's |R|/|R0| against max(nl_rel_tol, nl_abs_tol/|R0|) (it stops on either),
  PETSc's divergence reason in words, `*** Warning ***`/`*** ERROR ***` blocks (Info
  left out; a set-up warning runs into the header with no blank line), equations from
  the nonlinear system; "Aborting as solve did not converge" follows every failed
  attempt, so the run gives up only at its end. No trackers (the Exodus file is read
  whole) and no linear residuals (written with `print_linear_residuals = false`). The
  existing markers class its lines already. Tests: `tests/test_progress_moose.py` on
  recorded runs (static, transient, a cut-back run), `test_moose.py`
  `test_progress_follows_the_solve` live.
- The element library (ADR 0082): a module each.
- Exports (ADR 0043): Touchstone (`.sNp`) for S-parameters.
- Operators (ADR 0062, 0071): S-parameters and modes arrive as `series` and tables with
  no new operator types; a recipe cluster for |S| in dB and phase.
- Agent (ADR 0057): skills `coupled-multiphysics` and `rf-electromagnetics`; MCP tools
  `couplings` (list, add, remove), `ports` (list, add) and `em_results` (modes,
  S-parameters, matrices), each in `agent/toolsets.py`; `analysis_new` learns both.
- Help (ADR 0083): a guide each, theory notes (the coupled Newton solve; ports and
  S-parameters), the generated reference, a verification page per adapter.
- CI: `solvers.yml` jobs `moose` and `palace`, failing when the solver is missing.
- The Advisor (ADR 0040): `NEEDS` for the new physics; a coupled model's Run step
  recommends MOOSE.

### 6. The GUI

Names, never keys; one form per thing made (CLAUDE.md's conventions).

- **Couplings**: Model → Physics and loads → Couplings… and a Couplings folder under the
  component: one form listing the couplings its physics allow, tick boxes with each
  one's values. In the schematic a coupling is a wire between two physics of a
  component, drawn and removed through `schematic/links.py`.
- **A study's solver**: `menus._solver_fits` offers MOOSE for a coupled model and
  Palace for waves; where neither image is present the item says what to do.
- **Ports and boundaries**: added through `load_form.add_load` as other loads; symbols
  in the view (`post/symbols.py`): an arrow across a lumped port, a wave mark on a wave
  port.
- **RF results**: Window → RF results, a docked panel with three tabs: Modes
  (frequency, Q, a click shows that mode's field), S-parameters (magnitude in dB and
  phase against frequency, ports chosen by name, Export Touchstone…), Matrices
  (capacitance or inductance by terminal name). The results bar lists the new fields.
- **New analysis**: "Thermal and structural, solved together" and "Electromagnetic
  waves" among the first analyses (`puzzle.new_analysis`).
- **Settings > Solvers**: a row each (container, WSL machine, own build, missing), with
  Build or Pull where that applies.
- **Solution panel**: the coupled residuals per variable; the sweep's progress.

### 7. Order of work, and what is claimed when

0. **Measure first**, as ADR 0085 did, and write the figures into this record: one
   elastic bar through MOOSE's image and one rectangular cavity through a Palace image
   built here, written from scratch, from Puzzle's side. Settle the mesh format, the
   result reader, node-id mapping, licences and image sizes. If either chain fails, this
   ADR is amended before anything else is built.
1. Images, runtimes, Settings rows, CI jobs.
2. MOOSE single physics against the existing closed forms (cantilever, modal,
   conduction, the transient series solution, NAFEMS LE1) and the same-mesh agreement
   with CalculiX.
3. Palace `Eigenmode` (a rectangular cavity's frequencies, closed form; a lossy wall's
   Q) and the electrostatic and magnetostatic benchmarks Elmer and FEniCSx already pass
   (capacitor, wire in air), with the Modes and Matrices tabs.
4. MOOSE coupled: thermal bending against `test_transfers.py`'s one-way answer, a
   Joule-heated bar (closed form), then contact (Hertz, the Lamé press fit) and gap
   conductance; the Couplings form and wires.
5. Palace `Driven` and `Transient` (a coaxial line's impedance and S-parameters, a
   matched and a shorted end), the S-parameters tab, Touchstone.
6. Hyperelasticity, large deflection and plasticity on MOOSE; skills, guides and
   verification pages completed with each step, not after.

### 8. Not in this ADR

MOOSE's other modules (Navier–Stokes, phase field, porous flow, level set,
fluid–structure interaction, XFEM), MultiApps, custom MOOSE applications (compiled
C++), its MFEM backend and GPUs; Palace on GPUs, `BoundaryMode`, superconductors'
London depth; native packages of either in the installers; MFEM or deal.II driven
directly. Each is a later decision.

## Consequences

- Coupled problems become one study and one run; transfers stay for one-way chains and
  for coupling across solvers.
- Puzzle gains a physics no other adapter covers, so wave results have no shoot-out
  partner: their trust rests on closed forms alone until a second wave solver exists.
- Ten adapters to keep benchmarked. Both programs move fast (MOOSE's builds are dated,
  Palace is below 1.0): each is pinned, and a newer one is a pin change with the
  benchmarks run again.
- Both need a container engine or WSL on Windows and on a Mac. A user with neither
  gets a clear refusal, not a broken run.
- Images are large (MOOSE about 1.8 GB); Palace's is ours to build and, if published,
  to maintain.
- Coupled Newton solves fail in new ways; progress and diagnosis must say which
  variable stopped converging.
- The Couplings form makes visible a part of the model that only CalculiX read; its
  existing couplings must keep meaning what they mean there.

## Alternatives considered

- **MFEM directly (PyMFEM)**: a library, so every physics would be ours; it repeats
  FEniCSx's role and has the same Windows gap.
- **deal.II**: C++ only, hexahedra first, no current packages; every analysis a
  compiled program of ours.
- **Two-way coupling of the present solvers through preCICE**: keeps the solvers users
  know, but needs an adapter per solver pair, partitioned iterations to tune, and
  contact-driven coupling is where it is weakest. Still open for fluid–structure work.
- **Coupling inside CalculiX, Code_Aster or Elmer**: each couples some physics; none
  covers heat, electric conduction, contact and large strain together, and three
  partial answers are three things to explain.
- **Waves on Elmer (its vector Helmholtz solver) or written for FEniCSx**: no new
  program, but ports, wave ports and S-parameter extraction would be ours to write and
  verify. Worth revisiting as Palace's shoot-out partner.
- **GetDP, openEMS**: GetDP needs its own problem definitions per analysis; openEMS is
  finite-difference time domain on a structured grid, outside Puzzle's meshes.
- **Hyperelasticity only**: CalculiX and Code_Aster already have the models; that is
  adapter work on ADR 0072's list and no reason for a new solver by itself.

## Amended (2026-12-03, maintainer): accepted, with three answers

The maintainer accepted the record as written and answered its three open points:

1. **Palace's image**: built now (`containers/palace/`, by `solvers.yml` and locally),
   published to a registry later, on the maintainer's word. Palace's licence is
   confirmed Apache-2.0; the pinned release is v0.20.0 (2026-11-23).
2. **MOOSE natively**: asked for an explanation of the two ways (the container with a
   user's own install found by `PUZZLE_MOOSE_PATH`, against a pixi environment from
   INL's channel in `pixi.lock` and the installers), then chose the container
   (2026-12-03): decision 2 stands, the container first, a user's own install by path,
   nothing in the installers.
3. **Scope**: what section 8 left out is wanted too, hyperelasticity most of all:
   - **hyperelasticity on CalculiX and Code_Aster**, built first (2026-12-03), ahead of
     MOOSE: CalculiX `*HYPERELASTIC` (NEO HOOKE, MOONEY-RIVLIN) and Code_Aster
     `ELAS_HYPER` (C10, C01, K = 2/D1) with Green-Lagrange strains in `STAT_NON_LINE`,
     both solving their static and transient steps with large deflection always; a
     hyperelastic material needs no Young's modulus or Poisson's ratio
     (`registry.missing`); refused: D1 = 0 (neither writes a hybrid or mixed element
     for it yet), modal and buckling steps, plasticity or material axes on the same
     material, and on Code_Aster thermal expansion and Rayleigh damping.
     **Measured**: a 10 x 10 x 100 mm bar (tet10, 5 mm) stretched to λ = 1.5 and pressed
     to 0.7, Neo-Hookean (C10 0.4 MPa) and Mooney-Rivlin (C01 0.1 MPa), bulk modulus
     1000 times the shear modulus, against the incompressible closed form
     P = 2 (C10 + C01/λ)(λ − λ⁻²): −0.057 %, −0.051 %, −0.027 %, −0.032 %, CalculiX and
     Code_Aster equal to six digits (`tests/integration/test_hyperelasticity.py`,
     tolerance 0.1 %). Next on it: fully incompressible materials through mixed u–p
     (Code_Aster's 3D_INCO_UPG, ADR 0082; it can't, so FEniCSx solves them: "Fully
     incompressible rubber, on FEniCSx" below), more forms (Yeoh, Ogden, Arruda–Boyce where
     the solvers have them: "More strain energies" below), fitting constants to test data
     in the material builder ("Constants fitted to test data" below),
     and hyperelasticity on MOOSE as its shoot-out partner (Neo-Hookean only: "Other
     rubbers on MOOSE, not written" below);
   - **MOOSE's other modules** join this record's plan after its step 4, each claimed
     on its benchmark: Navier–Stokes (a third CFD solver beside OpenFOAM and
     Code_Saturne, laminar first, on the channel benchmarks: built, "Navier–Stokes on
     MOOSE" below), fluid–structure
     interaction, phase field and porous flow (new physics, each its own catalog entry
     and features), level set and XFEM later; MultiApps where one input can't hold
     the coupling.

## Step 0, measured (2026-12-03)

Both chains work from Puzzle's side, written from scratch, run with Docker on Windows:

- **MOOSE**: the official image `idaholab/moose` (digest `sha256:47fc6c5b…`, built
  2026-08-15, application snapshot-20-10-27-55473-g167ee97da2) is 8.0 GB, not the
  1.8 GB first found: Rocky Linux 8 with code-server, libtorch, NEML2, MFEM, VTK and
  PETSc beside MOOSE. Its entrypoint is `bash -l -c` taking one string, which Puzzle's
  runtimes (argv lists; warm containers exec'ing behind the image's entrypoint) don't
  give, so decision 2 is amended: Puzzle builds a thin image over it,
  `containers/moose` (`ghcr.io/acmeanvil/puzzle-moose:2026.08.15`), whose entrypoint
  passes the command through a login shell (what puts `/opt/moose/bin`, MPI and PETSc
  on the path); it is built here, not pulled, until published with Palace's. Gmsh meshes
  in MSH 2.2 and 4.1 both read, physical names becoming block and side-set names; its
  Exodus output is netCDF-3 (64-bit offsets), read by SciPy as Puzzle's own Exodus
  writer writes it; nodes are matched by position, stresses projected to the nodes by
  MOOSE itself (`material_output_family = LAGRANGE`; per element since 2026-12-07, see
  "Step 2 completed"). A steel bar pulled 0.1 mm on
  100 mm: 200 MPa at every node and the sides drawn in 3.000 µm, both exact, in 2 s
  with the container's start.
- **Palace**: v0.20.0 (2026-11-23), Apache-2.0 confirmed, built from source with its
  own superbuild (`containers/palace`, Debian trixie, OpenBLAS, OpenMPI, SuperLU_DIST,
  MUMPS, SLEPc; MAGMA off): 1.09 GB. A 100 × 50 × 80 mm air cavity with conducting
  walls (Gmsh MSH 2.2, tet4, order 2, four MPI processes): its first eight modes in
  4.9 s with the container's start, against f = c/2 √((m/a)² + (n/b)² + (p/d)²):
  2.399568 GHz (2.399510, +0.002 %), 3.352232 (3.351779, +0.014 %), 3.535626 and
  3.535899 (3.535301, +0.009 % and +0.017 %), 3.840295 and 3.840494 (3.839950,
  +0.009 % and +0.014 %). Output: `eig.csv` (frequency, Q, errors), `domain-E.csv`,
  `error-indicators.csv`, `palace.json`, fields under `paraview/`.

**Step 2 begun (2026-12-03)**: the `moose` adapter (`src/puzzle/adapters/moose/`:
`inputfile.py`, `output.py`), static structural and steady and transient heat, in
`tests/integration/test_moose.py`: the cantilever +2.21e-7 from CalculiX on the same
mesh (as Code_Aster and FEniCSx), the pressed bar −0.16 % from F L / E A, uniaxial
stress and reaction exact, transient conduction against the series 0.3457 K backward
Euler (the other four's 0.3457), 0.0058 K BDF2, 0.337 K Crank–Nicolson (a stepped
start). A linear solve takes two Newton iterations there (the first leaves the residual
at 84 %): `nl_rel_tol` 1e-8 stops at round-off. (That was the stress projection solved
with the displacements; with stresses per element since 2026-12-07, one.)

**Step 3 begun (2026-12-04)**: the `palace` adapter (`src/puzzle/adapters/palace/`:
`config.py`, `output.py`) and the physics `electromagnetic_waves` in the catalog:
`perfect_conductor`, `surface_impedance` (sigma, thickness), `absorbing_boundary`; the
material property `loss_tangent`. A `modal` step is Palace's `Eigenmode`, sought above
the step's `lowest_frequency` or, without one, c / (2 D sqrt(eps_r mu_r)) with D the
model's diagonal (no required setting: the ADR's "required" lowest frequency is
amended to a default). Step 0's open question is answered: Palace's ParaView output is
second-order Lagrange cells (VTK 71), each with its own copy of its points, so the
reader matches output points to Puzzle's nodes by position and averages the copies;
points between nodes are dropped. A mode's E is turned by the phase that makes it most
nearly real, B shown a quarter period later. `tests/integration/test_palace.py`: a
100 x 50 x 80 mm air cavity (12 mm tet10, order 2) gives its six modes +0.0023 % to
+0.0134 % from the closed form and TE101's E_y within 5.5e-3 of its sine shape; copper
walls as a surface impedance give TE101's Q 17208.3 against Pozar's Eq. 6.46 17205.3
(+0.017 %); 32 s for both. Skill `rf-electromagnetics`, the analyses guide, the
electromagnetics verification page, a `palace` job in `solvers.yml`. Next in step 3:
the electrostatic and magnetostatic matrices (capacitor, wire in air) and the Modes
tab.

**Step 3 continued (2026-12-04)**: electrostatics on Palace. Each `electric_potential`
face is a terminal, `ground` faces Ground; Palace solves each terminal alone at its own
unit voltage (`terminal-V.csv`, 19.41 V on the capacitor: its scaling, the fields and
CSVs being SI) and writes the Maxwell capacitance matrix (`terminal-C.csv`); the reader
sums the solutions scaled by V_k / V_unit,k, the energy from ½ Vᵀ C V, and stores the
matrix as the global field `capacitance` (components `<row>-<column>`). No surface
charge (refused). The capacitor benchmark (`test_electrostatics.py`): C 5.603091e-12 F,
+6.8e-10 from the series formula, the potential within 2.3e-6 V of 100 V. Magnetostatics
is not mapped: Palace's sources are surface currents, Puzzle's coils are bodies with
terminals; the wire-in-air benchmark stays on Elmer and FEniCSx until a mapping is
decided. The Modes and matrices panel (`gui/modes_panel.py`, Window → Modes and
matrices, Results → Result tools; F1 to the analyses guide) and MCP `em_results`
(`post/em_results.py`) list each mode's frequency and Q (any modal run) and the
capacitance matrix, exported to CSV.

**Step 3 continued (2026-12-05, the maintainer's choice of the two ways offered)**:
magnetostatics on Palace as its own sources, a sheet of current, not Puzzle's coils. A
`surface_current` feature (magnetic fields; `I` in A and the direction it flows across
the face, `x`/`y`/`z`, global or a Cartesian system) is taken by Palace alone and
refused elsewhere; `magnetic_insulation` faces are Palace's perfect conductors, faces
left alone magnetic symmetry. Palace solves each source at its own unit current
(`terminal-I.csv`) and writes the inductance matrix (`terminal-M.csv`); the reader sums
B scaled by I_k / I_unit,k, the energy from ½ Iᵀ M I, and stores the matrix as the
global field `inductance`. The linear solve is AMS + CG at 1e-8 (1e-12 diverged), and a
log saying "did not converge" is refused (`solver_failed`). Palace's radial "+R"
direction on a coax's end diverged at both tolerances (a uniform |K| on an annulus isn't
divergence-free), so it isn't written; coils as bodies stay on Elmer and FEniCSx.
Benchmark `tests/integration/test_palace_inductance.py`: two shorted parallel-plate
lines in one run, L = μ0 h l / w on the diagonal to −1.3e-10, the mutual 0, energy and
B_y to seven digits. The Modes and matrices panel and `em_results` list the inductance
matrix too.

**Step 4 begun (2026-12-04)**: heat and structure in one MOOSE solve through the
`thermal_expansion` coupling (`Capabilities.couplings`): the input is built as one
`Input` whose top-level blocks both physics add to (HIT refuses a block given twice),
the temperature a variable beside the displacements, `ComputeThermalExpansionEigenstrain`
per material with Puzzle's secant alpha and the structural physics' reference
temperature as the stress-free one. `test_moose.py`
`test_heat_and_structure_solved_together_bend_the_bar`: test_transfers.py's thermal
bending in one run, tip lift 2.453153e-3 m and stretch 1.235386e-4 m (+0.87 % and +1.6 %
from the closed form, which ignores the clamp), CalculiX's one-way chain on the same
mesh within 3.3e-6 and 2.0e-4. Next: Joule heating (the `electric_currents` physics
needs its features first), then contact and gap conductance, the Couplings form.

**Step 4 continued (2026-12-04)**: Joule heating. The physics `electric_currents` gets
its first features (`electric_potential`, `ground`; faces left alone are insulated),
solved on MOOSE as `ADMatDiffusion` of the potential with the conductivity, heating the
temperature through `ADJouleHeatingSource` when the component has `joule_heating`;
physics solved together each need their coupling to heat (`inputfile.PAIRS`). The
copper bar with 10 mV across it, ends at 20 °C: the parabola's peak 1.854220 K exact,
no node off it by more than 5.1e-13 K, the potential linear to 8.7e-18 V. Skill
`coupled-multiphysics`.

**Current density (2026-12-04, the maintainer's choice of the three ways offered)**:
Puzzle works it out from the nodal potential rather than asking each solver for it
(MOOSE's gradients live in elements, and an auxiliary variable would be MOOSE's alone):
`post/currents.py` gives `current_density`, J = −σ∇V at each element's nodes (tet4 and
tet10, `estimates.shape`), averaged by volume, and `terminal_current`, each potential
and ground face's current as Σ(KV)ᵢ over its nodes, the conservative value as a
reaction is. It runs after every solve of `electric_currents` (`solve.run_study`), on
any solver giving a nodal potential, and keeps a solver's own J where it gives one
(Elmer). The bar: J within 9.8e-14 of σV/L, 290.000000 A at both ends.

**Joule heating on Elmer and FEniCSx (2026-12-05, the maintainer: parity with MOOSE)**:
both listed `electric_currents` as planned only; both now solve it, and both claim
`joule_heating`. Elmer runs StatCurrentSolve then HeatSolve in one `.sif`, HeatSolve's
source the current solver's `Joule Heating` field over ρ (Elmer's source is per mass,
so density is needed; Elmer 26.2's HeatSolve has no Joule switch of its own). FEniCSx
(`study.solve_currents`) solves the potential, then hands σ|∇V|² to `solve_heat` as
each body's heat generation, so temperature tables and their Picard iteration come
along. Both are one-way, as MOOSE's is with a constant σ. `test_joule_heating.py` runs
the bar on all three: MOOSE and FEniCSx exact (290.000000 A; the parabola within 5e-13
and 2e-11 K), Elmer 290.000092 A and 5.0e-6 K, its ASCII output's rounding. The MOOSE
Joule test moved there from `test_moose.py`.

**Frictionless contact on MOOSE (2026-12-05, the maintainer: contact and gap
conductance next)**: a frictionless contact is MOOSE's Contact action, `formulation =
mortar`, `c_normal` = E over the source's element size, the target primary and the
source secondary, Newton with no line search; the QuasiStatic action is limited to the
material blocks, since mortar adds lower-dimensional subdomains with no material. Dual
multipliers (`use_dual`) on first-order meshes, standard ones on second-order meshes:
the dual basis never converged on tet10 (50 iterations), standard multipliers in 5. The
normal multiplier is the contact
pressure (`output._contacts`, on the source's nodes; status closed where it presses);
the gap and the slip are Puzzle's own (`post.contact._geometric`: along the deformed
target's outward normal, a node within 1e-3 of the median element size closed), for any
solver giving a pressure without a gap. Touching bodies keep their own nodes at one
place, which position alone can't part: `nodes.npz` keeps each node's body, the reader
each Exodus node's from its element block, and `common.match_points(labels=)` parts
twins by it. Benchmarks: the press fit (first order; 0.25 mm on the contact faces, since
a chord on R 10 mm sags h²/8R, 12.5 µm at 1 mm against 20 µm of interference) mean
pressure −0.16 % of Lamé's, all of the face in contact, the bore's hoop stress −2.1 %;
Hertz's line contact half-width within 1.5 elements, the binned pressure within 3 % of
Hertz's across the zone, the highest node +7.1 % (dual multipliers scatter ±8 % node to
node on tetrahedra's faces; tolerance 8 % there, 5 % on CalculiX). Frictional contact
is written (`model = coulomb`) but not claimed until benchmarked (claimed 2026-12-06,
below).

**Second-order meshes and hexahedra (2026-12-05, the maintainer: try hex20 and hex27,
and the multiplier basis along the way)**: the press fit on MOOSE, mean pressure against
Lamé's and the bore's hoop stress: tet10 −0.12 % and −2.4 %, hex20 −0.005 % and −2.5 %,
hex27 −0.020 % and −2.3 % (dual and standard multipliers alike on bricks; standard
scatter more, 0.991..1.010 of Lamé's against 0.998..1.001); CalculiX on hex20 −0.55 %
and −2.8 %. The frictionless stack (`test_contact_results.py`, cubes meshed apart at 2.5
and 1.7 mm) carries p A to −0.006 % on tet4, tet10, hex8, hex20 and hex27, nodes within
0.7 %. So the first-order-only refusal went. Hertz's line contact still chattered on
tet10 (on 8 processes, 19 Newton iterations, the residual between 1e12 and 7e12): a
contact zone growing along a line converges on first-order meshes only, so a curved face
on a face of another shape (`contact_check.nonconforming`, as for Code_Aster) is refused
on second-order meshes and the checks warn for MOOSE then. Three faults found on the way,
none MOOSE's: the offset that sets an interference projected the source's nodes onto the
target's corner triangles for eight- and nine-node quadrilaterals (12.5 µm of sag at
1 mm on R 10 mm: CalculiX +1587 %, MOOSE −5 %), now onto the faces themselves
(`contact_check._on_quads`, as six-node triangles were); a hexahedral recipe swept one
body and left a touching block-like one transfinite, and Gmsh gave the swept body's
extrusion to the block's coincident face ("Could not find extruded node"), so once any
body is swept the block-like prisms are swept too (`generate._block_revolutions`' second
pass); and swept bodies were always serendipity, so 27-node bricks now come from sweeps
that leave no prisms.

**Gap conductance, constant (2026-12-05, the maintainer: gap conductance next)**: a
contact's `conductance` (W/(m²·K)) passes heat across the interface at q = h ΔT. In a
heat study a bond conducts perfectly and a contact that can open passes no heat without
one, which is what both CalculiX and MOOSE already did with a frictionless pair in a heat
step (measured: each half held at its own end's temperature). A bonded contact with a
conductance is meshed apart (`Contact.effective_meshing`), a glued joint with a
resistance. MOOSE writes `ModularGapConductanceConstraint` (mortar, a flux multiplier on
the source's face, lower-dimensional blocks made from the face sets) with
`GapFluxModelSimple`, whose flux is k ΔT / max(gap, min_gap), k a gas's conductivity: so
`min_gap` is 1 m, past any gap between touching faces, and k = h × 1 m (the first try,
k = h at the default 1 µm, gave h × 10⁶). CalculiX writes `*GAP CONDUCTANCE` (h at zero
pressure) on the pair; in a study of heat alone the pair's penalty is nominal (CalculiX
wants a surface behaviour, and heat materials may lack E) and a bond with a conductance is
a pair, since a `*TIE` joins the temperatures. Benchmark `test_gap_conductance.py`: the
split bar 100 → 20 °C, h = 600 W/(m²·K), the jump q/h = 24.614320 K: MOOSE 24.614320 K,
the profile within 5.7e-8 K; CalculiX 24.614 K and 5.9e-4 K (its .frd's digits), for a
frictionless and a bonded contact. `Capabilities.contact_conductance`; Code_Aster refuses
(`ECHANGE_PAROI` needs the two faces meshed alike), Elmer and FEniCSx refuse contacts
meshed apart. Conductance beside the structure (a coupled study) is refused on both until
benchmarked; next: pressure-dependent conductance in a coupled solve.

**Gap conductance following the contact pressure (2026-12-05, the maintainer: go ahead)**:
`Contact.conductance_per_pressure` a (W/(m²·K·Pa)) makes h = h0 + a p, p the contact
pressure where the faces press, in a study solving heat and structure together (the
thermal_expansion coupling); a study of heat alone refuses it, having no pressure.
`Capabilities.contact_conductance` became a set, "constant" and "pressure". MOOSE's
`GapFluxModelPressureDependentConduction` is s k_h p / H_h ΔT (harmonic means of the two
sides' conductivities and hardnesses; zero where p ≤ 0; read from its source), so it is
written with k = H = 1 and s = a, fed the mechanical contact's normal multiplier, summed
with the constant model by the constraint. CalculiX's `*GAP CONDUCTANCE` is a table
against pressure: h0 at 0 and h0 + a E at the softer E, which no contact pressure nears,
so its linear interpolation is the line; its coupled step now asks for the contact output
too. Benchmark: test_contact.py's stack (aluminium on steel, meshed apart) pressed at
20 MPa, 100 → 20 °C through it, both materials given no expansion so the pressure stays p
over the face (a gradient would bend each block against the base's hold); the jump of
the faces' mean temperatures against q/h: h0 + a p MOOSE +1.4e-5 (its multiplier scatters
0.998..1.005 of p node to node), CalculiX +5.1e-6; a p alone +1.9e-5 and +9.0e-6; h0
alone in the coupled run MOOSE 3.5e-9. Two things found: MOOSE's `HeatConduction` works
on the deformed mesh when there are displacements, which put the coupled answers 1e-4
off (the faces' Poisson growth and the blocks' shortening), so conduction and the gap
constraint are now on the undeformed mesh under small strain and on the deformed one
under large deflection; the thermal bending bar moved from 3.3e-6 and 2.0e-4 of
CalculiX's chain to 9.5e-7 and 7.6e-8. And the solvers differed across an open gap: held
10 µm apart, MOOSE's `GapFluxModelSimple` passed h0 (its flux does not ask whether the
faces touch), CalculiX's gap conductance acts on closed contact only. The maintainer
chose CalculiX's (2026-12-05): with the structure solved, heat crosses only where the
faces touch. MOOSE's h0 is now the pressure model fed a flag, a `ParsedAux` set to 1
where the contact multiplier passes 1e-9 × the stiffest E (200 Pa on steel; an open
gap's multiplier scatters below 1 Pa), scaled by h0; `test_an_open_interface` holds both
at the whole 80 K drop, and the pressed answers are unchanged (h0 alone 3.5e-9, h0 + a p
1.4e-5). In a study of heat alone the faces don't move and h0 acts over the whole
contact on both (held 10 µm apart: CalculiX +7.5e-5, MOOSE +8.0e-5 of q/h0).

**Step 4, the Couplings form and wires (2026-12-05)**: `puzzle/couplings.py` says each
coupling in the user's words (what it does, the two physics it joins, the solvers whose
capability matrix claims it) and turns a choice into one Edit, the physics a new
coupling needs appended in the same batch. Model → Physics and loads → Couplings… is
one form of tick boxes (`gui/couplings.py`; `QuickForm` gained a `tick` field and
`ask_form` a `help_key`), offering only couplings some solver solves together
(the form's intro names electromagnetic force and non-isothermal flow as a transfer's
work for now). The
tree shows a Couplings folder under a component with two physics or more, an item per
coupling (Properties in words, Remove, deleted with the rest). In the schematic a
component with two physics or more shows each as a node of kind `physics`, wired into
the component, with a socket for every coupling they allow (out on the driving physics,
in on the driven); a coupling is a data wire between them coloured by what passes
(temperature for thermal expansion). Drawing from one socket to the other adds it
(`links.coupling_wire`), removing the wire takes it away (`links.data_wire_removal`),
and a wire between components or to a physics no coupling joins says why. The
cantilever's schematic has two more nodes (the review's 55-node project is now 57).
`tests/test_couplings.py`.

**Frictional contact on MOOSE (2026-12-06, the maintainer: frictional contact next)**:
claimed. MOOSE's mortar friction reads the slip velocity, which a Steady executioner
refuses, so a static step with a frictional contact is one implicit-Euler step of 1 s
(the velocity is the slip; no cut-backs, since the loads are the same at any time). In
Pa and m it diverged at Newton's second iteration whatever c_normal and c_tangential
were (1 to 1.5e14), on tet4, tet10 and hex8, with MUMPS or SuperLU, NEWTON or PJFNK,
automatic scaling or not, ramped or not; MOOSE's own 3D frictional test
(`frictional-mortar-3d-action.i`) diverged the same way once its moduli were scaled to
steel's, so its friction law holds constants sized for engineering units. Written in mm,
MPa and N (the mesh scaled by a `TransformGenerator`, moduli, tractions and pressures in
MPa, prescribed displacements in mm, c in MPa/mm; forces stay in N), the same stack
converged in seven iterations; `moose.json` records the scale and the reader takes it
back off (coordinates, displacements, stresses, multipliers). Penalty friction
(`mortar_penalty`) chattered instead and is not used. Beside heat (the same day, the
maintainer: scale the heat too), the heat is written in the same system
(`inputfile.Units`: force × length is mJ, so conductivity × s l², flux and film and
contact conductances × s l, density × s/l², specific heat × l², electrical conductivity ×
s l²; temperatures and volts kept), the closed flag's threshold in MPa, and MOOSE's
automatic scaling on (the temperature's equations in mW beside the structure's in N:
the stack expanding against friction chattered 50 iterations without it, 17 with it).
A frictional source face holding a support is refused (`_check_held_sources`, as
Code_Aster's): the stack's cap on its symmetry planes went singular at Newton's third
iteration whatever c_tangential or line search, and converged in 10 without them;
frictionless contacts take it. Benchmarks in `test_gap_conductance.py`:
`test_heat_crosses_a_frictional_contact` (the pressure conductance, the metals' ν/E
alike so nothing slides: the jump +1.9e-5 of q/h) and
`test_friction_holds_against_thermal_expansion` (α on, against CalculiX on the same mesh:
the cap's spread −0.73 %, the force friction carries −0.08 %, the jump −1.6e-4);
`test_contact_results.py` `test_moose_refuses_a_held_frictional_source`. The
reader gives `contact_shear` from the two tangential multipliers and sticking where it
is below 99 % of μ p. Benchmarks: the sliding cap (`test_contact.py`
`test_sliding_friction_obeys_coulomb`) 0.2999 on tet4 (12 s; 0.3003 on tet10 in 6 min;
CalculiX 0.3000), `test_contact_results.py` `test_a_sliding_block_slides_everywhere`
(none sticking, slip 8.3 µm of the 10 µm drag) and `test_a_pressed_block_sticks` (μ 2,
dragged 0.3 µm: 28.41 N along and −556.0 N normal against CalculiX's tie on the same mesh,
28.39 and −555.2, all of it sticking).

## Step 5, Palace's ports (2026-12-06)

Built: the feature `lumped_port` (`R` in Ω, `excited` 1 or 0, the direction across the
face `x`, `y`, `z`, global or a Cartesian system's) written as Palace's `LumpedPort`,
each excited port with its own excitation index so Palace solves each in turn and the
S-matrix comes back by columns; `frequency_domain` → `Driven` at the step's frequencies
(`common.frequency_list`, written as `Point` samples in GHz) and `transient` →
`Transient` (generalized-α; `time_scheme` refused). Two changes from section 4, both
measured against what Palace offers:

- The transient's pulse is the step's (`excitation`: modulated Gaussian, Gaussian,
  differentiated Gaussian, sinusoidal, ramp, smooth step, with `excitation_frequency`
  and `excitation_width`), not an `Amplitude` on the port: Palace takes its built-in
  shapes only. One excited port per transient.
- The benchmark is a parallel-plate line, not a coax: the coax's port needs Palace's
  radial direction, which diverged in magnetostatics (step 3), and the parallel-plate
  line with its open sides left to Palace's natural boundary (a perfect magnetic wall)
  carries an exact TEM wave, Z0 = η h / w.

Results per frequency: `s_parameters` (|S|) and `s_phase` (degrees), components "i-j"
(port i answering, port j excited); `input_resistance`/`input_reactance` from S_jj and
the port's R (Palace's port current is the current in its resistor, V/R, so V/I gives R,
never the input impedance); `port_resistance`; `port_voltage`/`port_current` (peak);
energies; E and B (real parts) at about `frames` frequencies. Per time step (a step per
row of Palace's tables, so a port's whole history is stored): `port_voltage`,
`port_current`, `incident_voltage`, energies, E and B at about `frames` of them. Palace's
own tables stay in the run folder. `post/em_results.s_parameters` and `touchstone`
(version 1, or 2.0 with `[Reference]` when the ports' resistances differ; every port
excited), the export `touchstone`, MCP `em_results`' `s_parameters`, and an S-parameters
table with Export Touchstone… on the existing Modes and matrices panel (section 6's RF
results panel, its Modes and Matrices tabs being that panel already).

Measured (`tests/integration/test_palace_ports.py`; 30 × 5 × 1 mm of air, 1 mm tets,
order 2, about 2 s a solve): matched at 2, 5 and 8 GHz, |S11| −129 to −164 dB, |S21|
0 dB within 7e-8 dB, its phase within 1.3e-6° of −βl, the input impedance within 7e-7 of
Z0; shorted, |S11| 0 dB within 4e-8 dB and its phase within 8.5e-6° of 180° − 2βl; both
ports excited, reciprocal to 1e-5 and written as a Touchstone file; a modulated Gaussian
pulse (5 GHz, 0.1 ns, 2 ps steps) arrives at the far port l√εr/c later within 1.5e-3 of
its peak.

Wave ports (2026-12-06): the feature `wave_port` (`excited`, `mode`, `offset` in m, an
optional direction `x`, `y`, `z`) written as Palace's `WavePort` (frequency domain only:
Palace refuses them in `Transient`; Puzzle refuses first). Palace solves the face's 2D
mode problem; its polarity is its own unless a `VoltagePath` pins it, and without one
its schema warns that S between a lumped and a wave port may come out 180° off. So a
direction given becomes a voltage path (`config.voltage_path`): the line through the
face's centroid along it, turned into the face's plane, kept to the stretch on the face
around the centroid, or, where the centroid is in a hole (a coax), the first stretch
beyond it; the face must be flat and the direction not along its normal. The path also
gives Palace's Z_PV (`port-Z.csv`), stored per frequency as `port_impedance` and used
as the wave port's reference for its input impedance; with no direction only S comes
back. Lumped and wave ports share one numbering. A wave port's S is normalised to its
own mode, whose impedance changes with frequency, which Touchstone's one reference per
port can't say: such a port is written at a nominal 50 Ω with a comment saying so, and
each frequency's port impedances follow its data as comment lines (as commercial
solvers write them). Measured (`tests/integration/test_palace_wave_ports.py`; WR-90,
40 mm, 2.5 mm tets, order 2, 8-12 GHz): the empty guide's S21 within 2.5e-4 of
exp(−jβL), |S11| at most 2.7e-5, Z_PV = 2 b Z_TE / a within 6.4e-7; 5 mm offsets at
both ends move S21's phase by 2βo within 2.5e-4; a dielectric slab (εr 2.2, 10 mm)
against the three-section line's ABCD solution, S11 within 2.3e-4 and S21 within 5.0e-4.
The hand run without voltage paths gave the same S on this symmetric guide.

The elements-per-wavelength check (section 4's mesh check, 2026-12-06): `puzzle/waves.py`
beside `magnetics.py`. Elements needed per wavelength by Palace's order were measured, not
taken from rules of thumb: the empty WR-90 guide at 10 GHz (1.3 wavelengths long) at 2
to 10 elements per wavelength and orders 1 to 3, S21 against exp(−jβL) (order 1: 0.98,
0.71, 0.58, 0.11, 4.7e-2 at 2, 3, 4, 6, 10 per λ; order 2: 2.3e-2, 4.8e-3, 2.0e-3,
1.8e-3, 2.1e-4; order 3: 1.7e-3, 3.2e-4, 2.8e-5, 3.5e-5, 1.3e-6). The thresholds are
where the error comes to about 2e-3 (0.1°): 4 at order 2, 2 at order 3 and up, 40 at
order 1 (extrapolated as h²). The top frequency is a sweep's last, or a pulse's carrier
plus 3/(2πτ) (its Gaussian down to about 1 %); an eigenmode study's is known only once
solved, so it is checked after, against its highest mode. Three uses as the skin
depth's: the Advisor's Wavelength step from the recipe's size per body (action Size the
mesh for the wavelength, also under Results → Optimise and check the mesh: a size
control per body at λ / n, tightening one already there since two on one selection are
refused), a warning `wavelength` at a solve's start from the median edge meshed, and MCP
`wave_check`. Warnings, never refusals. `tests/test_waves.py`; the wave port benchmark
logs none at 10 per wavelength, and an order-1 run at 4.9 per wavelength is warned, its
S21 0.18 off.

Ports in an eigenmode study (2026-12-06): a lumped port in a `modal` step is a resistor
loading the modes, written without an `Excitation` (its `excited` flag let be); each
mode's Q then holds its loss, and Palace's `port-Q.csv` gives each port's external Q,
stored as the global field `port_quality_factor` (components the port numbers; the
Modes and matrices panel's Port k Q columns, `em_results`' `port_q`). Wave ports are
refused there: a port matched to its mode takes every wave, and nothing was benchmarked.
Benchmark (`tests/integration/test_palace_ports.py`): the parallel-plate line shorted at
x = l and closed by R at x = 0, whose round trip Γ(−1)e^(−2jkl) = 1 has exact roots,
quarter waves f_n = (2n−1)v/4l with Q = π(n−½)/ln(1/Γ) for R > Z0, half waves f_n = nv/2l
with Q = πn/ln(1/|Γ|) for R < Z0. Measured at R = 5000 and 1 Ω, three modes each (1 mm
tets, order 2): f within 2.3e-7, Q within 4.6e-5, Q_ext within 2.8e-6.

Port symbols in the view (2026-12-06, `post/symbols.py` beside ADR 0035's): a port's face
tinted purple and labelled "Port n · R Ω" or "Port n · mode m" (then " · excited" when it is), n the
numbering Palace's input and S take (`_port_numbers`: lumped and wave ports together,
in the order of the features); its direction (a lumped port's, a wave port's E where
given; a surface current's flow) an arrow across the face from its centre, turned into
the face's plane, as long as most of the face (`Glyphs.length`) and lifted just off the
tint, red when excited and a darker purple when not. Labels go through the view's
marks (`Viewport._symbol_marks`), so they follow the Supports and loads toggle and are
dropped with the scene. `tests/test_gui_symbols.py`.

S-parameters as curves (2026-12-06, ADR 0071's series): the operator `s_parameters`
(S-parameters, group Curves) takes a study's `result` and gives a series against
frequency, a curve per pair ("S21"), `show` |S| in dB (the default), as a ratio, the
phase in degrees, the VSWR at a port from its S_jj, or the input impedance (R and X
curves per excited port); `pairs` names them ("21, 11", "2-1", "S21"; ports for VSWR and
impedance), empty for all, and a pair the run lacks is refused naming those it has. Its
x is the steps (`along = "steps"`), so At step refuses it as for any history; Plot,
Limit line, Envelope, Annotate and the arithmetic take it as any curve.
`tests/test_series.py`.

A wave port's target (2026-12-06): Palace's `Target` is the effective index
n_eff = k_n/k0 its 2D mode solve ranks the modes by (Mode counting from the nearest);
without it the target is just above the port materials' bulk index, so Mode 1 is the
fastest. The `wave_port` value `target_index` writes it when above 0 (0 is Palace's
own; below 0 refused). Benchmark (`test_palace_wave_ports.py`): WR-90 at 15 and 16 GHz,
where TE10, TE20 and TE01 propagate; TE20 by Mode 2 or by a target of 0.5 gives the
same S (|S11| 2.6e-4, S21 within 1.8e-3 of exp(−jβ20 L)), TE01 by a target of 0.2 (its
voltage path across the long side) S21 within 7.9e-3 at 15 GHz, just above its 14.8 GHz
cut-off where the mesh's error in β is magnified by (k_c/β)², and 4.5e-3 at 16 GHz;
TE10's S21 would be 0.74 to 1.96 off. A voltage path through the middle crosses TE20's
null, so its ports take no direction.

The adaptive sweep (2026-12-06): Palace's own solver settings `adaptive_tolerance`
(`Solver.Driven.AdaptiveTol`; 0, the default, writes nothing and solves every
frequency) and `adaptive_samples` (`AdaptiveMaxSamples`, 20). Above 0 Palace samples
greedily, solving the full model where its reduced model's error estimate is largest,
until two samples in a row certify the tolerance, then evaluates the reduced model at
every frequency of the step. A setting rather than a step's, as it is Palace's alone
(ADR 0023); refused outside a frequency-domain step and with fewer than two
frequencies. The reader takes each excitation's sample count and whether it converged
from `solver.log` (global fields `adaptive_samples`, `adaptive_converged`), and a run
that met its cap first warns `adaptive_sweep` (`waves.sweep_warnings`). Measured
(`test_palace_wave_ports.py`): the slab at 41 frequencies, tolerance 1e-6, 13 and 6 full
solves for its two excitations (the second reuses the first's basis), every frequency as
close to the ABCD solution as the full sweep, the reduced model within 7.0e-9 of full
solves between its samples, 45 s against 143 s.

Step 5 is complete for what was planned; Floquet ports followed (below).

Circuit synthesis (2026-12-06, the maintainer: circuit synthesis next): the Palace
setting `circuit_synthesis` (`AdaptiveCircuitSynthesis`; needs the adaptive sweep, else
refused) has Palace print its reduced model as nodal matrices C, L⁻¹ and R⁻¹
(`rom-*-re.csv`), Y(ω) = jωC + L⁻¹/(jω) + R⁻¹, the ports' voltages the first
coordinates and the rest internal. Measured first: Palace's R⁻¹ holds each port's own
resistor (`rom-portload-<port>-Rinv-re.csv`, 1/Z0 at that port's diagonal exactly), so
the reader takes the loads out and keeps the structure alone, which is what a circuit
simulator closing the ports with its own terminations needs; with the loads left in
the shorted line's impedance came out 59 to 95 % off, without them within 3.9e-7.
Stored as global fields on the first step (`circuit_capacitance`,
`circuit_inverse_inductance`, `circuit_conductance`, components `<row>-<column>` by node
`p<k>`/`n<k>`; `circuit_growing` from Palace's count of roots with Im f < 0, warned as
`circuit_unstable`). `em_results.circuit`/`circuit_admittance` (the Schur complement onto
the ports), the export `spice` (a `.SUBCKT`, a nodal matrix's off-diagonal −M_ij as a
branch and its row sum to ground; values in full, since 12 digits put the reduced
admittance 7e-9 off), MCP `em_results`' `circuit`. Lumped ports only: with wave ports
Palace adds 108 states per port for their frequency dependence, and on the WR-90 guide
reported 9 of its 15 roots growing, so they are refused until a benchmark settles them.
Benchmark (`test_palace_ports.py`): the parallel-plate line shorted (j Z0 tan βl) and
open to two ports (its Y matrix), within 3.9e-7 and 3.7e-7 over 1 to 8 GHz away from
Y's and Z's zeros; the netlist read back within 1.5e-12; once in ngspice 41 (fetched
for the check, not a dependency), Z11 and Z21 within 6e-7 of the line's.

Floquet ports (2026-12-06, the maintainer: Floquet ports next): a periodic array (a
frequency-selective surface, a radome wall, a grating) as one unit cell with a plane
wave onto it. `Component.periodic` takes a list of pairs as well as one (`periodic_pairs`,
`repeats` flattened; old files unchanged), the GUI's Periodic symmetry… and MCP
`symmetry_repeat` a second direction; a slice of a solid or heat model still repeats along
one line (two pairs refused by `cyclic.check`: a corner node would follow twice), and in
electromagnetic waves only frequency-domain steps take a cell (`Capabilities.cyclic`
lists it for Palace alone). The feature `floquet_port` (`excited`, `polarization` 1-4 for
Palace's TE, TM, RHC, LHC, shown by name through `catalog.VALUE_CHOICES`, `theta` and
`phi` on the excited port, `max_order`) writes Palace's `FloquetPort`; the pairs its
`Periodic.BoundaryPairs` (source donor, target receiver), and the incidence its
`FloquetWaveVector` k sin θ (cos φ u + sin φ v), k in the medium the port faces, u the
first pair's direction in the face, v = n × u, at the step's first frequency as
`FloquetReferenceFrequency`, so the angle holds over the sweep. Found by experiment: MFEM
glues a mesh file's `$Periodic` section itself, after which Palace's own mapping fails
(Puzzle's `write_med` writes none); and at k_t = 0 Palace takes TE from the axis the
port's normal leans least toward, which round-off decided differently at the two ends
of one cell (TE 90° apart, all of S21 in the far port's TM), so normal incidence is
written 1e-7 rad off the normal, keeping Palace's oblique TE = k_t × n everywhere (a TE
wave straight through then reads S21 = −t, n being each port's own; TM +t). The reader
takes `port-floquet-S.csv` (`floquet_s_parameters`/`floquet_s_phase`, components
"i(m,n)POL-j", every order propagating somewhere in the sweep, 0 where it doesn't), the
specular order in the excited polarization also as the plain `s_parameters`. Benchmark
(`tests/integration/test_palace_floquet.py`): a 10 mm sheet of εr 4 across a 10 mm cell
against the closed-form plane-wave slab, normal (both ports) and 30° TE and TM: within
4e-5 at 5 GHz, 3e-4 at 8 GHz and 2e-3 at 12 GHz, the specular power 1 to five digits.

## Step 6, MOOSE's materials and large deflection (2026-12-06)

Load stepping: a static structural step on MOOSE goes in `increments` pseudo-time steps
(the shared setting, now in MOOSE's `shared_settings`; ten by default under large
deflection or with a plastic or hyperelastic material, one otherwise), Transient with
implicit Euler over t in (0, 1], dt = 1/n, cut in half on a failure; forces, prescribed
displacements and pressure grow as `ParsedFunction` v t (`inputfile._ramp`); the reader
labels each increment by t (`moose.json` "stepped"). Measured on the way:

- PETSc's backtracking line search cut each Newton step under large deflection to a
  sliver (the follower-loaded cantilever's residual fell 0.1 % an iteration for 50);
  without it, five iterations to 1e-9. Every nonlinear structural solve is written
  `line_search = none`, as contact already was.
- A prescribed displacement put in before the first iteration (MOOSE's `preset`)
  stretches only the elements at the moved face: the plastic bar's yielded at once and
  an elastic increment took 37 iterations, then cut back at yield; the rubber bar cut back
  to 4e-4 of its stretch. Plastic and hyperelastic models hold their supports through
  the residual instead (`preset = false`, `_held_by_residual`), so the first iteration
  is the whole model's predictor (two iterations an elastic increment).
- Held so, an increment's first residual is the supports' mismatch in metres, and under
  large deflection a small increment's is its share of the load (the elastica's first,
  1.6 N, stalled at 2.5e-8 of it against 1e-8): the relative test is out of reach. An
  absolute floor `NEWTON_FLOOR` 1e-14 × the stiffest modulus × the model's diagonal² is
  written there, as Code_Aster's RESI_GLOB_MAXI; a rubber's modulus is its bulk 2/D1
  (round-off follows it: the squashed bar stalled at 3e-10 N above a floor from 6 C10).
  A step-size test was tried and passed an increment with 6e3 N left: refused.

Large deflection keeps MOOSE's finite strain (`ComputeFiniteStrainElasticStress`):
with the line search off it converges as the Lagrangian system did on the same case.
Plasticity: `IsotropicPlasticityStressUpdate` in `ComputeMultipleInelasticStress`, the
hardening curve a `PiecewiseLinear` of plastic strain (one point perfectly plastic;
curves by temperature refused), small strain written incremental; `plastic_strain` from
the action, the accumulated `effective_plastic_strain` (CalculiX's PEEQ) projected to
the nodes through an element variable (`_accumulated`: a nodal aux kernel can't read a
property, and the action's output of that name declares it twice); elastic bodies beside
get a zero plastic strain. Hyperelasticity: Neo-Hookean only, on MOOSE's Lagrangian
system (`new_system`, `formulation = TOTAL`, its stress `cauchy_stress`, elastic bodies
beside it St Venant-Kirchhoff), `ComputeNeoHookeanStress` with μ = 2 C10 and
λ = 2/D1 − 2μ/3 (`inputfile.neo_hookean`): the same shear and bulk moduli, the
volumetric parts differing away from J = 1. Mooney-Rivlin and the other forms (no
material in MOOSE: "Other rubbers on MOOSE, not written" below), D1 = 0,
thermal expansion of a rubber and rubber beside plasticity are refused.

Benchmarks, against the closed forms and CalculiX as before:
`tests/integration/test_element_choice.py` follower pressure −27.2224 mm down (CalculiX
−27.2247), the elastica 0.3004 L and 0.0560 L (as CalculiX and Code_Aster);
`test_plasticity.py` the bar 1 % past yield 254.3641 MPa and εp 0.0087282 at every node
(held to 1e-6), drawn to 1.3: stress −3.5e-5, εp −8e-5, force −1.5e-5 (held to 1e-4,
2e-4, 1e-4); `test_hyperelasticity.py` Neo-Hookean stretched to 1.5 −0.014 %, squashed
to 0.7 −0.065 % (0.1 %). Unit checks in `tests/test_moose_materials.py`. Transient
structural steps on MOOSE stayed planned (done below, 2026-12-06/07).

## Step 2 completed: MOOSE's modes, dynamics and LE1 (2026-12-06)

The maintainer's choices (2026-12-06): structural transients **direct only**, and mode
shapes **a solve per mode**.

**Modal steps** (`inputfile._modes`): MOOSE's own modal recipe, K u = ω² M u by SLEPc's
Krylov-Schur in shift-invert (MUMPS), the mass a consistent ρ u·v kernel tagged
`eigen` per body (`ADCoefReaction`, coefficient −ρ), held components zero in both
matrices (`DirichletBC` and `EigenDirichletBC`; a prescribed displacement held at zero,
as on the other solvers). The shift is negative, −0.01 (c / diagonal)², so K − σM is
never singular (a free body included) and modes come in ascending order. An
`EigenProblem` writes the active eigenvector alone, so `run.sh` solves once per mode
(`Problem/active_eigen_index=k Outputs/file_base=mode_k`; a `file_base` given on the
command line drops MOOSE's `_out`); the eigenvalues ω² come from the first solve's
`Eigenvalues` table. Contact, material models and other physics are refused there.
`tests/integration/test_benchmarks.py`: the cantilever's first pair 209.02 Hz, its next
1294.9 Hz, and the free bar's six rigid modes below 0.003 Hz then 1317 and 3574 Hz, the
same as CalculiX to five digits.

NAFEMS LE1 joins (`test_nafems_le1.py`): −0.036 %.

**Stresses per element, averaged by Puzzle (2026-12-07)**: `material_output_family =
LAGRANGE` had solved the stresses' L2 projection as nonlinear variables beside the
displacements: three times the unknowns (9 a node) and a second Newton iteration in
every solve; the damped elastica took 17 s a step and passed its hour. Now each
element's stresses are projected in it (`MONOMIAL` of the mesh's order, an aux variable,
nothing added to Newton), written element by element to `job_stress.e` (Exodus
`discontinuous`) and averaged at Puzzle's nodes by the reader over the bodies' elements
alone (`output._averaged`). Exodus's own nodal average of the same variable had counted
contact's lower-dimensional elements, where it is zero: the press fit's bore hoop read
half (that, not element means, was also why `ProjectionAux` averaging had read it 40 %
low). Patch recovery (`NodalPatchRecoveryMaterialProperty`) fails where a node's patch
meets those elements. Measured: LE1 −0.116 % → −0.036 %; the press fit's bore hoop
−3.1 % on tet4, −2.6 %, −2.4 %, −2.3 % on tet10, hex20, hex27 (the nodal projection
−2.4 %, −2.5 %, −2.3 % on the second-order ones).

**Plasticity through MOOSE's AD system**: a bar pulled by a force past yield
(H/E = 0.0025) stalled with the hand-written `IsotropicPlasticityStressUpdate` and
`ComputeMultipleInelasticStress`: the residual fell 0.25 % an iteration, the elastic
tangent's rate, and the step was cut back to nothing. The static benchmark had hidden it
(a displacement-controlled uniform bar). With `use_automatic_differentiation` and the
AD materials the whole pull took 22 Newton iterations; plastic models are written so
in static and transient steps.

**Structural transients** (`inputfile._newmark`): MOOSE's `Dynamic` action (QuasiStatic's
with inertia), the velocities and accelerations as aux variables its Newmark kernels
fill, `density` a material property per body. Newmark's average acceleration, or HHT
with `hht_alpha` (−1/3 to 0, CalculiX's sign) and the β = (1 − α)²/4, γ = 1/2 − α that
MOOSE leaves to the input; Rayleigh damping α M + β K as its mass and stiffness damping
coefficients. The modal method and a `damping_ratio` are refused (no modes), as are
contact, hyperelastic materials and heat solved beside the structure in a transient
step; forces and pressures follow amplitudes (a `PiecewiseLinear` of t scaled by the
load). `time_scheme` is heat's and is not read here, as on the other solvers. MOOSE
starts from zero acceleration, which put the sudden load's history 1.66 % of its peak
off, exactly Elmer's lag; a first step of 1e-6 dt (`KICK`, a `TimeSequenceStepper`),
over which u stays near zero, gives M a = F(0) − K u(0), the start CalculiX, Code_Aster
and FEniCSx take, and the reader drops it: 1.32 %, CalculiX's figure. Inertia scales the
system by ρ/(β dt²), and a ramp's small first residual left round-off (3.5e-9 N) out of
the relative test's reach, so transients take the absolute floor too.

Measured (2026-12-07, `test_dynamics.py`, the bar's tip against its five-mode sum, as
the largest error over the history in per cent of the peak): the sudden load 1.32 %
(CalculiX 1.33 %), with 5 % mass damping 1.98 % (1.97 %), ramped by an amplitude
0.36 % (0.35 %), a pressure ramped over T1 1.00 %, as every solver; HHT α = −0.1 with
3 % mass and 2 % stiffness damping, against CalculiX on the same mesh, 0.352 % (held to
0.4 %); `test_plasticity.py`'s slow pull in time ep 0.00872798 (0.00872818), σ
254.3640 MPa (254.3641); `test_element_choice.py`'s damped transient settles on the
elastica at 0.3004 L down and 0.0560 L in, CalculiX's figures (Bisshopp and Drucker
0.3017 L, 0.0566 L). The whole MOOSE set, statics included, passed on the per-element
stresses (51 tests, 48 minutes).

## The way in: New analysis, the solver and the Advisor (2026-12-07)

Decisions 5 and 6's entry points, so a coupled model reaches a solver that solves it:

- **New analysis** (`puzzle.new_analysis`, the GUI's form, MCP `analysis_new`, CLI
  `new-analysis`): "Thermal and structural, solved together" (`thermal_stress`: heat
  transfer and solid mechanics with the `thermal_expansion` coupling, one stationary
  step naming no physics) and "Electromagnetic waves (eigenmodes)" (`em_modes`: a modal
  step, air by default, `MATERIALS`). `fits` chooses the solver: each physics runs the
  step and every coupling set is claimed, in `SOLVERS` order then the rest, so
  CalculiX for thermal stress (MOOSE when picked) and Palace for waves.
- **A study's solver** (`menus._fitting`, `_solver_fits`): a solver must claim the
  component's couplings; the New study form says "CalculiX doesn't solve joule heating
  together: MOOSE does".
- **The refusal names who solves it** (`SolverAdapter.check`): "... does not support
  joule_heating coupling; MOOSE solves it together", from the capability matrices
  (`couplings.solvers_for`).
- **The Advisor's Study step** (`advisor._coupled_solver`): a study whose solver lacks
  one of the component's couplings is needed, with MOOSE first among the solvers that
  run every step on every physics and claim them all; its button Run it on MOOSE is one
  Edit of the study's solver (`solver:<key>`); with none, a transfer. Joule heating with
  thermal expansion is MOOSE's alone.

Tests: `tests/test_new_analysis.py` (both analyses made and solved-for; the coupled model
pointed at MOOSE by the form, the refusal and the Advisor). Still open in this record:
body loads, expert pass-through (`moose/expert.py`) and temperature-dependent elastic
properties on MOOSE.

## Body loads on MOOSE (2026-12-07)

Gravity, linear acceleration (b = −a) and rotation are written as a `BodyForce` kernel per
displacement on the loaded body's block (`inputfile._body_loads`): ρ g per volume, or
ρ ω² times a `ParsedFunction` of the distance from the axis, on the undeformed positions
(also under large deflection). The body must carry a material, since the mesh's blocks
are the material selections (`common.body_load_on_material`, as Elmer and FEniCSx). They
ramp with the other loads in a stepped static step and are scaled to N/mm³ under mm and
MPa; in a modal step they do nothing, as every load. Measured
(`tests/integration/test_body_loads.py`, now over MOOSE too): the cantilever's self
weight against its tip load −0.127 % of Timoshenko's ratio, an upward acceleration equal
to gravity down to 1e-6, the spinning quarter disc's rim −0.007 % of the plane-stress
closed form, each CalculiX's figure to five digits or more. Unit checks in
`tests/test_moose_materials.py`. Left in this record for MOOSE: expert pass-through and
temperature-dependent elastic properties.

## Settings and pass-through on MOOSE (2026-12-07)

Decision 3's settings, written only when set so defaults never move results
(`inputfile._settings`): the shared `tolerance` (Newton's `nl_rel_tol`, 1e-8 when
unset), `max_iterations` (`nl_max_its`) and `linear_solver` = iterative (GMRES on
BoomerAMG, static and transient steps only, refused beside contact, whose saddle-point
systems AMG doesn't take), beside `increments`; MOOSE's own `linear_tolerance`
(`l_tol`) and `automatic_scaling` (`settings_schema`). The pass-through
(`moose/expert.py`) is MOOSE's own command-line override path, `Block/sub/parameter =
value`: the parameter replaced in that block (never in one under it) or added at its
end; a block the input lacks is made under the deepest one it has, so a new block can be
written a parameter at a time. Malformed paths and values (no block, brackets, an open
quote, two lines) are refused before writing; a name MOOSE doesn't know fails the run
with its own message. Measured (`tests/integration/test_moose.py`
`test_settings_and_pass_through_are_written_and_solve`): the iterative cantilever's tip
equals the direct one's to 2.75e-10, with every setting and override (a new
`[Preconditioning]` block among them) in `job.i`; `tests/test_moose_expert.py` the
placing and refusals. Left in this record for MOOSE: temperature-dependent elastic
properties (done below).

## Temperature-dependent elasticity on MOOSE (2026-12-07)

The last coupling of decision 3 is a coupling of its own,
`temperature_dependent_elasticity` (heat transfer to solid mechanics, beside thermal
expansion: either may be held alone, or both). Young's modulus and Poisson's ratio are read
from the material's temperature tables at the temperature solved in the same run
(`inputfile._solid`): a `PiecewiseLinearInterpolationMaterial` per property and body
(linear between points, held beyond the ends as every table; a property without a table
written as a flat one), and `ComputeVariableIsotropicElasticityTensor` over them. It is a
separate coupling, not part of thermal expansion, because softening without expansion is
a real case (a hot part under load whose growth is free) and because turning it on
changes answers for every material with an E table: structural steel's EN 1993-1-2 table
among them. The heat physics' `temperature_dependent_materials` stays about conduction
and heat capacity.

Written where the stress is total, C(T) : (ε − ε_th), so small strain and elastic only:
an incremental stress (plasticity, large deflection) adds C(T) : dε to the old stress,
which misses the change of C, and a hyperelastic material has no E. Those are refused
(`unsupported`), and so is a component where no material has either table (`invalid`),
since the coupling would do nothing. No other adapter claims it: their refusals name
MOOSE. A transferred temperature load still uses the single values on every solver.
In the schematic, heat and structure now have two coupling sockets each. A wire drawn
between them adds the first coupling the component doesn't hold yet (`couplings.joining`).

Measured (`tests/integration/test_moose.py` `test_a_hot_bar_softens_as_its_table_says`):
the steel bar at 20 °C at its root and 400 °C at its tip, pulled by 2 kN, E falling
linearly from 200 to 100 GPa over that range, ν = 0. The stretch was −6.0e-9 of
F L ln(E0/E1) / (A (E0 − E1)), which is 2 ln 2 times the cold bar's. σxx was within
4.6e-5 of F/A at every node. Newton took two iterations: the Jacobian lacks the stress's
derivative in T, and the temperature doesn't depend on the displacements.
`tests/test_moose_materials.py` checks the tables and refusals, `tests/test_couplings.py`
the second socket's wire, and `tests/written_or_refused.py` the coupling cells.

Decision 3's couplings are now all claimed on MOOSE.

## Completing the record (2026-12-08)

The record's smaller pieces still open, built in this order (the maintainer, 2026-12-08):

- **MCP `couplings` and `ports`** (decision 5): `couplings(component, add, remove)` lists
  every coupling (what it does, the physics it joins, held or not, the physics it would
  add, the solvers that solve it together) and changes them in one edit through
  `couplings.commands`; `ports(component, add, remove)` lists the electromagnetic ports
  in the numbering the S-parameters use (`puzzle/ports.py`: lumped, wave and Floquet
  together in feature order) and adds them over the catalog's defaults or removes them
  by number, the physics added with them when missing. Both in the `physics` tool group;
  `tests/test_mcp_couplings_ports.py`.
- **The element library** (decision 5, ADR 0082): `elements/moose.py` (Lagrange solids of
  the mesh's order, first and second; the total Lagrangian kernels; temperature and
  electric potential; 2D solids, shells and beams listed but not written) and
  `elements/palace.py` (Nédélec edge elements of the `order` setting for waves and
  magnetostatics, H1 for electrostatics; tetrahedra, first-order meshes benchmarked),
  each ★ checked against its writer by `tests/test_elements.py` `TOKENS`; studies
  `currents` and `waves` join the vocabulary; `docs/elements.md` and the reference
  regenerated.
- **Palace's progress** (decision 5, ADR 0054): `adapters/palace/progress.py`, from its
  stdout: each solve of a sweep an increment (a frequency counted over every excitation,
  a time step, a terminal; scans counted k of n as Elmer's), the linear solve one
  iteration whose residual is Palace's own reduction f^n ("avg. reduction factor", n
  iterations) against `Linear.Tol` (the KSP norms it prints are in another norm: on the
  recorded sweep their last over first was 2.4e-3 where f^n was 6.4e-9, under 1e-8), an
  adaptive sweep's greedy errors against `AdaptiveTol`, SLEPc's iterations against
  `Eigenmode.Tol`, unknowns, memory, `--> Warning!` blocks and MFEM's errors; the log
  window no longer marks its error estimates as errors (`solver_logs.QUIET`).
  `tests/test_progress_palace.py` on six recorded runs (eigenmode, driven, adaptive,
  transient, electrostatic, magnetostatic), `test_palace.py`
  `test_progress_follows_the_eigen_solve` live.
- **Theory notes** (decision 5, ADR 0083): `theory/coupled-physics.md` (one Newton
  solve over every unknown, its stopping test, what each coupling adds, when solving
  together differs from a transfer, the benchmarks) and `theory/waves-and-ports.md`
  (the vector wave equation on Nédélec elements, boundaries, eigenmodes and Q, S and
  impedances through lumped, wave and Floquet ports, adaptive sweeps and pulses, elements
  per wavelength), each ending in its sources, linked from the analyses guide.
- **The panel's tabs** (decision 6): `gui/modes_panel.py` in three tabs, each shown when
  the run has it: Modes (frequency, Q, each lumped port's Q; a double-click shows that
  mode in the view), S-parameters (|S| in dB and the phase against frequency on
  `solution_panel.Plot`, the pairs ticked, all up to four, else the first excited
  port's; ports named by their faces in Palace's numbering through `puzzle.ports`; the
  table; Export Touchstone…) and Matrices (by terminal name, the electric potentials or
  surface currents in order). It keeps the name Modes and matrices, not "RF results",
  since it shows structural modes too. `tests/test_modes_panel.py`.
- **A recipe for |S|** (decision 5): `clusters.RECIPES["s_parameters_db"]`, S-parameters
  in dB: |S| in dB with a −3 dB limit line on one Plot and the phase on another, from
  one sweep, in one batch (`tests/test_clusters.py`).
- **CI's selection** (decision 5): `solvers.yml`'s `palace` job runs every Palace test
  (ports, wave ports, Floquet ports, and the capacitor by `-k palace`), and its `moose` job
  every file with a MOOSE case (contact, benchmarks and LE1, body loads, dynamics,
  plasticity, large deflection, hyperelasticity): 24 Palace cases in all, 21 MOOSE cases
  in the files added.
- **The Advisor's needs** (decision 5): `electric_currents` needs a potential and a
  ground; `electromagnetic_waves` in a sweep or a pulse needs an excited port (a port at
  excited = 0 counts for nothing, `advisor._present`), eigenmodes nothing; Palace's
  surface current is a magnetostatic source beside coils. `tests/test_advisor.py`.
- **Settings > Solvers' Build** (decision 6): the images aren't published, so Pull applies
  to OpenCourant alone. `puzzle/solver_images.py`: a missing solver whose image is built
  here says how in its row (`hint`: build it, or `PUZZLE_MOOSE_PATH`/`PUZZLE_PALACE_PATH`;
  in an installed app, which ships no `containers/`, from Puzzle's source), and Build a
  solver's image… (or `puzzle solvers --image moose`) runs the engine that answers on
  `containers/<solver>`, tagged as solves look for it. `tests/test_solver_images.py`.
- **Each physics' residual** (decision 6, the Solution panel): a MOOSE input solving
  several physics writes `[Debug] show_var_residual_norms`; the parser sums each
  physics' variables (`progress.physics_of`: the displacements together, temperature,
  potential, contact's multipliers, gap heat flux) and reports each over the total's first
  residual against the total's criterion, capped at the total (it prints six digits), so
  the panel draws a curve per physics under the total. On the recorded thermal bending
  run the temperature met the criterion at the third iteration and the displacements at
  the fourth. MOOSE's last set-up warning ran into the residuals with no blank line and
  had swallowed them; a message now ends at a residual line. `tests/test_progress_moose.py`
  on the recorded run (`moose_coupled`); the coupled integration tests unchanged.
- **The temperature in the displacements' Jacobian** (decision 6): that recorded run
  warned "Missing coupled variables {temperature}" once per displacement kernel: the
  SolidMechanics action wasn't given the temperature, so Newton missed d ε_th/dT and
  dC/dT. `inputfile._solid` now sets `temperature` on the action beside thermal
  expansion or temperature-dependent elasticity (not with AD, whose Jacobian is whole).
  Thermal bending now converges in one Newton iteration instead of four, the answers
  unchanged; `test_moose.py` asserts no warning and no second iteration.

## Fully incompressible rubber, on FEniCSx (2026-12-08)

Amendment 3's next item for hyperelasticity, mixed u–p for D1 = 0. Code_Aster was the
candidate named (3D_INCO_UPG, ADR 0082), and it can't: measured on the rubber bar,
STAT_NON_LINE stops with ELEMENTS3_16 "Comportement: GREEN_LAGRANGE non implanté" on
MINC_TETRA10, and ELAS_HYPER takes Green–Lagrange alone. A rubber puts the whole step
under Green–Lagrange, so Code_Aster now refuses any `mixed_up` element choice beside a
hyperelastic material before writing (it had written it and failed in the solver).
CalculiX has no hybrid elements. So the solver for a fully incompressible rubber is
FEniCSx, where u–p is exact:

- `study.solve_solid_large`: static 3D finite strain by Newton with UFL's exact
  Jacobian. Strain energies per material: CalculiX's and Code_Aster's Mooney–Rivlin,
  W = C10 (Ī1 − 3) + C01 (Ī2 − 3) + (J − 1)²/D1 (Neo-Hookean at C01 = 0), the same
  energy the other two solve; elastic bodies St Venant–Kirchhoff, as their elastic
  materials under large deflection. D1 = 0, or the bodies choosing `mixed_up`:
  Taylor–Hood P2–P1 with p (J − 1) − D1 p²/4, which is the compressible energy again
  where D1 > 0 and holds J = 1 at D1 = 0 (every body hyperelastic, quadratic
  tetrahedra; refused otherwise).
- Loads ramped over the shared `increments` (10 by default; refused on a linear step,
  where it would do nothing), an increment that fails halved and grown back by 1.5.
  The first Newton correction of an increment carries the held dofs' change from the
  tangent at the converged state: moving them first crushed the element layer under
  a moved face (a 2.5 mm pull gave an 11 mm first correction and J < 0). Forces,
  tractions and body loads dead; a pressure follows the face (−p J F⁻ᵀN). Each
  increment is a step: displacement, Cauchy stress and `reaction_force`, the residual
  at the held dofs. `case.LARGE_FEATURES`, kept in step with study.py by a test.
- With it FEniCSx takes `geometric_nonlinearity` on static 3D steps (it refused it
  before) and claims `hyperelasticity`.

**Measured** (`tests/integration/test_hyperelasticity.py`, the 10 x 10 x 100 mm bar on
tet10): with bulk modulus 1000 times the shear, Neo-Hookean and Mooney–Rivlin at 1.5
and 0.7: −0.057 %, −0.051 %, −0.027 %, −0.032 % of the incompressible closed form,
CalculiX's and Code_Aster's figures to the digit. At D1 = 0 the stretch is homogeneous
and quadratic elements hold it whole: the force is the closed form to 7e-15 and the
sides draw in by λ^−½ to 2e-17 m (tolerance 1e-10); Mooney–Rivlin and the squashed bar
the same, at most 9e-15. Large deflection (`test_element_choice.py`): the pressed
cantilever −27.2247 mm down, −2.1354 mm in (CalculiX −27.2247, −2.1355), the elastica
0.3004 L and 0.0560 L, CalculiX's.

## More strain energies: Yeoh, Ogden, Arruda–Boyce (2026-12-08)

Amendment 3's next item. `Hyperelasticity.model` takes `yeoh` (C10, C20, C30: powers of
Ī1 − 3), `ogden` (up to three pairs μᵢ, αᵢ; W = Σ 2μᵢ/αᵢ² (λ̄1^αᵢ + λ̄2^αᵢ + λ̄3^αᵢ − 3), so
the shear modulus is Σμᵢ) and `arruda_boyce` (μ and the locking stretch λm, the five-term
series; its volume term ((J² − 1)/2 − ln J)/D), Abaqus's forms, which CalculiX takes. The
new constants are left out of the stored file at 0 (a wrapping serializer), so a rubber
stored before keeps its content hash and run key; each model's validator asks for its own
constants in words. `Hyperelasticity.shear_modulus()` sizes MOOSE's tolerances and the
test's D1.

- CalculiX writes all three (`inp._hyperelastic_cards`): YEOH's D2 and D3 and Ogden's
  D2… as 1e30, since rubber.f divides by each; Ogden's constants eight a line.
- Code_Aster's ELAS_HYPER is C10, C01, C20 and K: it writes Yeoh with C30 = 0 and refuses
  C30, Ogden and Arruda–Boyce, pointing to CalculiX.
- FEniCSx adds Yeoh's terms and Arruda–Boyce's series and volume term to its energy
  (cellwise, only when a body uses them), compressible or, at D1 = 0, in u–p (Arruda–
  Boyce with D1 > 0 is refused there). It refuses Ogden: UFL's principal stretches have
  no derivative where two are equal, as at rest. UFL's quadrature estimate grows with
  each power of Ī1 (the Yeoh bar took over 30 minutes against Neo-Hookean's 3), so the
  residual is integrated at the degree estimated for Mooney–Rivlin, which the earlier
  figures keep to the digit: the Yeoh bar takes 36 s.
- MOOSE stays Neo-Hookean and names the form it refuses.
- The material builder offers the five models, showing each one's constants only.

**Measured** (`test_the_other_strain_energies_follow_their_closed_forms`, the same bar, bulk
modulus 1000 times the shear modulus, against the incompressible uniaxial closed forms
P = dW/dλ; tolerance 0.1 %), at 1.5 and 0.7: Yeoh (0.4, −0.04, 0.01 MPa) −0.046 % and
−0.022 % on CalculiX and FEniCSx; Yeoh without C30 −0.066 % and −0.030 % on CalculiX,
Code_Aster and FEniCSx; Treloar's three-pair Ogden −0.047 % and −0.028 % on CalculiX;
Arruda–Boyce (0.8 MPa, λm = 3) −0.060 % and −0.028 % on CalculiX and FEniCSx. The solvers
agree with each other to six digits in every case. Fully incompressible on FEniCSx, Yeoh
and Arruda–Boyce join the D1 = 0 test: all eight cases within 2.9e-15 of the closed form
(4e-16 to 7e-15 before the quadrature change), the sides within 8e-18 m.

## Constants fitted to test data (2026-12-09)

This is Amendment 3's next item. A rubber is usually known by its test curves, not by its
constants. `puzzle/materials/hyperfit.py` fits any of the five strain energies to
uniaxial, equibiaxial and planar (pure shear) tests: Treloar's three incompressible,
homogeneous tests with free lateral faces. Each test is nominal stress against stretch.

- **Stresses.** Each test's stress is P = g W1 + h W2, the strain energy's derivatives
  by Ī1 and Ī2 times each test's factors; Ogden uses its principal form. The tests check
  these formulas against the work of each strain energy along each test's path, P =
  dW/dλ over the faces pulled, written out apart from them (to 1e-7).
- **Fitting.** Every form is linear in its moduli once its shape constants are fixed.
  So the moduli are linear least squares inside a search over the shape constants
  (variable projection):
  - Neo-Hookean, Mooney–Rivlin and Yeoh are solved directly.
  - Arruda–Boyce takes a bounded search over λm.
  - Ogden runs SciPy's `least_squares` over the exponents, from each combination of
    seven starting exponents.

  Errors are relative by default, as in Abaqus, so small strains count as much as large
  ones; absolute errors are a choice.
- **Stability.** Drucker's condition is checked in each test, as Abaqus checks it: the
  true stress must rise with the logarithmic strain. Each test reports the range of
  stretches about 1, between 0.1 and 10, where it does.
- **Warnings.** A fit warns when it is unstable inside a test's own stretches, when it is
  stable only over a narrow range, and when one kind of test was fitted with more than
  one constant.
- **D1.** These tests are incompressible, so they don't fix D1. It is 0, typed in, or
  taken from a Poisson's ratio: K = 2μ0(1 + ν)/(3(1 − 2ν)), D1 = 2/K.
- **The way in.**
  - The material builder's Fit to test data… (`gui/hyperelastic_fit.py`) takes pasted or
    loaded tests. A header's `[unit]` names the stress unit. The strain can be
    engineering, stretch or true, and the stress nominal or true. The dialog draws the
    tests and the fit, and its constants go into the fields, kept exact.
  - The MCP tool `material_fit_hyperelastic` returns the fit and, for a project
    material, the edit to submit. It reads files inside the project only.
  - The `materials` skill and guide describe both.

**Measured** (`tests/test_hyperfit.py`, on data made from known constants in the three
tests):
- Neo-Hookean, Mooney–Rivlin and Yeoh come back to 1e-15.
- Arruda–Boyce's λm and μ come back to 1.2e-9 and 7.2e-10.
- Ogden's three pairs for Treloar's rubber, as usually quoted (0.63, 0.0012, −0.01 MPa;
  1.3, 5, −2), come back in 0.8 s, the stresses to 1.4e-15. Those constants are
  Drucker-unstable in equibiaxial tension past a stretch of 3.98, which the fit reports.

### Other rubbers on MOOSE, not written (2026-12-09)

MOOSE stays Neo-Hookean only (the maintainer's choice, 2026-12-09). Looked at in the
image pinned in `containers/moose` (MOOSE of 2026-08-15):

- **Its materials.** The Lagrangian system's only hyperelastic material is
  `ComputeNeoHookeanStress`. Every other form would go through
  `ComputeLagrangianStressCustomPK2`, which reads a PK2 stress and its derivative with
  respect to F from other material properties.
- **A material of Puzzle's own.** The image ships MOOSE's libraries and programs but not
  its headers or a C++ compiler on the path. A Mooney–Rivlin material would mean building
  MOOSE from source in Puzzle's image: an hour or more and several GB per build, redone on
  every MOOSE upgrade, where CI now adds a thin layer each run.
- **NEML2** (in the image, reachable through MOOSE's NEML2 bridge) has no hyperelastic
  model. Its building blocks (determinant, invariants, products, linear combinations)
  have no power, so they can't form the J^(−2/3) and J^(−4/3) of Puzzle's isochoric
  invariants. Its TorchScript input needs PyTorch to write the model, which Puzzle
  doesn't carry.

So Mooney–Rivlin, Yeoh, Ogden and Arruda–Boyce are refused on MOOSE with the solvers that
write them named. Their shoot-out is CalculiX against Code_Aster (equal to six digits on
the stretched and squashed bars) and FEniCSx, each within 0.07 % of the closed form.
Revisit if MOOSE gains a Mooney–Rivlin material, or NEML2 a power.

### Navier–Stokes on MOOSE (2026-12-09)

The first of MOOSE's other modules: steady laminar incompressible flow, with or without
a temperature carried by it, as a third CFD solver beside Code_Saturne and OpenFOAM,
with the same features and values (`adapters/moose/flow.py`).

- **The equations.** MOOSE's finite-volume Navier–Stokes through its Physics syntax
  (`Physics/NavierStokes/Flow`, WCNSFVFlowPhysics, incompressible): Rhie–Chow
  interpolation, momentum and mass solved together by Newton with MUMPS, upwind
  advection (its default). The temperature is `FluidHeatTransfer` coupled to that flow,
  its conductivity and specific heat the material's single values. The finite-element
  form (INSAD) and the segregated SIMPLE one (`FlowSegregated`) were left: the first
  gives nodal values where the other CFD solvers give cell values, and Newton converged
  the laminar channel in three iterations, so SIMPLE's iterations buy nothing yet.
- **Boundaries.**
  - A velocity inlet is a fixed velocity U along the face's inward normal (each face
    turned toward its cell, area-weighted). MOOSE refuses a fixed inlet temperature
    beside its flux inlet ("an undesirable inlet source term"), and Code_Saturne and
    OpenFOAM fix both, so the inlet is fixed here too. One vector per inlet, so a
    curved inlet is refused.
  - A pressure outlet is `fixed-pressure` at p. A wall is `noslip`, a symmetry plane
    `symmetry`.
  - Heat: the inlet's temperature (required, `check_inlet_temperatures`); a wall's
    temperature or heat flux into the fluid, other walls and symmetry planes adiabatic.
    Convection walls are refused for now.
  - Code_Saturne and OpenFOAM make boundary faces in no selection walls; MOOSE has no
    side set for them, so they are refused (`flow.check_mesh`).
- **Results** are MOOSE's element variables (`vel_x`.., `pressure`, `T_fluid`) in
  Exodus, matched to Puzzle's elements by their node-average centres (`layer.match`),
  stored per cell as `velocity`, `pressure` and `temperature` in Pa, m/s and K.
- **Refused** until benchmarked: turbulence, transient steps, a mass-flow inlet, 2D
  models, second-order meshes, the iterative linear solver (a saddle point), and flow
  beside any physics but heat.

**Measured** (2026-12-09, on the benchmarks the other two pass):
- `test_channel_flow.py`, the laminar channel: peak −0.226 %, profile 0.210 % (L2),
  dp/dx −0.947 %, Code_Saturne's figures to the digit (32,000 hexahedra, 95 s with the
  mesh).
- The same file's pipe on hexahedra against Hagen–Poiseuille: dp/dz −2.5 %, the profile
  2.0 %, within the 4 % the others are held to (−1.7 % and −2.0 % there).
- `test_heated_channel.py`: the bulk gradient −0.498 % from the energy balance, the
  developed profile 0.02 %, as the other two.
- `test_cfd_shootout.py` `test_moose_joins_the_channel_shootout`, against OpenFOAM on
  one mesh: velocity L2 0.313 %, its largest value 0.017 %, pressure L2 0.254 %, held
  under 0.35 %, 0.02 % and 0.28 %.
- Claims are one list across physics, so the flow's `symmetry` claims the structural
  symmetry plane too, which Puzzle makes displacement supports on the global axes before
  writing (ADR 0081): `test_symmetry_solved.py`'s bar on three planes passes on MOOSE
  as on the others, its end and side to the digits printed. Planes across no global
  axis carry axes, which MOOSE refuses.

Next for flow on MOOSE: its k-ε turbulence (`Physics/NavierStokes/Turbulence`) on the
turbulent channel at Re 1e5, a convection wall, and transients.

### k-ε turbulence on MOOSE (2026-12-09)

MOOSE has one RANS model, k-ε (no k-ω SST: `turbulence_handling` is mixing-length,
k-epsilon or none), so `turbulence_model = "k-epsilon"` is written and SST refused
(`flow._turbulent`).

- **On SIMPLE, not Newton.** MOOSE validates its turbulent channels on the linear
  segregated form (`FlowSegregated`, `TurbulenceSegregated`, the `SIMPLE` executioner;
  its `channel_ERCOFTAC` tests), and its Newton k-ε inputs are lid-driven cavities
  without wall functions. So a turbulent flow is written that way, with MOOSE's own
  test's relaxations (momentum 0.7, pressure 0.3, k and ε 0.2) and BoomerAMG on each
  linear system; the step's `iterations` are SIMPLE's (default 2000, as OpenFOAM's),
  and `tolerance`, `max_iterations` and `linear_solver`, Newton's, are refused there.
  Laminar flow stays on Newton.
- **Boundaries.** The inlet's k = 1.5 (U I)² and ε = C_μ^0.75 k^1.5 / (0.07 D_h), as
  OpenFOAM and Code_Saturne take them from the intensity and hydraulic diameter; MOOSE's
  Physics write no k or ε conditions, so the inlet values are Dirichlet and the outlets
  outflow conditions (`LinearFVBCs`), symmetry planes left at zero gradient. No-slip
  walls are its `turbulence_walls` with the equilibrium wall functions (`eq_newton`, no
  bulk treatment), as MOOSE's channel; the flow starts from the first inlet's velocity,
  k and ε.
- **The turbulence on the flow's block.** MOOSE pairs a flow with its turbulence by
  block: left on every block while the flow was on the fluid's, the turbulence solved
  (its μ_t was right) but the momentum flux kept the laminar viscosity alone: a plug
  flow at a ninth of Dean's friction. `DumpObjectsProblem` showed it (`mu = 0.001002`,
  then `mu = mu_eff`).
- **Results** add `turbulent_kinetic_energy`, `turbulent_dissipation` and
  `turbulent_viscosity` (μ_t, Pa·s) per cell.
- **Refused** still: heat in a turbulent flow (the segregated heat physics' wall
  functions are untested here), k-ω SST, and the rest the laminar flow refuses.

**Measured** (2026-12-09, `test_turbulent_channel.py`: water at 5 m/s, Re 1e5, 2 mm
hexahedra, 1500 iterations, 16 minutes): dp/dx −1.66 % of Dean, Uc/U −1.82 %, the mean
turbulent viscosity +15.7 % of the log law's; at 3000 iterations −1.35 %, −1.37 % and
+5.0 %. Held to 2 %, 3 % and 30 % (the last two the others' too). The friction is the
nearest to Dean's of the three codes' k-ε (Code_Saturne −7.0 %, OpenFOAM −6.5 %).

### Porous flow on MOOSE (2026-12-09)

The first of MOOSE's other modules: one fluid filling a porous body, Darcy's law,
through PorousFlow. The physics `porous_flow` (catalog: features `pore_pressure`, p in
Pa, and `fluid_flux`, q in m/s, the Darcy flux into the body; a face with neither is
impermeable), stationary or transient, on MOOSE alone (`adapters/moose/porous.py`).

- **The action.** `PorousFlowBasicTHM` with `coupling_type = Hydro` and
  `multiply_by_density = false` solves (1/M) ∂p/∂t − ∇·(k/μ ∇p) = 0 with 1/M =
  φ/K_f + (α − φ)(1 − α)/K, the form MOOSE's own Terzaghi test uses, and adds the Darcy
  velocity as auxiliaries (`add_darcy_aux`). Gravity is left out: p is the pressure
  above hydrostatic. A Neumann condition's value there is the Darcy flux in, checked
  against q μ L / k.
- **Where the data live.** The porous medium's on the material (`permeability` m²,
  `porosity`, `biot_coefficient`; the group Porous media; `needs_for` asks permeability,
  porosity too in a transient), the fluid's on the physics (`fluid_viscosity`,
  `fluid_bulk_modulus`, `initial_pressure`; `catalog.PHYSICS_DEFAULTS`, water, seeded
  by the GUI's Add physics), since one material may hold different fluids. α < 1 needs
  the skeleton's K from E and ν (`PorousFlowConstantBiotModulus`'s
  `solid_bulk_compliance` 3(1 − 2ν)/E).
- **Results.** `pore_pressure` at the nodes, `darcy_velocity` per element (BasicTHM's
  constant monomials), matched by cell centre.
- **Refused:** porous flow beside other physics in a component (consolidation is the
  next step, a coupling with solid mechanics through `coupling_type =
  HydroMechanical`), every other solver.

**Measured** (2026-12-09, `test_porous_flow.py`: a 1 m column, k 1e-12 m², φ 0.2,
water, 20 mm hexahedra): steady and linear to 7.4e-10 Pa of 100 kPa, the Darcy velocity
to nine digits; an inflow's pressure q μ L / k exact; a drained column within 0.272 %
of the series at 5 ms, 0.053 % at 20 ms (backward Euler, dt 0.1 ms), held to 0.3 %.

### Consolidation on MOOSE: the poroelasticity coupling (2026-12-09)

A coupling `poroelasticity` (`schema.COUPLED_PHYSICS`: porous flow drives the
structure), claimed by MOOSE alone: Biot's equations, the pore pressure pushing on the
skeleton (σ = σ′ − α p I) and the skeleton's volumetric strain rate feeding the fluid's
storage (α ε̇_v).

- **PorousFlow's action carries the structure.** `PorousFlowBasicTHM` with
  `coupling_type = HydroMechanical` adds the stress divergence, the effective-stress
  coupling and the strain term in the storage itself (`DumpObjectsProblem` on MOOSE's
  `terzaghi_basicthm.i`), so MOOSE's SolidMechanics action, which would add a second
  stress divergence, is not written: `inputfile._poro_solid` writes the strain,
  elasticity and stress materials, Puzzle's first-order stress projections (the action's
  constant ones off: `add_stress_aux = false`) and the shared supports and loads
  (`_structural_bcs`, split out of `_solid`). The action takes one Biot coefficient, so
  bodies with different ones are refused.
- **Linear solves.** The residual mixes newtons and m³/s; Newton's relative test stalled
  at round-off once the consolidation slowed (|R0| falling each step), and a floor sized
  to the stiffness would have skipped the pressure. The problem is linear, so it is
  written `solve_type = LINEAR`, one solve per step; `tolerance` and `max_iterations`
  are refused there.
- **No density.** A transient step beside porous flow is consolidation, quasi-static:
  `registry.needs` drops density for the structure under this coupling.
- **Stress** is the effective stress, tension positive.
- **Refused** for now: body loads (the fluid has no gravity either), contacts, material
  models, large deflection, modal and other steps; no reaction forces (the action's
  kernels take no `save_in`).

**Measured** (2026-12-09, `test_consolidation.py`: the porous column made a soil, E 10
MPa, ν 0.25, α 1, loaded by 100 kPa on its draining end, backward Euler at 0.05 s to 40
s, six minutes): steady, the settlement q m L to nine digits; in time, against
Terzaghi's series (Verruijt 2013, 2.2), the pressure within 0.33 % of q at 2 s and 0.03
% at 40 s, the settlement −0.31 % and −0.025 %, the total stress σ′ − p within 0.099 % of
−q away from the drain (an element's stress there holds its mean pressure: 3.6 % at 2
s). Held to 0.4 %, 0.4 % and 0.12 %.

### Fluid–structure interaction on MOOSE (2026-12-10)

A coupling `fluid_structure_interaction` (`schema.COUPLED_PHYSICS`: fluid flow and solid
mechanics), claimed by MOOSE alone (`adapters/moose/fsi.py`): the flow's stress loads the
structure, and the structure's motion moves the fluid's boundary with it, in one system
solved by Newton.

- **Which body is which.** A body whose material is of type Fluid (or has a viscosity
  and no Young's modulus: `registry.is_fluid`) is the fluid; the rest are the
  structure. Under the coupling each body needs only its own physics' properties
  (`registry.applies`, used by `schema._incomplete_materials`).
- **The fluid** is MOOSE's finite-element incompressible Navier–Stokes (INSAD: a vector
  Lagrange velocity and the pressure, PSPG and SUPG stabilised, the pressure integrated
  by parts) on the displaced mesh, the mesh's velocity subtracted from the advection
  (`INSADMomentumMeshAdvection`, SUPG on the relative velocity). The finite-volume flow
  of 2026-12-09 has no moving mesh. The fluid's mesh is moved by a Laplace equation on
  the displacements (undisplaced), each outer face off the structure holding its normal
  component (`ParsedGenerateNodeset` per face, the structure's nodes excluded; all three
  when the face is not normal to an axis).
- **The structure** is linear elastic and small strain (`StressDivergenceTensors`), its
  velocity a variable of its own: ρ dv/dt from `ADScaledCoupledTimeDerivative`, and
  du/dt = v from `CoupledTimeDerivative` with a `MatReaction`. Steady, v = 0.
- **The interface** (`SideSetsBetweenSubdomainsGenerator`, `fsi_interface`) is
  `ADPenaltyVelocityContinuity` at 1e3 √(E ρ_fluid): equal and opposite forces from the
  velocities' jump, the fluid's stress carried to the structure through it. Its Newmark
  variant, with `InertialForce` and Newmark's auxiliary velocity, drove the liquid at
  twice the bar's speed (a period of 0.30 s for 0.231 s): rejected.
- **Flow in time.** A `fluid_flow` transient step without the coupling is the same
  fluid on a fixed mesh: MOOSE now claims transient laminar flow without heat.
- **Refused** for now: second-order meshes (the INSAD kernels take first-order
  Lagrange), turbulence, heat beside it, contacts (the bodies share nodes), large
  deflection, material models, several fluid materials, the iterative linear solver
  (a saddle point), time schemes other than backward Euler and BDF2, steps other than
  stationary and transient, a fluid boundary face without a condition, structural
  features on the fluid's faces, curved inlets and outlets, symmetry planes off an
  axis. No reaction forces are read yet.

**Measured** (2026-12-10, `test_fsi.py`): the steady piston (a 1 m elastic bar, E 1 MPa,
pressed by a 1 m liquid column at 1 kPa) shortened by p0 L / E to 1e-6, the liquid at p0
to 1e-6; in time, against the series of a bar with the column as an end mass (first
period 0.231 s), within 0.60 % of the static shortening over 0.3 s at 1 ms with BDF2
(held to 0.7 %, 461 s); the start-up of plane Poiseuille flow against its series within
0.27 % of the steady peak at 0.1, 0.3 and 1 s (held to 0.3 %, 207 s). `test_fsi_model.py`
checks the input and the refusals.

### Phase field on MOOSE (2026-12-10)

A physics `phase_field` (MOOSE's phase_field module, `adapters/moose/phasefield.py`):
one phase variable between 0 and 1 with the double-well free energy W φ²(1 − φ)² +
κ/2 |∇φ|², evolved in transient steps by Allen–Cahn (an order parameter, not conserved:
`AllenCahn` + `ACInterface`) or Cahn–Hilliard (a concentration, conserved, split into φ
and μ: `SplitCHParsed`, `SplitCHWRes`, `CoupledTimeDerivative`).

- **Set up by the interface, not the coefficients.** The physics' settings
  (`catalog.PHYSICS_DEFAULTS`) are the interface's width δ (the tanh profile
  ½(1 + tanh(2x/δ)), about its 10–90 % width), its energy σ, and Allen–Cahn's interface
  mobility m (v = m σ H) or Cahn–Hilliard's diffusivity D; the writer makes
  W = 12σ/δ, κ = 3σδ/2, L = 2m/(3δ), M = D/(2W). Each has a unit of its own, so
  switching the model never leaves a mobility in the wrong one; experts reach the
  coefficients through the pass-through.
- **Starting states per body.** `initial_phase` (φ, and a seeded uniform `noise` about
  it: `RandomIC`) on bodies, `phase_value` (φ held) on faces; faces left alone pass
  nothing. Feature values are quantities, so an expression for the start is not
  offered; bodies are the way to shape it.
- **Results:** `phase` and `chemical_potential` at the nodes, the global `free_energy`
  (`TotalFreeEnergy` integrated) and `phase_content` (∫φ dV) from `job_out.csv` by time.
- **Newton's floor.** In SI a millimetre model's residuals are about 1e-13, under the
  1e-12 floor `_executioner` wrote everywhere, which would have taken the first iterate:
  its least floor is now an argument, and the phase field's is 1e-13 of the model's
  volume per step. Cahn–Hilliard's two equations (J and m³/s) take MOOSE's automatic
  scaling, and no line search (PETSc's stopped at DIVERGED_LOCAL_MIN).
- **Refused** for now: steady steps, Crank–Nicolson, other physics beside it (no
  phase-field fracture or coupled elasticity yet), two initial phases on one body,
  several order parameters (grain growth with many grains), 2D models.

**Measured** (2026-12-10, `test_phase_field.py`, δ = 50 µm, σ = 1 J/m², a quarter
cylinder of 0.5 mm in a slab one element thick, tetrahedra of δ/6, five minutes for
both): Allen–Cahn's dR²/dt within 0.89 % of −2mσ, its free energy within 0.14 % of σ
times the area (held to 1 % and 0.2 %; on hexahedra 2.3 % at δ/4 and 0.49 % at δ/8, the
mesh's error as h²); Cahn–Hilliard's equilibrium potential within 0.45 % of σ/R
(Gibbs–Thomson, the radius from the content less the matrix's μ/2W), uniform to 0.12 %,
the content to 6e-14 (held to 0.5 %, 0.15 % and 1e-12).

### MultiApps on MOOSE: coupled studies (2026-12-10)

Couplings (`Component.couplings`) join physics in one input. What one input can't hold
is two components, each its own study and mesh, affecting each other: heat crossing a
joint between parts meshed apart, or each starting at its own temperature. A project
object `CoupledStudy` (kind `coupled_study`, `model/schema.py`) names two studies and
its `exchanges` (a field from one study's face onto the other's), with `iterations`
(30), `tolerance` (1e-8) and `relaxation` (0.5). It is solver-neutral, so ADR 0113's
preCICE plan can take it too; MOOSE solves it now (`Capabilities.exchanges`).

- **Solving.** The first study leads: MOOSE's main application, with the other a
  sub-application (`FullSolveMultiApp` steady, `TransientMultiApp` in time) run at the
  start of each pass (`adapters/moose/multiapp.py`). A temperature crosses by
  `MultiAppGeneralFieldShapeEvaluationTransfer` into a `MatchedValueBC`; a heat flux as
  `DiffusionFluxAux` (constant per face element) by
  `MultiAppGeneralFieldNearestLocationTransfer` into a `CoupledVarNeumannBC` (a
  first-order monomial into a boundary isn't supported). Picard passes until the lead's
  residual at a pass's start falls by the tolerance; the absolute floor scales with k
  and the model's size (`multiapp.floor`: copper's first pass sat at 4e-12 W).
- **Which side takes the temperature** (`coupled.heat_joint`): in time the less
  effusive, k√(ρc), since a Dirichlet–Neumann pass multiplies the mismatch by the ratio
  of the side taking the temperature's effusivity to the other's. Steady the ratio is of
  how stiffly each side holds the joint, which its other conditions decide: a half
  cooled along its side held it 1.4 times as stiffly as the other half, and at
  relaxation 1 the passes diverged. So the default relaxation is 0.5 on the lead's own
  temperature (the executioner's `relaxation_factor`, `transformed_variables`), which
  shrinks the mismatch for ratios up to three either way round: 11 passes there.
  Relaxing the sub-application's temperature instead left 0.67 a pass; MOOSE's secant
  failed in 30 passes and Steffensen took 24.
- **Runs.** Running either study runs the lead (`solve._study_run(_coupling=)`), which
  writes the other's input in `partner/` first; each study's results are stored under
  its own run key, and each key holds the other study's setup (`graph.run_hashes`
  `own["coupled"]`). A face taking an exchange can't carry its own condition; heat alone,
  one solve step each of one type and time step, no sweeps or shoot-outs (`coupled.check`,
  problems `coupled_study`). Kept: the factorisation between passes
  (`reuse_preconditioner`, 20 % faster passes).
- **Reached** from Model → Studies → New coupled study…, the tree's Coupled studies, the
  schematic (each exchange a data wire), MCP `coupled_study`; skill `coupled-studies`,
  guide Coupled studies.

**Measured** (2026-12-10, `test_coupled_studies.py`, two 100 mm halves at k 10 and 50,
meshed at 2.5 and 1.6 mm, five minutes for the three): steady through both, exact to
7.5e-7 K; two bars put end to end at 400 and 300 K, the joint within 7.7e-4 K of the
effusivity mean, the profiles within 0.095 and 0.027 K of erf (BDF2 at 2 s), the heat
held to 6.7e-4; a cooled side against the bar as one input, 0.52 % of the rise on the
coarser half, 9.7e-6 on the other.

**A heat study and a structure study (2026-12-10).** A structural joint (displacement
one way, traction the other) was tried and shelved: Dirichlet–Neumann diverged whenever
the floating side was the stiffer, stresses read on a face were far off, and Robin and
Steffensen variants didn't settle it. What was kept is the usual MultiApps use: the
heat and the structure of one model as two studies (each step's `physics` one of them,
on one component or alike ones), `coupled.thermal_stress` making the exchanges, chosen
in New coupled study… or MCP `coupled_study` without faces (`coupled.make`).

- `body_temperature` (heat → structure, per body): an auxiliary `temperature` in the
  structure (from its reference temperature before the first pass) driving its
  `ComputeThermalExpansionEigenstrain`, by `MultiAppGeneralFieldNearestLocationTransfer`
  from and to the body's blocks. `ShapeEvaluation` was tried first: on a face two bodies
  share, a node of one took the other's value whatever `from_blocks` said (the cap read
  the base's 35.8 K lower, and the contact pressure came out 2.6 to 93 MPa for 20);
  mesh divisions with matching indices are refused for shape evaluation. Nearest node
  is exact on the same mesh, the node spacing times the gradient otherwise.
- `contact_pressure` (structure → heat, per contact with `conductance_per_pressure`):
  the structure's `c<i>_normal_lm` from its secondary lower-dimensional block, nearest
  node, into a variable on the heat study's gap block, which feeds
  `GapFluxModelPressureDependentConduction` and h0's touching flag as in one input.
- The heat study leads; the relaxation is 1 (`thermal_stress` sets it): the temperature
  moves the pressure only a little, and at 0.5 the passes shrank by 0.52, past 15
  passes. Steady steps (in time below), small strain and no frictional contact so far
  (`multiapp.check`); the structure's Newton has an absolute floor 1e-12 E L²
  (`multiapp.structure_floor`).

Measured (`test_coupled_thermal_stress.py`, test_gap_conductance.py's pressed stack split
in two studies): without expansion the jump q/h +1.4e-5 as the one input, two passes;
with expansion against the one input, temperature 3.8e-8 of the rise, displacement
2.4e-8, five passes.

**In time (2026-12-11).** A transient heat study pairs with a structure study whose step
stays stationary (`coupled.paced`; `coupled.check` lets the step types differ for this
pair alone): the structure is solved at each of the heat's times, quasi-statically. Its
executioner is a Transient at the heat's time step and end time (`multiapp.paced`, the
step handed to `_executioner`), each step a static solve with no time derivative, so the
lead's `TransientMultiApp` steps it with the heat inside each step's Picard passes; a
step per time is read back (`stepped`, value the time), its increments the heat's times
(a path-dependent material's too). A structure in time (dynamics) beside the heat is
refused: thermal transients are far slower than the structure's periods, and MOOSE's
one input refuses heat beside dynamics already. Measured: a steel bar on rollers, its end
stepped 100 K, the far face's mean movement α∫(T − T_ref)dV/A of the heat's own
temperature to 7.8e-15 at each of ten times; the stack in time without expansion, the
heat alone across a constant h0 + a p to 4.5e-5 of the rise at every time
(`test_coupled_thermal_stress.py`).

### Level set on MOOSE (2026-12-11)

A physics `level_set` (MOOSE's level_set module, `adapters/moose/levelset.py`): an
interface carried by a velocity, Olsson and Kreiss's conservative level set φ, a smoothed
step 1/(1 + e^(−d/ε)) from 0 outside to 1 inside, advected with SUPG
(`LevelSetAdvection`, `LevelSetTimeDerivativeSUPG`, `LevelSetAdvectionSUPG`,
`LevelSetProblem`) and reinitialised after each time step by Olsson, Kreiss and
Zahedi's equation in pseudo-time, a sub-application on the same mesh
(`LevelSetReinitializationMultiApp`, `reinit.i`: `LevelSetOlssonReinitialization`,
steps of ε/10, at most ten, `LevelSetOlssonTerminator` once a step changes φ by under
1e-4 in the nodal 2-norm). One way: the interface does not act on the flow.

- **The velocity is given or a flow's** (the maintainer's choice, 2026-12-11): typed as
  the physics' `velocity_x`, `_y`, `_z`, MOOSE parsed expressions of x, y, z and t in
  SI (a `ParsedVectorFunction` into a `LAGRANGE_VEC` auxiliary variable, worked out at
  each step's start for the whole step, so under Crank–Nicolson its t is taken half a
  step back: at the step's end it brought the vortex's disc back 9.4 µm short, dt v0),
  or a steady
  flow study's `velocity` through a transfer (role load), any solver's; cell values
  become nodal by the mean of the cells around each node (`solve.py` through
  `transfer.losses_to_nodes`). Both at once is refused.
- **Starting shape as bodies.** `initially_inside` on the bodies the phase starts in:
  Puzzle works out each node's signed distance to the faces between those bodies and
  the rest (nearest points on those triangles, a KD-tree of their centres) and writes
  the profile, so φ starts smooth about the drawn shape. `level_set_value` holds φ on a
  face (1 where the phase flows in). The starting bodies are kept out of MOOSE's mesh
  groups, so they never overlap a material's block.
- **Nodal values into MOOSE** through `points.csv` read by `PropertyReadFile` as
  Voronoi points (`PiecewiseConstantFromCSV`): exact at the nodes. Read by node id, rows
  landed on the wrong nodes, since libMesh renumbers what it reads. A Voronoi read keeps
  each row's coordinates among its properties (`nprop` counts them, column 0 is x); the
  search is linear, so a transferred velocity is read once, at the start.
- **Results** worked out by Puzzle: φ (`level_set`) at the nodes and, per output time,
  the volume where φ > ½ (each tetrahedron cut where its linear φ crosses),
  its centroid and the content ∫φ dV (`levelset.enclosed`); MOOSE's `LevelSetVolume`
  counts whole elements.
- **Refused** for now: steady steps, second-order meshes, other physics beside it (no
  two-phase flow with surface tension: the interface doesn't feed back), hexahedra.

**Measured** (2026-12-11, `test_level_set.py`, Crank–Nicolson, ε the mean edge length,
slabs one element thick): a disc of 0.4 mm moved 1 mm by a typed 1 mm/s, its centroid
within 0.166 µm of U t (0.3 % of an element), its volume within 0.07 % of the start;
Olsson's vortex (LeVeque's swirl, T 2 s, a disc of 0.15 mm, tetrahedra of 1/64 mm) back
within 5.8 µm, its shape 7.18 µm from the disc's per length of perimeter (the meshed
start 4.38 µm), volume −2.81 %, content to 1.1e-4; dye pushed down a 10 by 2 mm channel
by MOOSE's own steady laminar flow, transferred, its volume +0.68 % of V0 + U H w t and
its centreline front −2.3 % of Poiseuille's 1.5 U (the velocity there +0.29 %: the tip
rounds). Thirty minutes for the three.

### Cracks: XFEM set aside, a meshed crack on Code_Aster (2026-12-12)

XFEM was planned on MOOSE: planar cracks with straight fronts, and K and J along them.
Two ways of doing it were measured and set aside.

- **MOOSE's XFEM** cuts hexahedra only: its tetrahedra take no cut. Its 3D front snaps
  back to element faces, and its crack-tip enrichment would not run in 3D here.
- **Code_Aster's X-FEM** (`DEFI_FISS_XFEM`, `CALC_G_XFEM`) on a penny crack in tet4 read
  G +2.3 % at h = a/10 and +10.3 % at a/16: it moved away from Sneddon as the mesh was
  refined. On tet10 the static solve used 31,000 s of CPU and hit the time limit.

The maintainer's choice (2026-12-12): drop XFEM and try a crack meshed open on
Code_Aster. If that failed, the MOOSE plan would stand. It succeeded and is built.
Fronts move with the mesh, not with a level set, so a growing crack is remeshing work
for later.

- **The model.** `Component.cracks`: `Crack` (name, part, shape rectangle or ellipse,
  centre, normal, axis in its plane, length along the axis, width across, an optional
  `front_size`, by default the crack's area inside the part over its front's length,
  ÷ 10). `graph._own` drops an empty list, so other projects keep their hashes.
- **The mesh** (`mesh/cracks.py`), in four stages:
  1. `insert`: the face is placed and fragmented into its part's volumes, and the pieces
     outside are dropped, found by `isInside` of their centre of mass, since an
     embedded face has no volume adjacency.
  2. `find`, after naming:
     - the crack's faces are those whose points lie in its plane inside its outline;
     - an edge whose midpoint is on the body's surface opens, and the rest are fronts,
       chained end to end;
     - a front that closes, or turns more than 20° at a joint, is refused;
     - each front becomes a group `<part>/<crack>~front<k>`.
  3. `size_fields`: h at the front, growing from 6h.
  4. `split`, after meshing: Gmsh's Crack plugin, with `OpenBoundaryPhysicalGroup` for
     the opened edges, duplicates the lips' nodes. The surface faces and edges on the
     new nodes' side are renumbered to them, and the lips become `~lower` and `~upper`
     (upper on the side the normal points to). The nodes are then renumbered.
- **Code_Aster** (`adapters/code_aster/cracks.py`):
  - each front's node group;
  - `MODI_MAILLAGE NOEUD_QUART` moves its mid-side nodes to the quarter points;
  - after `MECA_STATIQUE`, `DEFI_FOND_FISS` with both lips, and `CALC_G` (G and K) on
    two rings, 2h–4h and 3h–6h;
  - every written face group takes its part's material (CALCUL_20 asked for one on the
    lips and loaded faces).
- **K from G.** CALC_G's K read 4–8 % high on the penny's curved front while its G held.
  POST_K1_K2_K3 read −1.2 % with scatter. So each point's K is scaled by √(G/G_IRWIN),
  which gives G back. On a straight front the scaling leaves K as it was.
- **Results:** the global field `crack_front` (crack, front, s, x, y, z, K_I, K_II,
  K_III, G, G_outer). Tools: MCP `crack_add` and `crack_results`; skill `cracks`; guide
  Cracks.
- **Refused:**
  - steps other than a linear static structural one: contact, plasticity, large
    deflection, pretension, initial stress, heat;
  - first-order meshes (2–4 % low on the edge crack);
  - hexahedra, Netgen, 2D models, revolved and faceted parts;
  - closed fronts and fronts with corners;
  - every other solver (`Capabilities.cracks`).
- **A clamped bottom was the error, not the plugin.** An eighth of a penny with a
  clamped face 8a below read G +7.5 %; on rollers the same mesh read −1.1 %.

**Measured** (2026-12-12, `tests/integration/test_cracks.py`, tet10, front a/10, mean
along the front):

| Benchmark | Reference | K_I | Other measures |
| --- | --- | --- | --- |
| Edge crack, a = 0.3 W | Tada | +0.477 % | G +0.96 %, outer ring 0.008 % |
| Inclined centre crack at 30° | width-corrected closed form | +0.31 % and +0.39 % | \|K_II\| −0.28 % and −0.42 %, opposite signs at the two ends |
| Half penny | Sneddon | −0.064 % | G −0.126 %, outer ring +0.023 %, K_II and K_III ≤ 1.1e-2 K_I |

The three run in about a minute (the penny 47 s). In scratch runs:

- the edge crack at a/20 read +0.11 %;
- tet4 read 2–4 % low;
- MUMPS with RENUM AUTO wanted 42 GB for 300k unknowns. Code_Aster's `ordering` setting
  METIS is the way round on a fine mesh; it isn't written by default, so defaults don't
  move other results.
