# 0111. Add MOOSE for coupled multiphysics and Palace for full-wave electromagnetics

- Status: Proposed (written at the maintainer's request, 2026-12-03; nothing built,
  nothing measured yet: step 0 below comes first)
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
  each; `progress.diagnose` for a diverged coupled solve.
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

- **Couplings**: Model → Physics → Couplings… and a Couplings folder under the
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
