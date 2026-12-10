---
title: Porous flow
section: guide
order: 98
keys: physics:porous_flow
summary: Seepage and groundwater on MOOSE: Darcy flow through a porous body, held pressures and inflows, steady or draining in time, and the consolidation of a loaded soil.
adrs: 0111
---

Porous flow is a fluid moving slowly through a porous body (soil, rock, concrete, a
filter) by Darcy's law. Puzzle solves it on MOOSE's PorousFlow module: the pore pressure
above hydrostatic, steady or in time, and the Darcy velocity from it. Alone, the skeleton
does not move; coupled to solid mechanics, the soil consolidates (below).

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

<!-- key: coupling:poroelasticity -->
## Consolidation

When a wet soil or rock is loaded, the water takes the load first and then drains while
the skeleton settles. To solve it:

1. Add **Solid mechanics** to the same component, with its supports and loads.
2. Tick **Poroelasticity** in Model → Physics and loads → Couplings….
3. Give the material a Young's modulus and Poisson's ratio (the drained skeleton's).
   Every body takes the same Biot coefficient. No density is needed: consolidation is
   slow, so there is no inertia.
4. A transient step follows the consolidation; a steady one gives the long-term, drained
   answer.

The results add the displacement and the **effective** stress σ′ (tension positive):
the total stress is σ′ − α p. Under a load q put on at once, the water first carries
$p_0 = q m / (S + m)$, with $m = 1/(K + 4G/3)$ the confined compressibility and $S$ the
storativity. It then drains at the consolidation coefficient $c = (k/\mu)/(S + m)$.

## Limits

- MOOSE only. Porous flow is solved alone or with the structure through the
  poroelasticity coupling.
- Consolidation is small strain and linear elastic, without gravity or body loads,
  contacts or reaction forces so far; MOOSE solves it linearly, one solve a step.
- Gravity is left out: the pressure is the part above hydrostatic.
- One fluid, fully saturated.

The checks are in [Flow](help:verification/cfd).
