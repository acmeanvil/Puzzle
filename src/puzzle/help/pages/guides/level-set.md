---
title: Level set
section: guide
order: 99
keys: physics:level_set
summary: Following an interface carried by a flow on MOOSE: a droplet moved by a velocity you type, or a front pushed by a flow study's velocity, its volume and centroid reported at each time.
adrs: 0111
---

A level set follows where a phase, a dye or a fluid is as a flow carries it. Puzzle
solves Olsson and Kreiss's conservative level set on MOOSE's level_set module: φ is a
smoothed step, 1 inside the tracked phase and 0 outside, ½ on the interface, with a
profile of thickness ε,

φ = 1 / (1 + e^(−d/ε)),

d the signed distance to the interface. φ is carried by the velocity v,

$\partial \phi / \partial t + v \cdot \nabla \phi = 0,$

and after each time step it is relaxed back to that profile (reinitialised), which
keeps the interface sharp and the phase's volume. The interface does not act on the
flow: the velocity is given, typed or solved before. For interfaces that move by their
own energy (grains, precipitates), use a [phase field](help:guides/phase-field).

## How to set it up

1. Make the geometry: the region the phase starts in as bodies of their own that share
   faces with the rest (bodies of one part, meshed together). Give every body a
   material; the level set reads no property from it.
2. Model → Physics and loads → Add physics → Level set.
3. In Properties, give the velocity, one expression per component in m/s, of x, y, z
   (m) and t (s): `1e-3` for a uniform drift, `-1e-3*sin(3141.59*y)` for a field. Or
   leave all three at 0 and transfer a steady flow study's velocity into this study
   (field velocity, role load): a finite-volume flow's cell values become nodal by the
   mean of the cells around each node.
4. The **Interface thickness** ε: 0 takes the mesh's mean edge length.
5. Add **Initially inside** to the bodies the phase starts in, and a **Fixed level set**
   (φ 1) on faces where the phase flows in. Other faces take what the flow brings.
6. Mesh it with first-order tetrahedra fine enough to resolve the shapes the interface
   takes: it spans about six ε.
7. Model → Studies → New study…: a transient study on MOOSE. Crank–Nicolson smears the
   interface least; keep |v| Δt under half an element.

## How to read the result

φ is drawn at the nodes, one step per output time; the interface is where it is ½.
With each step come three whole-model values: the volume enclosed (where φ > ½, each
element cut where φ crosses), its centroid, and the content, the integral of φ over the
model. For a velocity that keeps volume (∇·v = 0) the volume and content stay as they
started.

## Mistakes to avoid

- A steady step, second-order elements, a level set beside other physics, or a typed
  velocity together with a transferred one: refused.
- Too large a time step or too coarse a mesh: the interface smears and thin filaments
  break up.
- A velocity that doesn't keep volume changes the volume too: that is the flow's doing.

## For agents and scripts

The agent's skill is `level-set`. It adds the physics with [submit](help:mcp:submit)
and reads the volume and centroid as global results.

## See also

- Verification: [Level set](help:verification/level-set).
- [Phase field](help:guides/phase-field)
- [Choosing an analysis](help:guides/analyses)
