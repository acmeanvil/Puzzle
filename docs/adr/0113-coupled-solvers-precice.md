# 0113. Couple separate solvers in one run through preCICE

- Status: Proposed (2026-12-05); recorded for later, nothing to be built until the
  maintainer asks
- Date: 2026-12-05

## Context

Puzzle joins physics in three ways today:

- **Transfers** (ADR 0009): one study's result becomes another's input, one way, after
  the first has finished (a temperature field into a structural run, losses into heat).
  Nothing goes back, so a problem where each side changes the other (a hot gas heating a
  wall whose temperature sets the gas's heat flux; a flap bending in the flow that bends
  it) is solved only as far as one pass goes.
- **One solver's own couplings** (ADR 0111): MOOSE solves heat, structure, currents and
  contact with gap conductance as one system; CalculiX's coupled temperature-displacement
  and Elmer's or FEniCSx's Joule heating do the same within their reach. These are
  monolithic but stop at what one program solves: no MOOSE fluid in Puzzle, no structure
  in OpenFOAM or Code_Saturne.
- **Shoot-outs** (ADR 0011) run solvers side by side on one problem, never together.

So fluid with structure, either way (conjugate heat transfer, CHT; fluid–structure
interaction, FSI), is out of reach. Those are the commonest multiphysics questions after
thermal stress, and the fluid solvers (Code_Saturne, OpenFOAM) and the structural ones
(CalculiX, Code_Aster, FEniCSx, Elmer, MOOSE) are all already in Puzzle.

**preCICE** (checked 2026-12-05 from its documentation, adapter repositories and
packages; nothing run here yet) is the open coupling library for this:

- Partitioned coupling: each solver runs as its own program with its own mesh, linked to
  preCICE through an *adapter*; no central server. Participants exchange data on a
  coupling mesh (an interface, or since v3 a volume), mapped between non-matching meshes
  (nearest neighbour, nearest projection, radial basis functions; conservative for forces
  and heat flows, consistent for temperatures and displacements).
- Schemes: explicit (once per time window), or implicit, iterating each window until both
  sides agree, with quasi-Newton acceleration (IQN-ILS, IQN-IMVJ) or relaxation: strong
  coupling, partitioned rather than monolithic, converging to the coupled answer.
- Configured by one `precice-config.xml` (participants, meshes, data, mappings, the
  scheme, time windows, convergence measures) plus each adapter's own file.
- Licence LGPL-3.0-or-later, which preCICE states does not extend to the codes coupled:
  compatible with Puzzle's GPL.
- Packages: conda-forge `precice` and `pyprecice` (3.4.0) on linux-64 and osx-64; no
  win-64 build found, Windows by MSYS2 only.

Its adapters against Puzzle's solvers:

| Solver | preCICE adapter | State |
| --- | --- | --- |
| CalculiX | official (CHT, FSI) | a patched CalculiX build (`ccx_preCICE`), built beside the PARDISO one (ADR 0051) |
| OpenFOAM | official, the most used (CHT, FSI) | a function object compiled per OpenFOAM release: into `containers/openfoam` |
| FEniCSx | official, Python | a library `study.py` would call; Windows' FEniCSx has no PETSc |
| Code_Aster | official in name, written for v14, CHT only | flagged unmaintained by preCICE's tutorials; Puzzle runs 18, so a port |
| Elmer | third party | its own page asks for maintainers |
| MOOSE | none found | asked for on preCICE's forum; MOOSE couples its own physics (MultiApps) |
| Code_Saturne | none found | it has its own coupling library (PLE) |
| Palace, OpenCourant, PyNite | none | |

## Decision

Record preCICE as Puzzle's way to couple **separate solvers in one run**, beside
transfers (one way, after) and one solver's couplings (monolithic, within it). Nothing is
built now; when the maintainer starts it, this is the shape.

### 1. A coupled study

A new study kind, `coupled`: two (later more) *participants*, each a component, the
physics it solves and its solver, with that solver's own settings, mesh and steps as any
study's. It adds:

- **Interfaces**: a pair of selections, one per participant (faces; bodies for volume
  coupling), the way a contact names its sides.
- **Data across each interface**, named by what it means, from a fixed list per pairing:
  CHT temperature one way and heat flux (or the heat transfer coefficient and its sink
  temperature) the other; FSI forces one way and displacements the other. Puzzle chooses
  the mapping (conservative or consistent by the quantity) and the method (nearest
  projection by default; RBF when asked).
- **The scheme**: explicit or implicit (serial or parallel), time window, iterations, the
  convergence measure per quantity, quasi-Newton acceleration with its settings as
  expert settings (ADR 0023).
- Transient only at first: steady CHT is run as a pseudo-transient one, as preCICE's own
  steady cases are.

Puzzle writes each participant's input with its adapter as today, plus
`precice-config.xml` and the adapters' configuration files. The coupled study's run key
covers every participant and the coupling; results are stored per participant as runs of
their own, grouped under the coupled study as a sweep's points are (ADR 0018).

### 2. Running

The job runner (ADR 0067) starts the participants together and owns them as one job:
started, followed, stopped and failed together. preCICE meets its participants over
sockets in a shared folder, so containerised participants share a network and the
exchange folder. Progress (ADR 0054) follows each participant and adds preCICE's own:
time window, coupling iteration and each convergence measure's residual, from its
iteration and convergence logs. A window that runs out of iterations is the run's
problem, named, never a result.

### 3. Solvers, in order

1. **CalculiX and OpenFOAM**, both with official adapters: CHT, then FSI. CalculiX with
   the adapter is a build of its own; OpenFOAM's adapter goes into its image.
2. **FEniCSx** through its official adapter, which also gives a check of the coupling
   itself that depends on no fluid (the partitioned heat equation against its exact
   solution).
3. Only then, and each as a decision of its own: Code_Aster (porting the v14 adapter to
   18), Code_Saturne (an adapter written for it, or its own coupling library instead),
   Elmer (the third-party adapter), MOOSE (an adapter written as a MOOSE object). Each is
   real work outside Puzzle, which is why they wait.

Windows runs the participants in their containers, the route several solvers already
take there (ADR 0068).

### 4. Benchmarks before claims

Capabilities are claimed (a new `Capabilities.coupled` listing each solver's roles and
data) only when a benchmark passes, as everywhere else:

- The partitioned heat equation (FEniCSx with itself, then with CalculiX): exact.
- Conjugate heat transfer: preCICE's flow over a heated plate (OpenFOAM with CalculiX),
  against the published coupled result and against a single-solver conjugate run where
  one exists.
- FSI: preCICE's perpendicular flap, then Turek and Hron's FSI3 benchmark (displacement
  amplitude and frequency, lift and drag).
- Each against Puzzle's one-way transfer of the same problem, to show what coupling
  changes.

### 5. Within Puzzle's principles

- Intent-level first: the Advisor proposes a coupled study where a transfer goes one way
  between a fluid and a solid study on touching parts; New coupled study… asks the two
  components and what crosses, and fills the scheme with defaults. Experts keep every
  preCICE setting as expert settings.
- Reachable by agents: MCP tools to make and run one and read its convergence, a skill,
  a guide and a verification page (ADRs 0057, 0083).
- The schematic (ADR 0058) draws a coupling as a two-way wire between the participants,
  apart from transfers' one-way wires.

## Consequences

- Fluid with structure, both ways, becomes possible with solvers already in Puzzle, for
  the price of adapters that are mostly someone else's code.
- Coupled runs need two or more solvers at once: more memory and cores per run, and the
  job runner's queue must hold them as one.
- Puzzle takes on preCICE's versions and each adapter's: a CalculiX build of its own, an
  adapter compiled into the OpenFOAM image, and the adapters' lag behind their solvers
  (Code_Aster's is the warning).
- Partitioned coupling can fail to converge where a monolithic solve wouldn't (strong
  added-mass FSI): the progress view and problems must say so plainly, and the scheme's
  defaults must come from the benchmarks.
- No Windows-native preCICE: Windows depends on containers here.

## Alternatives considered

- **Transfers iterated by Puzzle** (run A, transfer, run B, transfer back, repeat):
  restarts every solver each pass, no sub-cycling or quasi-Newton acceleration, and
  steady-only in practice. A fallback for steady CHT at most.
- **MOOSE MultiApps**: couples MOOSE applications, which Puzzle's fluid solvers aren't.
- **Code_Saturne's own coupling (PLE) or Salome's coupler**: tied to EDF's codes; would
  reach Code_Saturne and Code_Aster only.
- **A monolithic multiphysics solver for fluid and structure** (MOOSE's Navier–Stokes
  module, deal.II, FEniCSx with both): a new solver to benchmark from scratch, while the
  fluid and structural solvers Puzzle trusts stay out; left to ADR 0111's later
  decisions.
- **Commercial couplers (MpCCI, Ansys System Coupling)**: closed and licensed, against
  Puzzle's open distribution.

## Sources

- preCICE, Overview of adapters, https://precice.org/adapters-overview.html
- preCICE, The preCICE distribution, https://precice.org/installation-distribution.html
- preCICE, Licence, https://precice.org/fundamentals-license
- preCICE, The code_aster adapter, https://precice.org/adapter-code_aster.html, and
  https://github.com/precice/code_aster-adapter; tutorials issue #448
- conda-forge `precice`, `pyprecice`; preCICE installation packages,
  https://precice.org/installation-packages
- Chourdakis et al., preCICE v2: a sustainable and user-friendly coupling library (2022),
  https://arxiv.org/abs/2109.14470
- preCICE forum, Adapter for MOOSE?, https://precice.discourse.group/t/adapter-for-moose/1296
- Turek and Hron, Proposal for numerical benchmarking of fluid–structure interaction
  between an elastic object and laminar incompressible flow (2006)
