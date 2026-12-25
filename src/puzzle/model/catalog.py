"""What each physics offers: its feature types, their values and units (for menus).

The adapters read these value names (`values["T"]`, `values["h"]`, ...); this table
is the one place a client (the GUI's add menus, an agent) learns them. Defaults are
placeholders for the user to change, in the units shown; a feature's `entity` says
what it is applied to.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from puzzle.model.schema import Feature, Quantity


@dataclass(frozen=True)
class FeatureSpec:
    type: str
    label: str
    entity: str = "face"  # "face", "body", "edge" or "vertex": what the add dialog offers
    values: dict[str, tuple[float, str]] = field(default_factory=dict)  # name -> (value, unit)

    def feature(self, selection: str) -> Feature:
        values = {k: Quantity(value=v, unit=u) for k, (v, u) in self.values.items()}
        return Feature(type=self.type, selection=selection, values=values)


XYZ_FORCE = {"x": (0.0, "N"), "y": (0.0, "N"), "z": (0.0, "N")}
XYZ_DISP = {"x": (0.0, "mm"), "y": (0.0, "mm"), "z": (0.0, "mm")}
REMOTE_FM = {
    **{f"F{a}": (0.0, "N") for a in "xyz"},
    **{f"M{a}": (0.0, "N*m") for a in "xyz"},
}

# A radiation source (ADR 0112): its spectrum (SPECTRA), energy, temperature, strength;
# a tabulated one's axis (the direction its angles are measured from: an accelerator
# target's beam), its table a file (`extensions["openmc"]["source_table"]`).
SOURCE = {
    "spectrum": (1.0, "dimensionless"),
    "E": (14.1, "MeV"),
    "kT": (20.0, "keV"),
    "strength": (1e18, "1/s"),
    "axis_x": (0.0, "dimensionless"),
    "axis_y": (0.0, "dimensionless"),
    "axis_z": (1.0, "dimensionless"),
}

# A tokamak plasma (ADR 0112 step 4): openmc-plasma-source's parameters in Puzzle's units
# (Fausser et al., Fus. Eng. Des. 2012), about the global z axis. The defaults are the
# EU-DEMO-sized set step 0 checked (with the Shafranov shift in metres).
PLASMA = {
    "major_radius": (9.06, "m"),
    "minor_radius": (2.92258, "m"),
    "elongation": (1.557, "dimensionless"),
    "triangularity": (0.270, "dimensionless"),
    "mode": (2.0, "dimensionless"),  # PLASMA_MODES
    "fuel": (1.0, "dimensionless"),  # PLASMA_FUELS
    "ion_density_centre": (1.09e20, "1/m^3"),
    "ion_density_peaking": (1.0, "dimensionless"),
    "ion_density_pedestal": (1.09e20, "1/m^3"),
    "ion_density_separatrix": (3e19, "1/m^3"),
    "ion_temperature_centre": (45.9, "keV"),
    "ion_temperature_peaking": (8.06, "dimensionless"),
    "ion_temperature_beta": (6.0, "dimensionless"),
    "ion_temperature_pedestal": (6.09, "keV"),
    "ion_temperature_separatrix": (0.1, "keV"),
    "pedestal_radius": (2.338, "m"),
    "shafranov_shift": (0.44789, "m"),
    "start_angle": (0.0, "deg"),
    "angle": (360.0, "deg"),
}

# A dosimetry reaction (ADR 0112 step 4): an IRDFF-II reaction by its number in the list
# Puzzle ships (nuclear_data/irdff_ii.json); 69 is Ni-58(n,p)
DOSIMETRY = {"reaction": (69.0, "dimensionless")}


def _irdff_choices() -> list[tuple[str, float]]:
    """The shipped IRDFF-II reactions as (label, number), read without importing the
    nuclear data package."""
    import json
    from pathlib import Path

    shipped = Path(__file__).parents[1] / "nuclear_data" / "irdff_ii.json"
    rows = json.loads(shipped.read_text(encoding="utf-8"))["reactions"]
    return [(r["label"], float(r["n"])) for r in rows]


CATALOG: dict[str, list[FeatureSpec]] = {
    "solid_mechanics": [
        FeatureSpec("fixed", "Fixed support"),
        FeatureSpec("displacement", "Prescribed displacement", values=XYZ_DISP),
        # ADR 0081: the model continues mirrored across a flat face (a straight edge in
        # 2D): no motion through it; antisymmetry: no motion along it.
        FeatureSpec("symmetry", "Symmetry plane"),
        FeatureSpec("antisymmetry", "Antisymmetry plane"),
        FeatureSpec("force", "Force (total over the face)", values=XYZ_FORCE),
        FeatureSpec("pressure", "Pressure", values={"p": (0.0, "MPa")}),
        # Frames (ADR 0079): a load per length along line members (global x, y, z), and a
        # node held by springs (translations N/m, rotations N·m/rad).
        FeatureSpec(
            "line_load",
            "Line load (per length, on members)",
            entity="edge",  # members are edges: the add dialog offers edge selections
            values={"x": (0.0, "kN/m"), "y": (0.0, "kN/m"), "z": (0.0, "kN/m")},
        ),
        FeatureSpec(
            "node_spring",
            "Spring support (at a node)",
            entity="vertex",
            values={
                **{f"k{a}": (0.0, "kN/mm") for a in "xyz"},
                **{f"kr{a}": (0.0, "kN*m/rad") for a in "xyz"},
            },
        ),
        # Remote loads (ADR 0037): a force and moment at a point (default: the face's
        # centroid; add px, py, pz to move it), carried to the face deformably (RBE3)
        # or by a rigid face; a remote displacement moves the face rigidly.
        FeatureSpec("remote_force", "Remote force and moment (deformable)", values=REMOTE_FM),
        FeatureSpec("remote_force_rigid", "Remote force and moment (rigid face)", values=REMOTE_FM),
        FeatureSpec(
            "remote_displacement",
            "Remote displacement (rigid face)",
            values={
                **{f"u{a}": (0.0, "mm") for a in "xyz"},
                **{f"r{a}": (0.0, "deg") for a in "xyz"},
            },
        ),
        # An elastic foundation (ADR 0037): stiffness per area, normal and tangential.
        FeatureSpec(
            "elastic_support",
            "Elastic support",
            values={"kn": (1000.0, "N/mm^3"), "kt": (0.0, "N/mm^3")},
        ),
        # A foundation that pushes back but never pulls (ADR 0037): the face may lift off.
        FeatureSpec(
            "compression_only_support",
            "Compression-only support",
            values={"kn": (1000.0, "N/mm^3")},
        ),
        # Bolt pretension (ADR 0037) on a section face inside a solid bolt: applied in the
        # first solve step, locked at that length in the steps after.
        FeatureSpec("bolt_pretension", "Bolt pretension (force)", values={"F": (10.0, "kN")}),
        FeatureSpec("bolt_adjustment", "Bolt pretension (adjustment)", values={"d": (0.1, "mm")}),
        # A temperature on a body (ADR 0044): thermal strain from the reference
        # temperature; uniform, or from an imported field.
        FeatureSpec(
            "body_temperature",
            "Temperature (thermal load)",
            entity="body",
            values={"T": (20.0, "degC")},
        ),  # fmt: skip
        # ADR 0044 stage 2: a force per volume (no density: e.g. Lorentz forces J × B)
        # and a force per area (e.g. CFD wall shear plus pressure), uniform or from
        # imported fields.
        FeatureSpec(
            "body_force",
            "Body force density",
            entity="body",
            values={"fx": (0.0, "N/m^3"), "fy": (0.0, "N/m^3"), "fz": (0.0, "N/m^3")},
        ),
        FeatureSpec(
            "traction",
            "Traction (force per area)",
            values={"tx": (0.0, "Pa"), "ty": (0.0, "Pa"), "tz": (0.0, "Pa")},
        ),
        # An initial or residual stress on a body (ADR 0044 stage 3): the stress the body
        # starts from, uniform or from an imported field (its tensor turned with the
        # field's placement). Not self-equilibrated, it relaxes: a free bar shortens.
        FeatureSpec(
            "initial_stress",
            "Initial stress",
            entity="body",
            values={k: (0.0, "MPa") for k in ("sxx", "syy", "szz", "sxy", "syz", "szx")},
        ),
        # Body loads (ADR 0037): on a body, per volume, through the material's density.
        FeatureSpec(
            "gravity",
            "Gravity",
            entity="body",
            values={"gx": (0.0, "m/s^2"), "gy": (0.0, "m/s^2"), "gz": (-9.81, "m/s^2")},
        ),
        # Explicit dynamics (ADR 0085): a body's starting velocity, a velocity imposed on
        # a face, and a rigid wall (an infinite plane through a point, its normal toward
        # the model) the selection's nodes can't pass; mu its friction.
        FeatureSpec(
            "initial_velocity",
            "Initial velocity",
            entity="body",
            values={"vx": (0.0, "m/s"), "vy": (0.0, "m/s"), "vz": (0.0, "m/s")},
        ),
        FeatureSpec(
            "velocity",
            "Prescribed velocity",
            values={"x": (0.0, "m/s"), "y": (0.0, "m/s"), "z": (0.0, "m/s")},
        ),
        FeatureSpec(
            "rigid_wall",
            "Rigid wall",
            entity="body",
            values={
                "x0": (0.0, "mm"),
                "y0": (0.0, "mm"),
                "z0": (0.0, "mm"),
                "nx": (0.0, "dimensionless"),
                "ny": (0.0, "dimensionless"),
                "nz": (1.0, "dimensionless"),
                "mu": (0.0, "dimensionless"),
            },
        ),
        FeatureSpec(
            "acceleration",
            "Linear acceleration (inertia)",
            entity="body",
            values={"ax": (0.0, "m/s^2"), "ay": (0.0, "m/s^2"), "az": (0.0, "m/s^2")},
        ),
        FeatureSpec(
            "rotation",
            "Rotation (centrifugal)",
            entity="body",
            values={
                "omega": (1000.0, "rpm"),
                "x0": (0.0, "mm"),
                "y0": (0.0, "mm"),
                "z0": (0.0, "mm"),
                "nx": (0.0, "dimensionless"),
                "ny": (0.0, "dimensionless"),
                "nz": (1.0, "dimensionless"),
            },
        ),
    ],
    "heat_transfer": [
        FeatureSpec("temperature", "Temperature", values={"T": (20.0, "degC")}),
        FeatureSpec("symmetry", "Symmetry plane (no heat across it)"),  # ADR 0081
        FeatureSpec("heat_flux", "Heat flux (into the body)", values={"q": (0.0, "W/m^2")}),
        FeatureSpec(
            "convection",
            "Convection",
            values={"h": (10.0, "W/(m^2*K)"), "T_inf": (20.0, "degC")},
        ),
        # ADR 0047: per volume on a body; a number, an imported field or a transferred loss
        FeatureSpec(
            "heat_generation",
            "Heat generation (per volume)",
            entity="body",
            values={"q": (0.0, "W/m^3")},
        ),
    ],
    "electrostatics": [
        FeatureSpec("electric_potential", "Electric potential", values={"V": (0.0, "V")}),
        FeatureSpec("ground", "Ground"),
        FeatureSpec("symmetry", "Symmetry plane (no field across it)"),  # ADR 0081
        FeatureSpec("surface_charge", "Surface charge", values={"rho_s": (0.0, "C/m^2")}),
    ],
    "magnetic_fields": [
        # ADR 0047: a massive conductor carries eddy currents; a winding's turns don't.
        FeatureSpec(
            "coil_current",
            "Coil current (massive conductor)",
            entity="body",
            values={"I": (1.0, "A"), "phase": (0.0, "deg")},
        ),
        FeatureSpec(
            "stranded_coil",
            "Stranded coil (winding)",
            entity="body",
            values={
                "I": (1.0, "A"),
                "phase": (0.0, "deg"),
                "turns": (1.0, "dimensionless"),
                "fill": (1.0, "dimensionless"),
            },
        ),
        FeatureSpec("coil_start", "Coil current enters"),
        FeatureSpec("coil_end", "Coil current leaves"),
        FeatureSpec("magnetic_insulation", "Magnetic insulation (flux tangential)"),
        FeatureSpec("magnetic_symmetry", "Magnetic symmetry (flux normal)"),
        # ADR 0111, Palace: a sheet of current across a face, I in the direction given
        # (x, y, z), closing a circuit of magnetic insulation walls (perfect conductors);
        # gives the inductance matrix between such sources. Thin conductors: traces,
        # foils, sheet busbars.
        FeatureSpec(
            "surface_current",
            "Surface current (a sheet of current)",
            values={
                "I": (1.0, "A"),
                "x": (1.0, "dimensionless"),
                "y": (0.0, "dimensionless"),
                "z": (0.0, "dimensionless"),
            },
        ),
    ],
    # ADR 0111 step 4: direct currents in conductors (MOOSE), heating them through the
    # joule_heating coupling. A face left alone is insulated (no current across it).
    "electric_currents": [
        FeatureSpec("electric_potential", "Electric potential", values={"V": (1.0, "V")}),
        FeatureSpec("ground", "Ground (0 V)"),
    ],
    # ADR 0111: full-wave electromagnetics (Palace). A face left without a condition is a
    # perfect magnetic wall; a conducting wall's loss comes from its surface impedance
    # (conductivity, and its thickness when thinner than a few skin depths: 0 = thick).
    "electromagnetic_waves": [
        FeatureSpec("perfect_conductor", "Perfect electric conductor"),
        FeatureSpec(
            "surface_impedance",
            "Conducting wall (surface impedance)",
            values={"sigma": (5.8e7, "S/m"), "thickness": (0.0, "mm")},
        ),
        FeatureSpec("absorbing_boundary", "Absorbing boundary (open space)"),
        # ADR 0111 step 5: a port across a face from one conductor to the other along
        # (x, y, z), closed by its resistance R; an excited one (excited = 1) carries 1 W
        # incident, each excited port in its own solve (a column of S).
        FeatureSpec(
            "lumped_port",
            "Lumped port",
            values={
                "R": (50.0, "ohm"),
                "excited": (0.0, "dimensionless"),
                "x": (0.0, "dimensionless"),
                "y": (0.0, "dimensionless"),
                "z": (1.0, "dimensionless"),
            },
        ),
        # A wave port: a face on the model's outer boundary where a guide (waveguide,
        # coax, microstrip) carries its own mode `mode` in or out, matched for that mode;
        # `offset` moves the S-parameters' reference plane that far into the model; an
        # optional direction (x, y, z) of the mode's E across the face, signal to ground,
        # fixes the sign and gives its impedance (0, 0, 0: none).
        FeatureSpec(
            "wave_port",
            "Wave port",
            values={
                "excited": (0.0, "dimensionless"),
                "mode": (1.0, "dimensionless"),
                # the effective index k_n / k0 the port's modes are ranked by distance
                # to (Palace's Target); 0: just above the port materials' own
                "target_index": (0.0, "dimensionless"),
                "offset": (0.0, "mm"),
                "x": (0.0, "dimensionless"),
                "y": (0.0, "dimensionless"),
                "z": (0.0, "dimensionless"),
            },
        ),
        # A Floquet port: a flat face closing a periodic unit cell (the component's two
        # periodic pairs) where a plane wave comes in or diffracted orders go out; the
        # excited one sends a plane wave of `polarization` (POLARIZATIONS) at `theta` from
        # its inward normal and `phi` about it, from the first periodic pair's direction;
        # `max_order` the highest diffraction order kept (0: Palace's own).
        FeatureSpec(
            "floquet_port",
            "Floquet port (plane wave onto a periodic array)",
            values={
                "excited": (0.0, "dimensionless"),
                "polarization": (1.0, "dimensionless"),
                "theta": (0.0, "deg"),
                "phi": (0.0, "deg"),
                "max_order": (0.0, "dimensionless"),
            },
        ),
    ],
    "fluid_flow": [
        FeatureSpec("velocity_inlet", "Velocity inlet", values={"U": (1.0, "m/s")}),
        FeatureSpec("pressure_outlet", "Pressure outlet", values={"p": (0.0, "Pa")}),
        FeatureSpec("wall", "Wall (no slip)"),
        FeatureSpec("symmetry", "Symmetry"),
        FeatureSpec("mass_flow_inlet", "Mass flow inlet", values={"m_dot": (0.0, "kg/s")}),
    ],
    "custom_pde": [
        FeatureSpec("dirichlet", "Fixed value", values={"value": (0.0, "dimensionless")}),
        FeatureSpec("neumann", "Flux into the body", values={"value": (0.0, "dimensionless")}),
    ],
    # ADR 0112: neutron transport (OpenMC). A source's energy by `spectrum` (SPECTRA): E for
    # a monoenergetic one, kT the plasma ion temperature of a fusion one (Muir) or a
    # Maxwell's temperature; strength in particles per second (a body's: the whole body's).
    "radiation_transport": [
        FeatureSpec("point_source", "Point source", entity="vertex", values=SOURCE),
        FeatureSpec("volume_source", "Volume source", entity="body", values=SOURCE),
        # step 4: a tokamak plasma (openmc-plasma-source) inside a void body round it
        FeatureSpec("plasma_source", "Plasma source (tokamak)", entity="body", values=PLASMA),
        # step 4: an activation foil's reaction rate in a body, IRDFF-II's sigma(E)
        FeatureSpec(
            "dosimetry_reaction", "Dosimetry reaction (IRDFF-II)", entity="body", values=DOSIMETRY
        ),  # fmt: skip
        FeatureSpec("vacuum_boundary", "Vacuum boundary (particles leave)"),
        FeatureSpec("reflective_boundary", "Reflective boundary (mirror)"),
        # step 6: a body's temperature, the cross sections' (Doppler broadening, S(a,b));
        # bodies without one at 294 K
        FeatureSpec(
            "transport_temperature",
            "Temperature (cross sections at)",
            entity="body",
            values={"T": (294.0, "K")},
        ),
    ],
    # ADR 0111: one fluid filling a porous medium (MOOSE's PorousFlow), Darcy's law; the
    # pressure is the pore pressure above hydrostatic. A face left alone is impermeable.
    # A flux q is the Darcy flux (volume per area per time) into the body.
    "porous_flow": [
        FeatureSpec("pore_pressure", "Pore pressure", values={"p": (0.0, "Pa")}),
        FeatureSpec("fluid_flux", "Fluid flux into the body", values={"q": (0.0, "m/s")}),
    ],
    # ADR 0111: a level set (MOOSE's level_set module): an interface carried by a
    # velocity, the phase it tracks drawn as the bodies it starts in; phi held on a face
    # where that phase flows in (1) or the other (0).
    "level_set": [
        FeatureSpec("initially_inside", "Initially inside", entity="body"),
        FeatureSpec("level_set_value", "Fixed level set", values={"phi": (1.0, "dimensionless")}),
    ],
    # ADR 0111: a phase field (MOOSE's phase_field module): an order parameter (Allen-Cahn)
    # or a concentration (Cahn-Hilliard) between 0 and 1, its starting value per body
    # (with a random spread `noise` about it) and held on faces; a face left alone passes
    # nothing (zero gradient, no flux).
    "phase_field": [
        FeatureSpec(
            "initial_phase",
            "Initial phase",
            entity="body",
            values={"phi": (0.0, "dimensionless"), "noise": (0.0, "dimensionless")},
        ),
        FeatureSpec("phase_value", "Fixed phase", values={"phi": (0.0, "dimensionless")}),
    ],
}
# What a new physics of a type starts with, so its settings show in Properties: porous
# flow's fluid (water at 20 °C) and the pore pressure it starts from (ADR 0111).
PHYSICS_DEFAULTS = {
    "porous_flow": {
        "fluid_viscosity": (1.002e-3, "Pa*s"),
        "fluid_bulk_modulus": (2.2e9, "Pa"),
        "initial_pressure": (0.0, "Pa"),
    },
    # ADR 0111: the phase field's model and its interface in measurable terms: width
    # (about the 10-90 % width), energy per area, and how fast it moves (Allen-Cahn: the
    # interface mobility, v = m sigma H) or how fast the phases' content diffuses
    # (Cahn-Hilliard); `moose/phasefield.py` makes W, kappa and L or M of them. A unit of
    # None: a plain value (a choice).
    "phase_field": {
        "phase_model": ("allen_cahn", None),
        "interface_width": (1e-6, "m"),
        "interface_energy": (1.0, "J/m^2"),
        "interface_mobility": (1e-12, "m^4/(J*s)"),
        "diffusivity": (1e-12, "m^2/s"),
    },
    # ADR 0111: a level set's velocity, typed as expressions of x, y, z (m) and t (s) in
    # m/s (plain text; "0" each when a flow study's velocity is transferred instead), and
    # the interface's thickness (0: the mesh's mean edge length)
    "level_set": {
        "velocity_x": ("0", None),
        "velocity_y": ("0", None),
        "velocity_z": ("0", None),
        "interface_thickness": (0.0, "m"),
    },
}

# A Floquet port's polarization (ADR 0111) by its stored number: Palace's name and words.
POLARIZATIONS = {
    1: ("TE", "TE (s): E parallel to the port's face"),
    2: ("TM", "TM (p): H parallel to the port's face"),
    3: ("RHC", "Right-hand circular"),
    4: ("LHC", "Left-hand circular"),
}
# A radiation source's spectrum (ADR 0112) by its stored number: its key and words.
SPECTRA = {
    0: ("monoenergetic", "Monoenergetic (energy E)"),
    1: ("dt", "D-T fusion: 14.1 MeV, broadened at the plasma temperature kT"),
    2: ("dd", "D-D fusion: 2.45 MeV, broadened at the plasma temperature kT"),
    3: ("watt", "Watt fission spectrum (U-235, thermal)"),
    4: ("maxwell", "Maxwell spectrum at temperature kT"),
    5: ("table", "Tabulated in energy and angle about the axis (a source table file)"),
}
# A plasma source's confinement mode and fuel (ADR 0112 step 4), by stored number.
PLASMA_MODES = {1: ("L", "L-mode"), 2: ("H", "H-mode"), 3: ("A", "Advanced (A-mode)")}
PLASMA_FUELS = {1: ({"D": 0.5, "T": 0.5}, "D-T, 50:50"), 2: ({"D": 1.0}, "D-D")}
# Feature values with a fixed set of numbers, shown by name (gui/choices.py)
VALUE_CHOICES = {
    ("plasma_source", "mode"): [(words, float(n)) for n, (_, words) in PLASMA_MODES.items()],
    ("plasma_source", "fuel"): [(words, float(n)) for n, (_, words) in PLASMA_FUELS.items()],
    **{
        (f, "spectrum"): [(words, float(n)) for n, (_, words) in SPECTRA.items()]
        for f in ("point_source", "volume_source")
    },  # fmt: skip
    ("floquet_port", "polarization"): [
        (words, float(n)) for n, (_, words) in POLARIZATIONS.items()
    ],  # fmt: skip
    ("floquet_port", "excited"): [("No", 0.0), ("Yes", 1.0)],
    ("dosimetry_reaction", "reaction"): _irdff_choices(),
}

# The result fields each physics produces (ADR 0058: a study's output ports, shown before
# it has run). Contact results come on top where a component has contacts (ADR 0056), a
# harmonic step's amplitude and phase on top of the displacement (ADR 0041).
OUTPUTS = {
    "solid_mechanics": ["displacement", "stress", "strain", "reaction_force"],
    "heat_transfer": ["temperature", "heat_flux"],
    "electrostatics": ["electric_potential", "electric_field"],
    "magnetic_fields": ["magnetic_flux_density", "current_density"],
    "electromagnetic_waves": [
        "electric_field",
        "magnetic_flux_density",
        "quality_factor",
        "port_quality_factor",
        "s_parameters",
        "port_voltage",
        "port_impedance",
        "floquet_s_parameters",
    ],  # fmt: skip
    "electric_currents": ["electric_potential", "current_density", "terminal_current"],
    "fluid_flow": ["velocity", "pressure"],
    "porous_flow": ["pore_pressure", "darcy_velocity"],  # ADR 0111
    # ADR 0111: the phase at the nodes, Cahn-Hilliard's chemical potential, and the
    # whole model's free energy and phase content (the integral of the phase)
    "phase_field": ["phase", "chemical_potential", "free_energy", "phase_content"],
    # ADR 0111: phi at the nodes; the volume it encloses (phi > 1/2), its centroid and
    # the content (the integral of phi)
    "level_set": ["level_set", "level_set_volume", "level_set_centroid", "level_set_content"],
    # ADR 0112: each field with its relative error (`<name>_rel_error`); k_eff global;
    # step 4: tritium where it is made, per element and body, and the breeding ratio;
    # damage (dpa) and helium and hydrogen per atom, per element and body average
    "radiation_transport": [
        "nuclear_heating",
        "neutron_flux",
        "k_eff",
        "tritium_production",
        "body_tritium_production",
        "tritium_breeding_ratio",
        "dpa_rate",
        "helium_production",
        "hydrogen_production",
        "body_dpa_rate",
        "body_helium_production",
        "body_hydrogen_production",
        "dosimetry_rate",
        "dosimetry_cross_section",
        "body_nuclear_heating",
        # step 5: an irradiation's accumulated damage, activation and shutdown dose
        "neutron_fluence",
        "dpa",
        "helium",
        "hydrogen",
        "activity",
        "decay_heat",
        "dose_rate",
        "total_activity",
        "total_decay_heat",
    ],
}
CONTACT_OUTPUTS = ["contact_pressure", "contact_shear", "contact_gap", "contact_status"]
HARMONIC_OUTPUTS = ["displacement_amplitude", "displacement_phase"]
# ADR 0047: a frequency-domain (or winding) magnetic study's losses, energy and impedance
EDDY_OUTPUTS = [
    "lorentz_force_density","loss_density", "joule_loss", "magnetic_energy", "coil_resistance",
                "coil_inductance"]  # fmt: skip

STEP_TYPES = [
    "stationary", "transient", "modal", "buckling", "frequency_domain", "explicit", "eigenvalue",
    "irradiation",
]  # fmt: skip
# What a new step of a type starts with, so its settings show in Properties. An explicit
# step (ADR 0085): its end time (s), the animation frames written, the Courant scale.
STEP_DEFAULTS = {
    "modal": {"modes": 6},
    "buckling": {"modes": 4, "preload": False},
    "explicit": {"end_time": 1e-3, "frames": 20, "time_step_scale": 0.9},
    # ADR 0112: a k-eigenvalue transport; `power` (W) scales its heating, 0 leaves results
    # per source neutron (particles and batches are the solver's settings)
    "eigenvalue": {"power": 0.0},
    # ADR 0112 step 5: a fixed source's history (each segment a time "at" a share of the
    # sources' strength), the times after it results are wanted at, and whether the dose
    # rate is found (photons from the activated materials); `voxel` (m) the activation
    # mesh's spacing, 0 for 20 across what is activated (`puzzle.irradiation`). `dose`:
    # "effective" (ICRP-116, AP) or "ambient" (H*(10), ICRP-74); `activated`: the
    # selections (by comma) whose box the activation mesh spans, empty for the whole
    # model; `removed`: those taken out at shutdown (activated, then void, their decay
    # photons gone); `chain_depth`: the chain cut to what the model's nuclides reach in
    # that many steps, 0 for all of it
    "irradiation": {
        "history": "1 fpy at 1",
        "cooling": "1 h, 1 d, 7 d, 30 d, 1 y",
        "shutdown_dose": True,
        "voxel": 0.0,
        "dose": "effective",
        "activated": "",
        "removed": "",
        "chain_depth": 0,
    },
}
# A structural harmonic step (ADR 0041): a frequency sweep, its method and damping.
HARMONIC_DEFAULTS = {
    "start_frequency": 10.0,
    "end_frequency": 1000.0,
    "points": 50,
    "spacing": "linear",
    "method": "direct",
    "rayleigh_alpha": 0.0,
    "rayleigh_beta": 0.0,
}
# A structural transient step (ADR 0041) starts with its time and damping settings shown.
DYNAMICS_DEFAULTS = {
    "time_step": 1e-4,
    "end_time": 0.01,
    "method": "direct",
    "rayleigh_alpha": 0.0,
    "rayleigh_beta": 0.0,
}
# Electromagnetic waves through ports (ADR 0111 step 5, Palace): a frequency sweep (Hz),
# or a pulse in time (s); `frames` is how many field snapshots are kept.
WAVE_DRIVEN_DEFAULTS = {
    "start_frequency": 1e9,
    "end_frequency": 10e9,
    "points": 10,
    "spacing": "linear",
    "frames": 20,
}
WAVE_TRANSIENT_DEFAULTS = {
    "time_step": 1e-12,
    "end_time": 1e-9,
    "excitation": "modulated_gaussian",
    "excitation_frequency": 5e9,
    "excitation_width": 1e-10,
    "frames": 20,
}


# Value names a feature takes beyond its catalog defaults: optional ones the adapters
# read when given (a remote load's point, a turbulent inlet's intensity and hydraulic
# diameter, a conducting wall's relative permeability).
OPTIONAL_VALUES = {
    "remote_force": ("px", "py", "pz"),
    "remote_force_rigid": ("px", "py", "pz"),
    "remote_displacement": ("px", "py", "pz"),
    "velocity_inlet": ("intensity", "hydraulic_diameter"),
    "surface_impedance": ("mu_r",),
}


def value_names(feature: str, physics=None) -> list[str] | None:
    """The value names a feature of type `feature` takes (ADR 0091 item 2, amending ADR
    0015): its catalog defaults in every physics listing it, plus OPTIONAL_VALUES. A
    custom PDE's conditions are named by its unknowns (or x, y, z for a vector one).
    None: a type the catalog doesn't list, whose names aren't checked here."""
    pde = getattr(physics, "type", None) == "custom_pde"
    if pde and feature in ("dirichlet", "neumann"):
        unknowns = [u.name for u in physics.equation.unknowns] if physics.equation else []
        return ["value", *unknowns, "x", "y", "z"]
    names = [k for kind in CATALOG.values() for s in kind if s.type == feature for k in s.values]
    if not names and not any(s.type == feature for kind in CATALOG.values() for s in kind):
        return None
    return list(dict.fromkeys([*names, *OPTIONAL_VALUES.get(feature, ())]))


def specs(physics: str) -> list[FeatureSpec]:
    return CATALOG.get(physics, [])


def spec(physics: str, feature: str) -> FeatureSpec | None:
    return next((s for s in specs(physics) if s.type == feature), None)
