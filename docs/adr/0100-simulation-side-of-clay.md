# 0100. Puzzle is the simulation side of Clay

- Status: Proposed
- Date: 2026-11-22

## Context

**Clay** is a planned open-source CAD program by the same maintainer: AI-assisted, mixing
explicit geometry (B-rep: exact faces for bolt holes, mating and sealing faces) with implicit
geometry (fields: lattices, gyroids, graded walls, cooling channels, smooth blends). Its
research notes are in the Clay repository (`docs/research/implicit-modeling-landscape.md`
and `docs/research/puzzle-simulation-foundation.md`). Clay will not have its own solvers.
Its simulation is to be Puzzle.

Puzzle already has most of what that needs:
- one model on many solvers (0006, 0012);
- OCCT geometry with persistent names (0004, 0014);
- faceted import and booleans (0014, 0065);
- meshing (0005, 0019, 0066);
- loads and properties as fields, including graded E and k and shell thickness (0044);
- orthotropic elasticity on CalculiX and Code_Aster (0020);
- periodic symmetry (0081);
- beams and frames (0027, 0055, 0079);
- optimisation, including Bayesian and robust design (0063);
- mesh morphing (0065);
- exports of point clouds and deformed shapes (0043);
- the command layer and MCP server (0015).

What it lacks for implicit geometry:
- **Lattices.** A lattice part can have 10⁵–10⁷ cells or struts, too many to mesh one by one
  beyond small parts.
- **Homogenisation.** Nothing turns a lattice cell into an equivalent material, and graded
  materials are isotropic scalars only.
- **Volume meshes made elsewhere.** A mesh comes only from Puzzle's own recipes.
- **Beam lattices.** Puzzle has no reader for 3MF's beam-lattice extension.
- **A connection to a design program.** A changed design means a manual re-import, and
  Puzzle's parameters and optimiser can't drive it.
- **Results as design input.** Results can't go back to a design program as the fields that
  drive it (nTop's "field-driven design").

The freeze on new ADRs after 0085 (0072) was lifted on 2026-11-22, once the design review
(0090) was complete. This record opens the 0100 series: Puzzle's part in getting Clay off
the ground. Future work asked for during the review stays in 0091.

## Decision

1. **Puzzle is Clay's simulation backend; the two stay separate programs.** They meet over
   files (a design package, 0101), the command line, and MCP. They are never linked or
   imported into each other:
   - Clay is planned in Rust, Puzzle is Python;
   - their releases stay independent;
   - a crash in one doesn't take down the other.

   Both are GPL-3.0-or-later (Clay's license is still open, leaning that way), so the
   boundary is a design choice, not a licensing need.

2. **Everything is generic; Clay is the first user, not the only one.** Each addition stands
   on its own:
   - a design package any tool can write;
   - generators that may be any program, a CadQuery script included;
   - volume meshes from any mesher;
   - lattice materials for parts from nTop or Netfabb;
   - beam lattices from any 3MF.

   Nothing is named after Clay in Puzzle's model.

3. **Four ways to simulate implicit geometry**, chosen by feature size against part size:

   | Route | What | ADRs |
   |---|---|---|
   | A. The real geometry | the implicit part as a closed triangle mesh, or a volume mesh made by the design program | 0101, 0103 |
   | B. Homogenised lattice | a lattice region as an effective, graded, possibly orthotropic material; its laws computed on unit cells; critical cells checked as submodels | 0104, 0105, 0106 |
   | C. Beam lattice | struts as beam elements | 0107 |
   | D. No fitted mesh | voxel meshes now, immersed methods researched | 0109 |

4. **Two design loops:**
   - **the parameter loop:** Puzzle's parameters, sweeps and optimisation (0018, 0063)
     drive a design program's parameters through generators (0102);
   - **the field loop:** results go back as design fields (stress, strain energy,
     temperature) that drive lattice density or wall thickness, iterated to convergence
     (0108).

5. **Agents work across both programs** (0110). One agent uses Clay's MCP tools and Puzzle's;
   Puzzle's autonomy levels, budgets and proposals govern its side.

6. **Verification first.** As with every capability (CLAUDE.md), each route is benchmarked
   before it is claimed:
   - closed forms where they exist;
   - the routes checked against each other on the same part (a gyroid block by A, B and
     D; a strut lattice by A and C);
   - bounds where nothing closed exists (Voigt/Reuss, Hashin–Shtrikman).

7. **Order of work:**
   1. 0101 (package), 0102 (generators), 0103 (volume meshes): route A and the parameter
      loop.
   2. 0104 (lattice materials), 0105 (unit-cell studies): route B.
   3. 0106 (submodels), 0107 (beam lattices), 0108 (design fields): checks, route C and the
      field loop.
   4. 0109 (voxels, immersed research).

   0110 grows with each: every ADR above ships its MCP tools and skill (0057).

8. **Not in this series:**
   - topology optimisation with adjoint sensitivities (0063 leaves it out; no adapter gives
     sensitivities). The design review lists it as a gap (0090, "topology optimisation with
     smoothed geometry out"); it would be its own record, and its output could reach Clay as
     a density field (0108);
   - making implicit shapes inside Puzzle: that is Clay's job, and Puzzle's geometry stays
     B-rep and faceted;
   - GPU solving (0052).

## Consequences

- Clay can start simulating parts as soon as 0101 and 0102 exist, through route A and
  Puzzle's existing studies.
- Lattice parts of real size need route B. That is the largest piece of work here (0104,
  0105) and the one that needs the most verification.
- Generic interfaces mean Puzzle also gains lattice and mesh import for parts from
  commercial tools.
- The design package becomes a contract between two programs. It needs a schema with a
  version and tests on both sides (0101).

## Alternatives considered

- **Simulation inside Clay** (MFEM or a new solver layer): duplicates Puzzle's solvers,
  meshing, results and optimisation; years of work already done here.
- **Clay importing Puzzle as a library:** couples Rust to Python and the two release
  cycles; files and MCP are enough.
- **Lattices only as real geometry (route A):** simplest, but impractical beyond small parts.

## Review questions

1. The order in item 7: is route B (lattice materials) more urgent than the parameter loop?
2. Generic naming: are "design package" and "generator" the right words in the GUI?
3. Should Clay's design files live inside a Puzzle project (a `designs/` folder), so versions
   and archives (0059, 0061) cover both, or beside it?
