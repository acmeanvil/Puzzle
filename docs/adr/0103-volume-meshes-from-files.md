# 0103. Volume meshes from files: mesh parts made elsewhere

- Status: Proposed
- Date: 2026-11-22

## Context

Every mesh in Puzzle comes from a recipe run by Gmsh or Netgen (0005, 0019) on Puzzle's own
geometry. Several cases need a volume mesh made elsewhere:
- **A design program that knows its geometry best.** Clay can produce a conforming
  tetrahedral or hexahedral mesh of an implicit part straight from its fields, without
  turning it into triangles and meshing again (0101, route A).
- **Voxel meshes** from fields (0109).
- **Meshes from other tools:** a customer's Abaqus or Nastran mesh, a mesh tuned by hand in
  Gmsh, a scan meshed elsewhere.

Puzzle's neutral `Mesh` (nodes, element blocks, groups; `puzzle.mesh`) already sits between
the mesher and the adapters, so a mesh read from a file can enter at the same point.

## Decision

1. **A mesh part.** A Geometry may have a `mesh_source`: a volume mesh file copied into the
   project, with its length unit. Its groups become its selections:
   - physical groups, element sets and node sets, by their names;
   - unnamed boundary faces, grouped by angle into `face-N` patches, as faceted imports are
     (0014).

   It isn't meshed again: a recipe on a component with mesh parts meshes the other parts and
   uses the mesh part as it is.

2. **Formats:**
   - Gmsh `.msh` (v4, through Gmsh);
   - VTU;
   - MED;
   - Abaqus/CalculiX `.inp`;
   - Exodus II;
   - Nastran BDF.

   The non-Gmsh formats are read with meshio (already Puzzle's `mesh` extra). Element
   types map to Puzzle's: tetrahedra, hexahedra, wedges and pyramids, linear or quadratic,
   with node orders converted. Others (polyhedra, elements of mixed dimension beyond
   shells and beams) are refused by name.

3. **Checked on import:**
   - the mesh-quality check (0019): shape, scaled Jacobian and inverted elements, refused
     below the floor;
   - free faces inside the volume (cracks between elements that should share nodes),
     reported;
   - the size against the unit (0044's "check its length unit" warning).

4. **With other parts:** a mesh part is tied to meshed parts nonconformally (0005: CalculiX
   `*TIE`, Elmer mortar), or shares nodes when the file already contains both. Contact search
   (0039) works on its boundary faces.

5. **What works on it:**
   - features, materials, studies and every solver, as on any mesh;
   - mesh morphing (0065);
   - imported fields and transfers (0044, 0009).

   Not available: order raising and refinement (the recipe's work), and mesh convergence
   (0066), unless the file is a generator's (0102) that can build at several sizes.

6. **Twins:**
   - `puzzle import-mesh PROJECT FILE [--unit mm]`;
   - MCP `mesh_import` (a proposal at "propose");
   - the outline's "mesh part (N elements, from file)";
   - skill updates in `meshing`.

7. **Tests:**
   - the cantilever meshed by a Gmsh script outside Puzzle, imported as `.msh`, VTU and
     `.inp`, giving the tip deflection of Puzzle's own mesh of the same elements to
     solver precision;
   - a hexahedral bar against its closed form;
   - an inverted element refused;
   - a mesh in millimetres flagged when read as metres;
   - a mesh part tied to a meshed plate against the same assembly meshed as one.

## Consequences

- Clay and other tools can hand Puzzle meshes it couldn't make itself, including voxel and
  hexahedral meshes of implicit parts.
- Without geometry, a mesh part has no exact measurements (0042) and no geometric
  signatures beyond its patches, so selections on it are by group name or by patch.
- A wrong mesh from outside is the user's to fix. The import checks make it visible, not
  correct.

## Alternatives considered

- **Re-meshing every outside mesh from its surface:** loses hexahedra and the design
  program's conforming meshes.
- **Mesh-only components** (no geometry object at all): simpler, but every view, selection
  and tree path assumes a geometry. A mesh part is a Geometry without B-rep.

## Review questions

1. Which formats first? (Proposed: `.msh` and VTU, then `.inp`, MED, Exodus and BDF.)
2. Should mesh parts allow refinement by MMG (0066) on their own, without a recipe?
