---
title: Cracks
section: guide
order: 98
keys: cracks
summary: A crack in a solid part, meshed open, and its stress intensity factors K_I, K_II, K_III and energy release rate G along the front, on Code_Aster.
adrs: 0111
---

A crack is a flat face in a solid part whose two sides, the lips, are free to part.
Puzzle meshes it open in the part's tetrahedra:

- the lips get their own nodes;
- the elements along the front (the crack's edge inside the part) are a tenth of its
  depth, out to six times that;
- the front's mid-side nodes move to the quarter points, which builds the stress's
  1/√r singularity into the elements.

Code_Aster then gives, at each node of the front:

- the energy release rate G, by its theta method;
- the stress intensity factors K_I (opening), K_II (sliding) and K_III (tearing).

## Making one

A crack is a rectangle or an ellipse: a centre, a normal, an axis in its plane, a length
along the axis and a width across it (an ellipse's two diameters). Whatever lies outside
the part is cut away. So:

- an **edge crack** through a plate is a rectangle centred on the face it starts from,
  twice as long as it is deep and wider than the plate;
- a **semi-elliptical surface crack** is an ellipse centred on the surface;
- an **embedded penny** is half an ellipse, its part cut by a symmetry plane through its
  centre, since a front closing on itself inside the part isn't written yet (see "How
  to model part of a symmetric whole" in [Components](help:guides/components)).

A rectangle inside the part on three sides has corners on its front and is refused:
make it an ellipse or let it run through.

**Model → Cracks → Add crack…** asks for all of it in one form, for the selected
component:

- the name and the part it lies in, and its shape;
- the centre as x, y, z in the length unit shown;
- the normal and the axis as three numbers each (directions: their length doesn't
  matter);
- the length and width, in the unit shown or with a unit typed ("0.5 in");
- the element size at the front, empty for a tenth of the crack's depth.

**Edit crack…** opens the same form filled in, and the crack keeps its place (its number
in the results). **Remove crack…** takes it away. Each is one change, undone by Undo.
The built-in agent does the same through MCP `crack_add`.

Each crack's lips (`<part>/<crack>~lower` and `~upper`, upper on the side its normal
points to) and fronts (`~front1`, `~front2`) appear as mesh groups.

## Solving

- Use a study on Code_Aster with one static (stationary) step, solid mechanics only.
- The mesh recipe needs element order 2; first-order tetrahedra read K 2 to 4 % low and
  are refused.
- Contact, plasticity, large deflection, bolts' pretension and initial stress beside a
  crack are refused, since the theta method here is linear elastic.
- Other solvers refuse a study with a crack rather than solve it closed.

## Results

**Results → Result tools → Crack results…** shows a run's fronts, one row each with
K_I, K_II, K_III and G (mean, then least to greatest) and G outer over G. Below, the
selected front's points are listed along it. Values are in the display units. With
several runs holding cracks, it asks which. The built-in agent reads the same through
MCP `crack_results`.

The run's global result `crack_front` has a row per front node with these columns:

| Column | What |
| --- | --- |
| `crack`, `front` | the crack's number (from 1, in the component's order) and its front's |
| `s`, `x`, `y`, `z` | the place along the front (curvilinear position) and in space, m |
| `K_I`, `K_II`, `K_III` | stress intensity factors, Pa·√m |
| `G` | energy release rate on the inner ring (2h to 4h), J/m² |
| `G_outer` | G on the outer ring (3h to 6h): within about 1 % of `G` when the mesh is fine enough |

K_II and K_III are in each front's own frame: e1 ahead of the front, e2 toward the upper
lip. The two ends of a centre crack therefore read opposite K_II. Where the front meets a
free face, K falls off (the corner singularity there is not the 1/√r one); quote the
middle or the mean.

Code_Aster's own K read 4 to 8 % high on curved fronts while its G held, so Puzzle
scales each point's K so that it gives G back:

$G = (1 - \nu^2)(K_I^2 + K_{II}^2)/E + (1 + \nu) K_{III}^2 / E$

On a straight front the scaling leaves K as it was.

## How close

Measured against closed forms, with the default front size: an edge crack's K_I
+0.48 % of Tada's; an inclined crack's K_I and K_II within 0.42 %; a half penny's K_I
−0.06 % of Sneddon's. See
[Structural statics](help:verification/structural) for the benchmarks.

A smaller front size (`front_size`) brings it closer.

## Not yet

- Crack growth and fatigue crack growth.
- Contact between the lips.
- Embedded cracks with closed fronts.
- 2D cracks.
- Thermal and nonlinear loading.
- Picking the crack in the view, and drawing it there before meshing.

MOOSE's XFEM and Code_Aster's X-FEM were measured and set aside (ADR 0111): MOOSE's
front snaps to element faces on hexahedra only, and Code_Aster's G did not converge as
the mesh was refined.
