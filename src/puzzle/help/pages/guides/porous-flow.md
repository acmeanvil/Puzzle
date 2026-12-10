---
title: Porous flow
section: guide
order: 98
keys: physics:porous_flow
summary: Seepage and groundwater on MOOSE: Darcy flow through a porous body, held pressures and inflows, steady or draining in time.
adrs: 0111
---

Porous flow is a fluid moving slowly through a porous body (soil, rock, concrete, a
filter) by Darcy's law. Puzzle solves it on MOOSE's PorousFlow module: the pore pressure
above hydrostatic, steady or in time, and the Darcy velocity from it. The skeleton does
not move in this physics.

## Setting it up

1. Make the porous body and name the faces where the pressure is held and where fluid
   comes in. A face with nothing on it is impermeable.
2. Give its material a **Permeability** (m², the intrinsic permeability; from a
   hydraulic conductivity K, k = K μ / (ρ g)) and, for a transient, a **Porosity**.
   A **Biot coefficient** below 1 also needs the skeleton's Young's modulus and
   Poisson's ratio. These are in the material builder's Porous media group.
3. Add the physics **Porous flow** to the component (right-click Physics). Its settings
   are the fluid's viscosity and bulk modulus (water by default) and the starting
   pressure.
4. Add **Pore pressure** (a held pressure, Pa) and **Fluid flux** (the Darcy flux into
   the body, m/s) on faces.
5. Make a study on MOOSE with a steady step, or a transient one with a time step and an
   end time, and run it.

The results are **Pore pressure** at the nodes and **Darcy velocity**, a vector constant
in each element: the flux per total area (the speed in the pores is that over the
porosity).

## What it solves

$$\frac{1}{M} \frac{\partial p}{\partial t} - \nabla \cdot \left( \frac{k}{\mu} \nabla p \right) = 0, \quad \frac{1}{M} = \frac{\phi}{K_f} + \frac{(\alpha - \phi)(1 - \alpha)}{K}$$

with $k$ the permeability, $\mu$ and $K_f$ the fluid's viscosity and bulk modulus,
$\phi$ the porosity, $\alpha$ the Biot coefficient and $K$ the skeleton's drained bulk
modulus. A sudden change spreads at the diffusivity $c = k M / \mu$, so a time step of
about $L^2 / (100\,c)$ follows a front across a length $L$.

## Limits

- MOOSE only, and porous flow alone in its component for now: consolidation (the
  skeleton deforming with the pressure) is a coupling still to come.
- Gravity is left out: the pressure is the part above hydrostatic.
- One fluid, fully saturated.

The checks are in [Flow](help:verification/cfd).
