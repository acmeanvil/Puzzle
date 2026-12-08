---
title: Electromagnetic waves and ports
section: theory
order: 152
keys: theory:waves-and-ports
summary: What Palace solves for electromagnetic waves: cavity eigenmodes and their Q, driven sweeps and pulses through lumped, wave and Floquet ports, S-parameters and impedances, and how fine the mesh must be.
adrs: 0111
---

At high frequency the displacement current can't be neglected, as low-frequency
magnetics neglects it ([Electromagnetics](help:theory/electromagnetics)). The field
travels as a wave, resonates in cavities and passes along guides. Puzzle solves these
problems on Palace: eigenmodes, frequency-domain sweeps and pulses in time.

## The equation

For fields varying as $e^{j \omega t}$, the electric field satisfies the vector wave
equation:

$$\nabla \times \left( \mu_r^{-1} \nabla \times \mathbf{E} \right) - k_0^2 \, \varepsilon_r \mathbf{E} + j k_0 Z_0 \sigma \mathbf{E} = 0$$

Here $k_0 = \omega / c$ is the free-space wavenumber and $Z_0 = \sqrt{\mu_0 / \varepsilon_0}$
(about 377 Ω). The material's relative permittivity, relative permeability and
conductivity are $\varepsilon_r$, $\mu_r$ and $\sigma$; a loss tangent makes
$\varepsilon_r$ complex, $\varepsilon_r (1 - j \tan \delta)$. The unknown is
approximated by Nédélec edge elements: tangential continuity across element faces, as
$\mathbf{E}$ has, and no spurious modes. Their order is the Palace setting `order`
(2 by default).

Boundaries:

- **A perfect conductor** holds the tangential $\mathbf{E}$ at zero.
- **A face left alone** is a perfect magnetic wall: the tangential $\mathbf{H}$ is zero.
  It acts as a symmetry plane for the field.
- **A surface impedance** stands for a lossy metal wall of conductivity $\sigma$ and
  thickness $t$ without meshing it. Its surface resistance is
  $R_s = \sqrt{\omega \mu_0 / (2 \sigma)}$ when the wall is thicker than the skin depth.
- **An absorbing boundary** lets an outgoing wave leave with little reflection
  (first order).

## Eigenmodes and Q

A `modal` step asks for the $\omega$ at which the equation has a solution with no
source. These are a cavity's resonances. Losses make $\omega$ complex, and each mode's
quality factor is

$$Q = \frac{|\omega|}{2 \, |\mathrm{Im} \, \omega|}$$

which is the stored energy over the energy lost per radian. For a 100 × 50 × 80 mm air
cavity, the six lowest modes came within 0.0134 % of $f = \frac{c}{2} \sqrt{(m/a)^2 + (n/b)^2 + (p/d)^2}$.
With copper walls as a surface impedance, the Q came within 0.017 % of Pozar's
Eq. 6.46. Palace finds the modes by SLEPc's shift-and-invert Krylov–Schur, above the
step's lowest frequency.

A lumped port in a modal step is a resistor loading the modes. Each port's own external
Q is then reported, so you can see how strongly each port couples to each mode.

## Ports and S-parameters

A port is where power enters or leaves. With $a_j$ the wave sent in at port $j$ and $b_i$
the wave coming out at port $i$, both scaled so $|a|^2$ is power, the scattering matrix
is

$$S_{ij} = \frac{b_i}{a_j} \quad \mathrm{with\ every\ other\ port\ matched}$$

Each excited port is its own solve, which gives one column of $S$. $|S_{ij}|$ is
reported in dB ($20 \log_{10} |S_{ij}|$), with its phase. At an excited port of
impedance $Z_0$, the input impedance follows from its reflection:

$$Z_{in} = Z_0 \frac{1 + S_{jj}}{1 - S_{jj}}$$

**Lumped port.** A face from one conductor to the other with a resistance $R$ across it,
along the given direction. Palace makes it a resistive sheet, $R_s = R \, w / l$ for a
face $w$ wide and $l$ long along the direction. It is exact when the face is small
beside the wavelength. A matched parallel-plate line's $S_{21}$ phase came within
1.3e-6° of $-\beta l$.

**Wave port.** A guide's cross-section on the outer boundary. Palace solves the face's
own 2D eigenproblem for the guide's mode and its propagation constant $k_n$, then
matches the port to that mode, so the mode leaves without reflection, TEM or not. With
a direction given, the voltage $V$ along a path across the face and the mode's power $P$
give its impedance:

$$Z_{PV} = \frac{|V|^2}{2 P}$$

A WR-90 waveguide's $S_{21}$ came within 2.5e-4 of $e^{-j \beta L}$. A dielectric slab
in it matched the transmission-line (ABCD) solution within 5e-4.

**Floquet port.** It closes a unit cell of an infinite periodic array. The cell's
opposite sides are periodic, with the phase a plane wave at incidence $(\theta, \phi)$
gives them:

$$\mathbf{E}(\mathbf{r} + \mathbf{d}) = \mathbf{E}(\mathbf{r}) \, e^{-j \mathbf{k}_t \cdot \mathbf{d}}, \quad \mathbf{k}_t = k_0 \sin \theta \, (\cos \phi, \sin \phi)$$

$S$ comes back per diffraction order and polarisation. A dielectric sheet matched the
plane-wave closed form at 0° and 30°, TE and TM, within 4e-5 at 5 GHz to 2e-3 at 12 GHz.

## Sweeps and pulses

A `frequency_domain` step solves each frequency in turn. An adaptive sweep (the Palace
setting `adaptive_tolerance` above 0) solves the full model only at frequencies its own
error estimate picks, then gives the rest from a reduced model. On a 41-point waveguide
sweep that took 13 and 6 full solves instead of 82 and agreed with full solves to 7e-9.
The reduced model can be turned into an equivalent circuit for a circuit simulator
(lumped ports only).

A `transient` step drives one port with a pulse (a modulated Gaussian by default) and
steps the second-order wave equation in time by Palace's own implicit scheme. Take a
time step of a twentieth of the highest frequency's period or less. A pulse's arrival
along a matched line came within 0.15 % of $l / v$.

## How fine the mesh must be

The error of the phase a wave gathers grows with the element size $h$ against the
wavelength $\lambda = c / (f \sqrt{\varepsilon_r \mu_r})$, at the highest frequency, in
each material. Measured on the waveguide, about 2e-3 of the phase (0.1°) needs these
elements per wavelength:

- 40 at order 1;
- 4 at order 2;
- 2 at order 3 and up.

A solve warns when the mesh is coarser than its order needs. The Advisor's Wavelength
step and Size the mesh for the wavelength set a size per body from it.

## Sources

- D. M. Pozar, *Microwave Engineering*, 4th ed., Wiley, 2012: S-parameters, input
  impedance, waveguide modes, cavity Q (Eq. 6.46).
- J.-M. Jin, *The Finite Element Method in Electromagnetics*, 3rd ed., Wiley, 2014: the
  vector wave equation by edge elements, ports, absorbing boundaries.
- J.-C. Nédélec, "Mixed finite elements in R3", *Numerische Mathematik* 35 (1980)
  315-341: the edge elements.
- Palace's documentation (awslabs.github.io/palace): its problem types, ports, adaptive
  sweep and Floquet ports.
