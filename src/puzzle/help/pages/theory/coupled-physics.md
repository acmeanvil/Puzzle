---
title: Physics solved together
section: theory
order: 155
keys: theory:coupled-physics
summary: How MOOSE solves heat, structure and electric current in one Newton solve, what each coupling adds to the equations, and when solving together gives a different answer from passing a field on.
adrs: 0111, 0009
---

A component can carry several physics: heat transfer and solid mechanics, or electric
currents and heat transfer. Its couplings say which of them are solved together in one
run. On MOOSE every unknown of every coupled physics (displacements, temperature,
electric potential) is solved in one system of equations. The other way is a transfer:
one study solves the first physics and hands its field to a second study.

## One system, one Newton solve

Gather the unknowns into one vector $x = (u, T, V)$: displacement, temperature and
potential at the nodes. Each physics contributes its residual, the amount by which its
discretised equation is out of balance:

$$R(x) = \left( R_u(u, T),\ R_T(T, V),\ R_V(V) \right) = 0$$

A coupling is a term in one residual that reads another physics' unknown. Thermal
expansion puts $T$ into $R_u$; Joule heating puts $V$ into $R_T$. MOOSE solves
$R(x) = 0$ by Newton's method. Each iteration solves

$$J \, \Delta x = -R(x), \quad J = \partial R / \partial x$$

and adds $\Delta x$ to $x$. Here $J$ is a block matrix: the diagonal blocks are each
physics' own stiffness or conductivity, and the blocks off the diagonal are the
couplings' derivatives. The solve stops when

$$|R| \leq \max(\epsilon_{rel} \, |R_0|, \ \epsilon_{abs})$$

where $|R|$ is the residual's norm, $R_0$ the first residual, and $\epsilon_{rel}$ and
$\epsilon_{abs}$ MOOSE's nl_rel_tol and nl_abs_tol. The study's `tolerance` sets
$\epsilon_{rel}$ (1e-8 when unset).

The answer is the zero of $R$, whatever $J$ holds. When the Jacobian lacks a coupling
term, Newton needs a few more iterations but ends at the same answer. One such term is
the stress's derivative in temperature under temperature-dependent elasticity. Each
linear system is factored by MUMPS, or solved by GMRES on BoomerAMG when the study's
linear solver is iterative. Automatic scaling, on by default beside heat, brings each
physics' equations to one size, so Newton isn't dominated by whichever unknown has the
largest numbers (stresses in pascals beside temperatures in kelvin).

## What each coupling adds

**Thermal expansion.** The temperature solved strains the material freely. The stress
comes from the strain that remains:

$$\varepsilon_{th} = \alpha \, (T - T_{ref}) \, I, \quad \sigma = C : (\varepsilon - \varepsilon_{th})$$

$T_{ref}$ is the structural physics' reference temperature (20 °C unless set), and
$\alpha$ is the material's expansion coefficient.

**Temperature-dependent elasticity.** Young's modulus and Poisson's ratio are read from
the material's temperature tables at the temperature solved. They are linear between the
tables' points and held beyond their ends, so $C = C(T)$ in the stress above. It is
written only where the stress is total, which means small strain and elastic materials.
An incremental stress (plasticity, large deflection) adds $C(T) : d\varepsilon$ to the
last stress, which misses the change of $C$ itself, so those are refused.

**Joule heating.** The current through a conductor of conductivity $\sigma_e$ heats it:

$$\nabla \cdot (\sigma_e \nabla V) = 0, \quad \nabla \cdot (k \nabla T) + \sigma_e |\nabla V|^2 = \rho c_p \frac{\partial T}{\partial t}$$

**Heat across a contact.** A contact with a conductance $h$ passes a heat flux
$q = h \, (T_1 - T_2)$ between its faces. With the structure solved too, heat crosses
only where the faces touch, and $h = h_0 + a \, p$ may grow with the contact pressure
$p$. This is the case where solving together matters most: the stress decides where the
contact closes, which decides where the heat goes, which decides the expansion and so
the stress.

## Together or one after another

A transfer (ADR 0009) solves the first physics completely and passes its field on. That
gives the same answer as solving together when nothing flows back. Thermal bending is
one such case: the temperature doesn't depend on the displacements. On it, MOOSE's
coupled solve and CalculiX's transfer chain agree to 3e-6 on the same mesh. Solve
together when the second physics changes the first: pressure-dependent contact
conductance, a gap that opens or closes under heat, or a conductor that heats and
changes its conductivity. Solve together also when the coupling isn't available as a
transfer: a transferred temperature uses each material's single values, so it never
softens the structure.

## How it was checked

- **Thermal bending.** Heat and structure in one solve equal CalculiX's transfer chain
  to 3e-6.
- **Joule heating.** A copper bar between two potentials has a parabolic temperature,
  matched to 5e-13 K, as on Elmer and FEniCSx. Its terminal current matches to 1e-9.
- **Softening.** A bar with E falling linearly from 200 to 100 GPa between 20 and 400 °C
  stretches by $F L \ln(E_0/E_1) / (A (E_0 - E_1))$, matched to 6e-9.
- **Gap conductance.** The temperature jump across a contact equals $q/h$ exactly, as
  CalculiX's.

The verification pages [Heat](help:verification/heat) and
[Contact and joints](help:verification/contact-and-joints) give the figures.

## Sources

- L. Giudicelli et al., "3.0 – MOOSE: Enabling massively parallel multiphysics
  simulations", *SoftwareX* 26 (2024) 101690: MOOSE's design, one Newton solve over
  every variable.
- D. A. Knoll and D. E. Keyes, "Jacobian-free Newton–Krylov methods: a survey of
  approaches and applications", *Journal of Computational Physics* 193 (2004) 357-397:
  Newton's method on coupled systems, inexact Jacobians.
- S. P. Timoshenko and J. N. Goodier, *Theory of Elasticity*, 3rd ed., McGraw-Hill,
  1970, chapter 13: thermal stress.
- H. S. Carslaw and J. C. Jaeger, *Conduction of Heat in Solids*, 2nd ed., Oxford, 1959:
  conduction with an internal source.
