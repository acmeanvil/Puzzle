# 0107. Beam lattices: strut lattices read from 3MF as beam elements

- Status: Proposed
- Date: 2026-11-22

## Context

Strut lattices (BCC, octet, cubic, Voronoi foams) are thousands to millions of slender
struts. Meshing each strut as a solid (route A) needs several elements across every strut.
Homogenising (route B) loses individual struts, which matter near loads, supports and skins.
A third way is to model each strut as a beam: two or three elements per strut, so 10⁵ struts
are a few hundred thousand beam elements. That is well within CalculiX and Code_Aster.

3MF's **beam-lattice extension** describes exactly this:
- vertices;
- beams between them, with a radius at each end and end caps;
- named beam sets.

Clay (0100), nTop, Netfabb and Materialise tools can write it.

Puzzle has:
- beams with circular sections on CalculiX (B32: B31 refuses round sections, 0027) and Code_Aster
  (POU_D_T, order 1);
- frames and member results (0079);
- section drawing (0055);
- buckling (0028);
- the knowledge of what fails when beams join solids (0027).

## Decision

1. **Read beam lattices.** A 3MF with the beam-lattice extension (or a design package's
   beam-lattice part, 0101) becomes a line-body geometry:
   - every beam a member between its vertices;
   - vertices merged within a tolerance;
   - beam sets as selections (named member groups);
   - free vertices on the lattice's boundary as a point selection (`lattice/boundary`) for
     ties and supports.

   A 3MF's triangle mesh, if present, is read as its own faceted part (the skins).

2. **Sections from radii.** Each beam gets a circular section:
   - its own radius when both ends match;
   - when they differ (tapered), either two elements with the end radii, or one element with
     the radius of equal area at the middle, chosen per import (`taper`: `split` or
     `mean`).

   Sections are grouped by radius within a tolerance, so a graded lattice doesn't make one
   section per beam.

3. **Nodes are stiffer than struts.** Where struts meet, material overlaps, and a beam model
   is too flexible there. Option `node_rigid_length`: the end of each beam within a multiple
   of its radius of a node is made rigid (a short stiff element or end offset, per solver).
   It defaults to off. The calibration against route A (item 7) gives a recommended value
   per cell type, recorded in the skill.

4. **Joining skins and solids.** A lattice ending at a skin (a shell) or a solid part is tied
   at its boundary vertices:
   - to shells by node-to-surface ties;
   - to solids by distributing couplings.

   0027's findings apply: CalculiX allows no beam node in a rigid MPC, so it uses
   `*DISTRIBUTING COUPLING` with the rotations noted, and the record's benchmarks decide
   what is offered.

5. **Results and checks:**
   - member forces and stresses (0079's member results);
   - each strut's axial stress against the base material's yield;
   - an **Euler buckling check per strut** (pinned-pinned, length between nodes, as a
     ratio), with the buckling study (0028) for the lattice as a whole when asked;
   - the lattice's mass from its struts (overlaps at nodes subtracted approximately, said
     so).

6. **Scale:** beams are written in blocks per section. A lattice of 10⁵ struts is checked on
   CalculiX and Code_Aster for time and memory, and the numbers recorded here when built.

7. **Tests:**
   - a single strut against Euler-Bernoulli and Timoshenko closed forms;
   - a regular BCC block in compression against the same block meshed as solids (route A),
     with and without `node_rigid_length`, at three strut radii: the calibration;
   - a tapered strut, split and mean, against its integral;
   - a lattice tied to a plate skin against the same assembly in solids;
   - per-strut buckling against Euler.

8. **Twins:**
   - `puzzle import-lattice PROJECT FILE [--taper split|mean] [--merge TOL]`;
   - MCP `lattice_import`;
   - the outline's "Beam lattice: 48 210 struts, 7 sections";
   - skill `lattices` (route C section).

## Consequences

- Strut lattices get a model between real geometry and homogenisation that keeps each
  strut's force, which is the right one near loads and skins.
- Beam models of lattices are known to need node corrections. The calibration is part of
  this record, not an afterthought.
- Elmer and FEniCSx have no beams (0027), so beam lattices are CalculiX, Code_Aster and,
  for linear statics, PyNite (0079).

## Alternatives considered

- **Route A for strut lattices:** exact, but several elements across every strut; small
  parts only.
- **Route B only:** loses struts near loads and boundaries.
- **Reading beam lattices as a triangle mesh** (3MF readers that expand beams): turns a
  compact description into a huge surface; loses radii and names.

## Review questions

1. Should PyNite (frames, 0079) take large lattices in linear statics, as a fast first
   answer, or only CalculiX and Code_Aster?
2. Is per-strut buckling enough, or is lattice-wide buckling (0028) on large lattices a
   requirement?
