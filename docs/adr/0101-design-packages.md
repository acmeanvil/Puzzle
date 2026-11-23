# 0101. Design packages: geometry, names and fields from a design program in one import

- Status: Proposed
- Date: 2026-11-22

## Context

A design program (Clay first, 0100) produces more than one file for a part:
- exact explicit geometry (STEP);
- the names of the faces that loads and supports go on;
- implicit regions as triangle meshes (3MF), sometimes a volume mesh;
- fields describing them (a lattice's relative density, a wall's thickness, a cell size);
- the parameters it was built with.

Today each would be a separate import:
- a STEP or 3MF geometry (0014);
- an imported field (0044), placed by hand;
- face names lost, because Gmsh numbers imported faces `face-N` in file order (0004).

Re-importing after a design change loses the selections unless the geometric signatures still
match.

## Decision

1. **A design package is a folder with a manifest, `design.json`**, and the files it names.
   It has a published JSON schema, `docs/schemas/design-package.schema.json`, versioned
   (`"format": 1`). Puzzle reads every version it knows and refuses a newer one by name.
   The manifest holds:
   - **units:** the length unit of every file, stated once;
   - **provenance:** the program, its version, the design's own hash, the time;
   - **parameters:** the values the design was built with (name, value, unit), for the
     record and for generators (0102);
   - **parts**, each with a name and a kind:
     - `explicit`: a STEP file and a face-names file;
     - `implicit`: a closed triangle mesh (3MF), optionally a volume mesh (0103), a beam
       lattice (0107) or a voxel grid (0109), and its lattice description when it is one
       (cell type, cell size, orientation; 0104);
     - `combined`: one closed mesh of the whole part with explicit and implicit fused, for
       route A when they shouldn't be tied apart;
   - **interfaces:** which explicit faces an implicit part is joined to (the faces of a
     bracket's bolt-hole bosses that a lattice fills against);
   - **fields:** files of values (CSV or VTU) with each column's role and unit, in
     `ImportedField`'s terms (0044), and which part they describe.

2. **Face names travel with signatures.** `names.json` lists, for each named face of an
   explicit part: the name (`bolt-hole-1`, `mount/top`), and the signature Puzzle already
   uses (0004): kind, area, centre, normal, bounding box. On import, each name is matched to
   the face with that signature and becomes a selection. A name that matches no face, or
   two, is reported (code `name_unmatched`), never guessed. Regions of implicit parts are
   named whole (`lattice-core`).

3. **One import, one command.** `Project → Import design package…`, `puzzle import-design
   PROJECT PATH`, and MCP `design_import` create in one batch (one undo):
   - a Geometry per part;
   - selections from the names;
   - an ImportedField per field, placed with the design's units;
   - for interfaces, bonded contacts: conformal where the faces share nodes after fragmenting
     (0005), else tied.

   The package is copied into the project (`designs/<name>/`) with its hash, as imported
   fields are (0044).

4. **Re-import updates in place.** A package with the same design name replaces the files,
   keeps every object's id, and re-finds selections by name, then by signature. Studies that
   used the old files go out of date through their hashes (0033). Selections that can't be
   found are reported for repair (0014's bulk reattachment), not dropped.

5. **Writing packages.** Puzzle writes the format too: exports (0043) and design fields
   (0108) go out as packages. That makes round trips testable inside Puzzle alone.

6. **Twins:** the CLI and MCP above; `puzzle design-check PATH` validates a package against
   the schema and reports what would be created; the outline lists each imported design and
   its parts; skill `design-packages`.

7. **Tests:**
   - a box written by Puzzle with named faces, imported, each name on the right face;
   - the same box with its faces reordered in the STEP file: names still right;
   - a renamed or ambiguous face reported;
   - a field placed in millimetres;
   - a re-import keeping every selection and staling the study;
   - a combined part meshed and solved as a 3MF import is today;
   - an explicit bracket with an implicit core tied at its interface, against the same part
     meshed as one body.

## Consequences

- Any design program can hand Puzzle a whole part with its names. Clay is the first;
  scripts and other tools can write the same manifest.
- The schema is a contract with another program, so it changes only by version, and Clay's
  tests check its output against Puzzle's schema.
- Signatures are only as good as the geometry's precision. Faces that are symmetric copies
  (four identical bolt holes) differ only by centre, which is enough, but a design that moves
  them will rename them; the report says so.

## Alternatives considered

- **Names inside the STEP file** (AP242 can carry names on faces): readers differ, and Gmsh's
  import doesn't keep them; a side file is simple and testable.
- **Separate imports for each file:** what exists; loses names and the link between parts and
  fields.
- **A zip file instead of a folder:** easier to send, harder to inspect and diff; a zip may be
  accepted later as the same folder packed.

## Review questions

1. Should the schema live in Puzzle (the reader) or in a small shared repository both
   programs pin?
2. Interfaces: bonded contacts by default, or fragmenting the explicit and implicit parts into
   one body when the implicit side is a mesh?
