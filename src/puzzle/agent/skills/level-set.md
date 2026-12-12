---
name: level-set
description: a level set on MOOSE: an interface (a droplet, a front, a free surface) carried by a typed velocity or a flow study's, its volume kept (ADR 0111)
adr: 0111
---
Read this when the user wants to follow where a material, phase or dye is carried by a
flow: a droplet moved and stretched by a known velocity field, a front pushed down a
channel by a solved flow, the volume a region holds as it moves. The interface does not
act on the flow (one way); for interfaces moving by their own energy use the phase field
(skill `phase-field`).

Puzzle solves Olsson and Kreiss's conservative level set on MOOSE's level_set module:
phi a smoothed step, 1 inside the tracked phase and 0 outside, ½ on the interface,
phi = 1/(1 + e^(−d/ε)) for the signed distance d and a thickness ε. It is advected
(SUPG-stabilised) and after each time step reinitialised in pseudo-time, which keeps the
profile's thickness and ∫phi dV.

## Steps

1. Geometry: the region the phase starts in as bodies of their own, sharing faces with
   the rest (bodies of one part, meshed together). A thin slab one element thick is a 2D
   model.
2. A material on every body (any: the level set reads no property).
3. The physics, in one edit: `{"op": "append", "path": "physics", "value": {"type":
   "level_set", "settings": {"velocity_x": "1e-3", "velocity_y": "0", "velocity_z":
   "0"}, "features": [{"type": "initially_inside", "selection": "Part/Drop"}]}}`.
   - `velocity_x`, `_y`, `_z`: text, MOOSE's parsed expressions of x, y, z (m) and t
     (s), in m/s; `sin`, `cos`, `^` for powers; write π as 3.141592653589793.
   - Or leave them "0" and transfer a flow study's velocity: a transfer with field
     `velocity`, role `load`, from a steady flow study (any solver; cell velocities
     become nodal by the mean of the cells around each node).
   - `interface_thickness` ε (m): 0 (default) takes the mesh's mean edge length.
4. Features: `initially_inside` on the bodies the phase starts in; `level_set_value`
   (`phi`, 1 by default) on faces where the phase flows in (0 where the other does).
   Faces left alone take what the velocity brings.
5. Mesh: first-order tetrahedra; the interface spans about 6 ε, so a feature needs
   several elements across it.
6. A study with solver `moose` and one `transient` step: `time_step`, `end_time`,
   `time_scheme` `crank_nicolson` (least smearing) or `backward_euler`. Keep the
   Courant number |v| dt / h under ½.
7. Results: `level_set` (phi) at the nodes; globals per output time `level_set_volume`
   (m³, where phi > ½, each tetrahedron cut where its phi crosses), `level_set_centroid`
   (x, y, z) and `level_set_content` (∫phi dV, m³).

## Mistakes

- A steady step, second-order meshes, a level set beside another physics, a typed
  velocity and a transferred one together, every body or none initially inside:
  refused.
- A velocity that doesn't keep volume (∇·v ≠ 0) changes the volume: that is the flow's,
  not the level set's.
- Too large a time step: the profile smears and the volume drifts.
