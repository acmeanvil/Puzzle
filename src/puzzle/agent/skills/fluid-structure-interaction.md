---
name: fluid-structure-interaction
description: a fluid and an elastic structure solved together on MOOSE, each moving the other, steady or in time; also laminar flow in time on MOOSE (ADR 0111)
adr: 0111
---
Read this when a fluid and a flexible structure act on each other in one part: a
liquid column on a piston or membrane, flow past an elastic flap, a pipe whose wall
moves with the pressure in it, the added mass of a liquid on a vibrating structure. If
the structure's motion doesn't change the flow, a transfer of pressure is simpler (skill
`cfd`, then a load).

MOOSE solves both in one system: incompressible laminar Navier–Stokes by finite
elements on a mesh that follows the structure (ALE), and linear elastic small-strain
solid mechanics, joined at their shared faces by a penalty on the velocity's jump.

## Steps

1. One part with two bodies (or two parts bonded conformally) that share the faces
   where they meet: the fluid body and the structure. Name the bodies and every outer
   face of the fluid (inlet, outlet, walls, symmetry planes) and the structure's held
   and loaded faces. `Geometry.share_faces` (on by default) gives the shared nodes.
2. Materials: the fluid's from the library (`add_library_material` "water", "air"; any
   material of info type Fluid, or with a viscosity and no Young's modulus, counts as a
   fluid) and the structure's elastic one. Each body needs only its own physics'
   properties: the fluid density and dynamic viscosity, the structure Young's modulus,
   Poisson's ratio and (in time) density.
3. Physics on the component: `solid_mechanics` with its features on the structure's
   faces (`fixed`, `displacement`, `force`, `pressure`), and `fluid_flow` (laminar) with
   features on the fluid's faces: `velocity_inlet` (`U`, flat face), `pressure_outlet`
   (`p`, flat face; at least one), `wall`, `symmetry` (a face normal to x, y or z). Every
   outer face of the fluid off the structure needs one of them.
4. The coupling: `couplings(component, add=["fluid_structure_interaction"])` (or
   Model → Physics and loads → Couplings…, or a wire between the two physics in the
   schematic).
5. A first-order mesh (`element_order` 1; hexahedra or tetrahedra).
6. A study with solver `moose` and one step with no physics set: `stationary` (the
   structure at rest under the flow) or `transient` (`time_step`, `end_time`,
   `time_scheme` `backward_euler` or `bdf2`).
7. Run, then read `velocity` and `pressure` (fluid nodes), `displacement` and `stress`
   (structure nodes).

Flow in time alone: a `transient` step on a `fluid_flow` component without the
coupling is solved the same way on a fixed mesh (start-up flows, pulsing inlets).

## Units and numbers

- SI throughout; the interface penalty is 1e3 √(E ρ_fluid) and the fluid's mesh is moved
  by a Laplace equation, held normal to its outer faces off the structure.
- Time step: a fraction of the structure's period with the fluid's added mass (the
  piston benchmark used 1/230 of it with BDF2: 0.6 % of the static shortening).

## Mistakes

- A fluid face left in no selection, a structural support on the fluid's faces, or a
  component with no fluid body: refused, saying which.
- A second-order mesh, contacts, turbulence, large deflection, plasticity or other
  material models, several fluid materials, heat beside it, the iterative linear
  solver, Crank–Nicolson, modal or other step types, 2D models: refused (not written
  yet).
- No reactions are read from a coupled run yet; integrate the pressure on the
  interface instead.
- A transfer of the flow's pressure to a structural study is one-way: it misses the
  added mass and the motion's effect on the flow.
