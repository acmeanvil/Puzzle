---
name: cracks
description: putting a crack in a solid part and reading its stress intensity factors (K_I, K_II, K_III) and energy release rate G along the front, on Code_Aster
adr: 0111
---
Read this when the user asks about a crack, a flaw, a stress intensity factor (K, K_I,
K_IC), an energy release rate (G, J integral), fracture mechanics, a fitness-for-service
check of a flaw, or whether a crack will grow.

## What Puzzle does

A crack is a flat face in a solid part, meshed open: its two lips get their own nodes,
the elements at its front are a tenth of the crack's depth (area inside the part over
the front's length) out to six times that, and the front's mid-side nodes move to the
quarter points, which gives the 1/√r singularity. Code_Aster reads G and K_I, K_II,
K_III at each front node by its theta method on two rings (2h to 4h and 3h to 6h, h the
front's element length). Its K is scaled so that it gives its G back (its own K read
4-8 % high on curved fronts while G held).

Measured (`tests/integration/test_cracks.py`, the default front size):
- an edge crack (a = 0.3 W) gave K_I +0.48 % of Tada's;
- an inclined centre crack at 30° gave K_I within 0.4 % and K_II within 0.42 %;
- a half penny gave K_I −0.06 % and G −0.13 % of Sneddon's.

The outer ring's G matched the inner's to 0.03 %.

## Limits (refused, with a reason)

- Code_Aster only; another solver's study with a crack is refused.
- A linear static structural step on second-order tetrahedra (element order 2). Contact,
  plasticity, large deflection, bolts' pretension and initial stress beside a crack are
  refused.
- Gmsh only; no hexahedra; no 2D model (a 2D crack would be an edge); no faceted or
  revolved-bolt parts.
- The front must not close inside the part: an embedded penny or elliptical crack is
  refused. Model half of it and cut it with a symmetry plane, so the front ends on that
  face.
- A rectangle inside the part on three sides has corners on its front and is refused.
  Use an ellipse (a semi-elliptical surface crack is an ellipse centred on the surface),
  or let the rectangle run through the thickness.
- The crack is static: no growth, no fatigue crack growth, no contact between the lips
  (they may overlap in compression; check K_I > 0).

## Steps

1. `get_object(name="<component>")` gives the part's name. `geometry_measure` gives the
   faces' positions.
2. `crack_add(component, part, name, shape, centre, normal, axis, length_m, width_m)`
   puts the crack in the part, in metres.
   - `shape` is 'rectangle' or 'ellipse'. `length_m` lies along `axis` and `width_m`
     across it; for an ellipse these are its diameters.
   - The crack face is cut by the part, so the parts outside are dropped.
     - Edge crack of depth a through a plate of thickness B, from the face x = 0:
       `shape='rectangle'`, `centre=[0, y, B/2]`, `axis=[1, 0, 0]`,
       `length_m=2*a`, `width_m=2*B` (it runs past both faces).
     - Semi-elliptical surface crack, depth a and surface length 2c, on the face
       z = 0: `shape='ellipse'`, `centre` on that face, `axis` along the surface,
       `length_m=2*c`, `width_m=2*a`, `normal` across the crack's plane.
   - `front_size_m` overrides the front's element size. Smaller is closer to the
     exact answer: a/20 halved the edge crack's error in scratch runs.
   - Use `rationale`. A second call with the same `name` replaces the crack, and
     `remove=True` takes it away.
3. Set the mesh recipe's element order to 2 (an `edit` on the recipe). Set the study's
   solver to `code_aster` and give it one `stationary` step.
4. Add the supports and loads as usual, then run the study.
5. `crack_results(study)` gives each front's K_I, K_II, K_III (Pa·√m) and G (J/m²), each
   as mean, min and max; `points=True` adds them along the front, with `s` in metres.
   - Check that G_outer is within about 1 % of G (path independence). If it isn't, the
     front's elements are too coarse or a load or support is too close to the front.
   - K_II and K_III are in each front's own frame: e1 ahead of the front, e2 toward the
     upper lip, which is the side the crack's normal points to. The two ends of a
     centre crack therefore read opposite K_II.
6. To compare against a toughness, use K_I (or G). For mixed mode, use
   G = (1 − ν²)(K_I² + K_II²)/E + (1 + ν)K_III²/E. Say which criterion you used.

## In the window

A user can do the same without you: Model → Cracks → Add crack…, Edit crack… or Remove
crack… (one form each, lengths in the unit shown), and Results → Result tools → Crack
results… for each front's K and G. Point them there when they'd rather type it in
themselves.

## Units

K is in Pa·√m: divide by 1e6 for MPa·√m, and multiply by 0.910 for ksi·√in. G is in J/m².
Lengths are in metres.

## Mistakes to avoid

- A crack centred inside the part with an ellipse shape: its front closes, and the crack
  is refused. Cut it by a symmetry plane, or move it to a face.
- Holding the face the crack lies in, or a face it opens on, in every direction. Use
  rollers, as on the benchmarks; a clamped face near the crack read G 7.5 % off.
- First-order elements (refused: they read 2-4 % low).
- Reading the result at the free surfaces: K drops where the front meets a free face
  (the 3D corner singularity). Quote the mean, or the middle of the front.
