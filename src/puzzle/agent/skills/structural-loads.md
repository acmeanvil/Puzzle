---
name: structural-loads
description: supports and loads on a structure: fixed, displacement, force, pressure, remote loads, springs, gravity and spin, pretension, local axes, loads in some steps or over time
adr: 0037
---
Read this before adding or changing a support or load in a solid-mechanics physics.
Features live in `physics.<i>.features` of the component. Each has a `type`, a
`selection` ("Part/Selection", or a component selection's bare name) and `values`
(quantities: `{"value": 5, "unit": "kN"}`; any unit of the right kind). Give only the
values you mean: a missing displacement component stays free.

## The features (value names, default units)

| type | on | values | solvers |
| --- | --- | --- | --- |
| `fixed` | faces | none | all four |
| `displacement` | faces | x, y, z (mm); leave out free ones | all four |
| `force` | faces | x, y, z (N): the total over the face | all four |
| `pressure` | faces | p (MPa), positive pushes into the face | all four |
| `traction` | faces | tx, ty, tz (Pa) | all four |
| `remote_force` | faces | Fx, Fy, Fz (N), Mx, My, Mz (N*m); px, py, pz the point (default the centroid) | all four |
| `remote_force_rigid` | faces | as above, the face kept rigid | CalculiX, Code_Aster |
| `remote_displacement` | faces | ux, uy, uz (mm), rx, ry, rz (deg); rigid face | all four |
| `elastic_support` | faces | kn, kt (N/mm^3): stiffness per area | CalculiX, Code_Aster, Elmer, FEniCSx |
| `compression_only_support` | faces | kn (N/mm^3); may lift off (nonlinear) | CalculiX, Code_Aster |
| `bolt_pretension` | a section face in a solid bolt | F (kN) | CalculiX, Code_Aster |
| `bolt_adjustment` | the same | d (mm), a shortening | CalculiX, Code_Aster |
| `gravity` | bodies | gx, gy, gz (m/s^2), default gz −9.81 | all four, MOOSE |
| `acceleration` | bodies | ax, ay, az (m/s^2): the inertia −a | all four, MOOSE |
| `rotation` | bodies | omega (rpm), x0, y0, z0 (mm) a point on the axis, nx, ny, nz | all four, MOOSE |
| `body_force` | bodies | fx, fy, fz (N/m^3) | all four |
| `body_temperature` | bodies | T (degC): thermal strain | all four |
| `initial_stress` | bodies | sxx … szx (MPa) | CalculiX, Code_Aster |

`check_study` gives the real answer for one study and solver; `capabilities(solver)`
lists the feature types it takes.

## Steps

1. `outline` with `ids: true`, then `get_object(component)`: the physics' index and its
   features, the part and selection names.
2. A face or body selection that doesn't exist yet: an `edit` of the geometry appending
   to `selections` (`{"name": "Top", "entity": "face", "members": ["Plate/+z"]}`) in the
   same batch.
3. Add the feature (one `submit`):
   `{"command": "edit", "object": "<component>", "ops": [{"op": "append", "path":
   "physics.0.features", "value": {"type": "pressure", "selection": "Plate/Top",
   "values": {"p": {"value": 2, "unit": "MPa"}}}}]}`.
   Change a value: `{"op": "set", "path": "physics.0.features.2.values.p", "value":
   {"value": 3, "unit": "MPa"}}`.
4. **Local axes**: create a coordinate system (skill `coordinate-systems`) and set the
   feature's `axes` to its id. Then x, y, z mean the system's x, y, z, or r, θ, z for
   a cylindrical one. Taken by: `force` and `displacement` (Cartesian, everywhere),
   `displacement` cylindrical (all four with all three components; only some
   components: CalculiX only), `gravity`, `acceleration` and `rotation` (a rotation in a
   system turns about its z through its origin).
5. **Some steps only**: `"steps": [2, 3]` applies a feature in those solve steps (1 is
   the first); empty means every step. A pretension acts in its first step and is held
   at its length after. Each section's state in every step comes from one rule
   (`adapters.common.pretension_states`, ADR 0090): closed (the bolt whole, as if it had
   no pretension) before its first static step or with none, driven in it, locked in
   every step after, modal, buckling, harmonic and transient alike; a preload is never
   a harmonic or a dynamic load, so a transient with no static step before it is
   refused. A modal step with a pretension and no static step gives the bolt's own
   modes. A study that tightens bolts and loads in its first static step
   gets a preload step in front by itself (`preload_step` "auto", on CalculiX and
   Code_Aster): the bolts tightened with the supports only, results labelled Preload,
   then the loads with each bolt locked. "never" tightens with the loads; "always" on
   any solver. Set it with `{"command": "edit", "object": "<study>", "ops": [{"op":
   "set", "path": "preload_step", "value": "never"}]}`.
6. **Over time**: `"amplitude": "<amplitude id>"` makes `force` or `pressure` follow a
   time table in transient steps (skill `dynamics`).
7. Run with `submit(command={"command": "run_study", "study": "<name>"})`. Check
   reactions with `result_total(study, "reaction_force", "<Part/Support>")`.

Bolts as beams between holes, with sizes and preloads: skill `bolts`.

## Mistakes to avoid

- A value name the feature's type doesn't take (gravity's `z` for `gz`, a force's
  `Fy` for `y`) is refused with `unknown_value`, and the error lists the names it
  takes (`details.names`): use one of those. This holds for every physics' features.
- No `fixed`, `displacement`, `remote_displacement`, elastic or compression-only support
  and no grounded bolt: a static or transient study is `unconstrained` and refused.
- Body loads need a density in every material (`incomplete_material`). On Elmer,
  FEniCSx and MOOSE put them on a material's body selection. MOOSE's rotation acts on
  the undeformed positions, also under large deflection.
- `force` is the total on the face, not per node or per area; use `traction` or
  `pressure` for per area.
- A pretension needs a section face: the geometry's `split` step makes one
  (`<split>/section`). Keep the section clear of other parts. Elmer and FEniCSx refuse
  it. Code_Aster runs a study's static steps as one chained result when it tightens
  bolts (so the lock carries), and refuses a pretension with other kinds of steps;
  its modal and harmonic steps run the section closed (uncut).
- A temperature load (a transfer's or a body temperature) works with preloaded bolts
  on CalculiX and Code_Aster (`Capabilities.thermal_bolts`, ADR 0090 package 6): a beam
  bolt grows by alpha (T - T_ref) L, T linear between its end faces' mean temperatures
  (a beam bolt takes the temperature of the faces it bears on: an imported field can't
  name it, so for a bolt hotter than its joint model the bolt as a part); pretension
  twins take their node's temperature; the locked preload stays locked. Still refused
  (`unsupported`): rigid ends and `formulation="solid"` (rigid spiders don't grow:
  +13.6 % of the preload in a joint of one material), tapped thread ends, threaded
  contacts and line welds (ADR 0091).
- A body temperature with `steps` applies in those steps only; the others are at the
  reference temperature. Heat after the preload: put the body temperature in the
  steps after it (or let the preload step go in front: loads, the heat among them,
  move after it). A transfer applies in every step.
- Don't fight a hard preloaded contact solve by ramping the pretension with the loads:
  the preload step is the fix (a joint tightened and loaded at once chattered and timed
  out on CalculiX). Read the bolt forces at the Preload step against their preload,
  and at the last step for the service load's share.
- A compression-only support makes the step nonlinear (CalculiX adds NLGEOM). Its
  foundation is on the outside of the solid each face bounds (a bore's support pushes
  the bore's wall outward from the hole); on a sheet, on the side away from the model's
  centre. Elastic and compression-only springs act along fixed directions, so a load in
  an earlier step never stiffens a later modal step.
- A `displacement` that names no component holds nothing and is refused (`invalid`):
  give x, y or z, or use `fixed`.
- Selections whose names differ only in case or punctuation ("Top face", "top_face")
  are one set on CalculiX and are refused there (`invalid`); so is a selection named
  `All`. Rename one.
- A pressure, flux or support on a face inside a part (two bodies sharing nodes) goes
  on the body the selection's part names; where that leaves it in doubt it is refused
  (`ambiguous`): select the face on one body.
- Held values (`fixed`, `displacement`, `temperature`) may go on an edge or a point
  selection on CalculiX, Code_Aster and FEniCSx (their nodes take them; Elmer refuses
  them). Loads spread over a face (`pressure`, `traction`, `heat_flux`, `convection`,
  an `elastic_support` along an edge) are refused there with `unsupported`: put them
  on a face (a 2D model's edge). A `force` may go on a point on CalculiX and
  Code_Aster (and on an edge on CalculiX).
- Local `axes` are taken only for: `displacement` in Cartesian or cylindrical axes
  (some components only, e.g. just a radial one: CalculiX only), `force` in
  Cartesian axes, `gravity` and `acceleration` in Cartesian axes, `rotation` in
  Cartesian or cylindrical axes. Anything else is refused ("does not take ... axes
  yet"): spherical axes, a cylindrical force, pressure or remote loads with axes.
- On CalculiX a cylindrical (or some-components) displacement turns its nodes' axes,
  so a `displacement`, `force`, `remote_force` or `remote_displacement` without axes
  on a selection sharing a node with it is refused (`unsupported`).
- 2D models refuse remote loads and pretension (skill `planar-models`).
