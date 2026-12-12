"""Every result a run can show, derived from the fields it stored.

A run stores fields (displacement, stress, temperature, ...); people ask for results:
total deformation, deformation along X, equivalent (von Mises) stress, the principal
stresses, a heat flux component. `catalog(fields)` lists them, grouped by field, with
readable names and the kind of unit they are in; `compute(item, values)` evaluates one
from the field's values.

Tensors are stored as xx, yy, zz, xy, yz, zx (ADR 0008). Strains are tensor strains
(the shear components are half the engineering shear), so the equivalent strain is
sqrt(2/3 e_dev : e_dev).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

# Field -> (group name, quantity names: (total, component prefix), unit kind).
VECTORS = {
    "displacement": ("Deformation", ("Total deformation", "Deformation"), "length"),
    # A harmonic response (ADR 0041): each component's amplitude, and its phase in degrees.
    "displacement_amplitude": (
        "Deformation amplitude",
        ("Deformation amplitude (all components)", "Deformation amplitude"),
        "length",
    ),
    "displacement_phase": ("Deformation phase", ("Phase (vector of angles)", "Phase, °"), None),
    "velocity": ("Velocity", ("Velocity magnitude", "Velocity"), "velocity"),
    # ADR 0111: porous flow's Darcy flux (volume per area per time), per element
    "darcy_velocity": (
        "Darcy velocity",
        ("Darcy velocity magnitude", "Darcy velocity"),
        "velocity",
    ),  # fmt: skip
    "heat_flux": ("Heat flux", ("Total heat flux", "Heat flux"), "heat_flux"),
    "reaction_force": ("Reaction force", ("Reaction force magnitude", "Reaction force"), "force"),
    "electric_field": ("Electric field", ("Electric field magnitude", "Electric field"), None),
    "magnetic_flux_density": (
        "Magnetic flux density",
        ("Magnetic flux density magnitude", "Magnetic flux density"),
        None,
    ),
    "current_density": ("Current density", ("Current density magnitude", "Current density"), None),
    # ADR 0047: a harmonic magnetic field's amplitude and phase per component
    "magnetic_flux_density_amplitude": (
        "Magnetic flux density amplitude",
        ("Magnetic flux density amplitude (all components)", "Magnetic flux density amplitude"),
        None,
    ),
    "magnetic_flux_density_phase": (
        "Magnetic flux density phase",
        ("Phase (vector of angles)", "Phase, °"),
        None,
    ),
    "current_density_amplitude": (
        "Current density amplitude",
        ("Current density amplitude (all components)", "Current density amplitude"),
        None,
    ),
    "lorentz_force_density": (
        "Lorentz force density",
        ("Lorentz force density magnitude", "Lorentz force density"),
        None,
    ),  # ADR 0047: time-averaged, per element
    "current_density_phase": (
        "Current density phase",
        ("Phase (vector of angles)", "Phase, °"),
        None,
    ),
}
TENSORS = {
    "stress": ("Stress", "stress", "pressure"),
    # a shell's mid-surface stress, not its surface stress (OpenCourant, ADR 0090 OC-7)
    "membrane_stress": ("Membrane stress (shells)", "membrane stress", "pressure"),
    "strain": ("Strain", "strain", None),
    "plastic_strain": ("Plastic strain", "plastic strain", None),  # directional plastic strain
}
SCALARS = {
    "plastic_strain_equivalent": ("Equivalent plastic strain", None),
    "temperature": ("Temperature", "temperature"),
    "pressure": ("Pressure", "pressure"),
    "pore_pressure": ("Pore pressure", "pressure"),  # ADR 0111: porous flow
    # ADR 0111: a phase field's order parameter or concentration (0 to 1), and
    # Cahn-Hilliard's chemical potential (J/m³, the free energy's change per content)
    "phase": ("Phase (order parameter or concentration)", None),
    "chemical_potential": ("Chemical potential", None),
    # ADR 0111: a level set's phi (0 outside the tracked phase, 1 inside, 1/2 on it)
    "level_set": ("Level set (1 inside, 0 outside)", None),
    "electric_potential": ("Electric potential", None),
    # ADR 0056: on contacts' source (slave) faces only.
    "contact_pressure": ("Contact pressure", "pressure"),
    "contact_shear": ("Contact frictional stress", "pressure"),
    "contact_gap": ("Contact gap (− penetration)", "length"),
    "contact_sliding": ("Contact sliding distance", "length"),
    "contact_status": ("Contact status (0 open, 1 sliding, 2 sticking)", None),
    # ADR 0066: error estimates, per element
    "error_estimate": ("Error estimate (energy norm)", None),
    "error_ratio": ("Refinement ratio (above 1: refine)", None),
    "error_jump": ("Gradient jump indicator", None),
    # ADR 0047: time-averaged Joule loss per volume (W/m³), per element
    "loss_density": ("Loss density (time-averaged)", None),
    # ADR 0112: radiation transport, per element, each with its relative error (a share)
    "nuclear_heating": ("Nuclear heating", None),
    "nuclear_heating_rel_error": ("Nuclear heating: relative error", None),
    "neutron_flux": ("Neutron flux", None),
    "neutron_flux_rel_error": ("Neutron flux: relative error", None),
    "tritium_production": ("Tritium production", None),  # atoms/(m³·s)
    "tritium_production_rel_error": ("Tritium production: relative error", None),
    # step 4: radiation damage and gas per atom of the material, each per second (SI)
    "dpa_rate": ("Damage rate (dpa/s)", None),
    "dpa_rate_rel_error": ("Damage rate: relative error", None),
    "helium_production": ("Helium production (appm/s)", None),
    "helium_production_rel_error": ("Helium production: relative error", None),
    "hydrogen_production": ("Hydrogen production (appm/s)", None),
    "hydrogen_production_rel_error": ("Hydrogen production: relative error", None),
    # step 5: what an irradiation leaves, a step per time point
    "neutron_fluence": ("Neutron fluence", None),
    "dpa": ("Damage (dpa)", None),
    "helium": ("Helium (appm)", None),
    "hydrogen": ("Hydrogen (appm)", None),
    "activity": ("Activity (Bq/m³)", None),
    "decay_heat": ("Decay heat (W/m³)", None),
    "dose_rate": ("Dose rate (Sv/h)", None),
    "dose_rate_rel_error": ("Dose rate: relative error", None),
}
# Rates also shown per full-power year (a year at full power, 365.25 days): what a
# first wall's life is counted in (ADR 0112 step 4)
FPY_S = 365.25 * 86400.0
PER_FPY = {
    "dpa_rate": "Damage (dpa per full-power year)",
    "helium_production": "Helium production (appm per full-power year)",
    "hydrogen_production": "Hydrogen production (appm per full-power year)",
}
AXES = {"x": "X", "y": "Y", "z": "Z"}
SUFFIXES = {"range": "range", "mean": "mean"}  # fields a range combination makes
PAIRS = {"xx": "X", "yy": "Y", "zz": "Z", "xy": "XY", "yz": "YZ", "zx": "ZX"}
# Component names in a coordinate system's axes (ADR 0049; post/axes.py rotates them).
AXIS_NAMES = {
    "cartesian": {"x": "x′", "y": "y′", "z": "z′"},
    "cylindrical": {"x": "r (radial)", "y": "θ (tangential)", "z": "z (axial)"},
    "spherical": {"x": "r (radial)", "y": "θ (meridional)", "z": "φ (azimuthal)"},
}
PAIR_NAMES = {
    "cartesian": {"xx": "x′", "yy": "y′", "zz": "z′", "xy": "x′y′", "yz": "y′z′", "zx": "z′x′"},
    "cylindrical": {"xx": "r (radial)", "yy": "θ (hoop)", "zz": "z (axial)", "xy": "rθ",
                    "yz": "θz", "zx": "zr"},
    "spherical": {"xx": "r (radial)", "yy": "θ (meridional)", "zz": "φ (hoop)", "xy": "rθ",
                  "yz": "θφ", "zx": "φr"},
}  # fmt: skip


@dataclass(frozen=True)
class Item:
    """One result to show: `key` is "field:what" (what: total, a component, von_mises, ...)."""

    key: str
    label: str
    field: str
    what: str
    group: str
    unit: str | None  # the kind of unit (units.DIMENSIONS), None if shown as stored

    @property
    def components(self) -> bool:
        return self.what not in (
            "total",
            "value",
            "von_mises",
            "equivalent",
            "max_shear",
            "per_fpy",
        )


def catalog(fields: list[tuple[str, str, list[str]]], axes: str | None = None) -> list[Item]:
    """The results a run can show: `fields` are (name, location, components) as stored.
    Whole-model (global) values are not drawn on the mesh and are left out. `axes` (a
    coordinate system's type) names the components along its axes (ADR 0049)."""
    axis_names = AXIS_NAMES.get(axes, AXES)
    pair_names = PAIR_NAMES.get(axes, PAIRS)
    fields = [f for f in fields if f[0] != "displacement_global"]  # the view's warp only
    items: list[Item] = []
    for name, location, comps in fields:
        if location == "global":
            continue
        base, _, word = name.rpartition("_")
        if word in SUFFIXES and base:  # a combination's range or mean (ADR 0025)
            for i in catalog([(base, location, comps)], axes):
                text = f"{i.label} ({SUFFIXES[word]})"
                group = f"{i.group} {SUFFIXES[word]}"
                items.append(Item(f"{name}:{i.what}", text, name, i.what, group, i.unit))
            continue
        if name in VECTORS or (len(comps) == 3 and comps == ["x", "y", "z"]):
            group, (total, prefix), unit = VECTORS.get(
                name, (words(name), (f"{words(name)} magnitude", words(name)), None)
            )
            items.append(Item(f"{name}:total", total, name, "total", group, unit))
            items += [
                Item(f"{name}:{c}", f"{prefix} {axis_names[c]}", name, c, group, unit)
                for c in comps
            ]
        elif len(comps) == 6:
            group, word, unit = TENSORS.get(name, (words(name), name.replace("_", " "), None))
            equivalent = (
                ("von_mises", "Equivalent (von Mises) stress")
                if name == "stress"
                else ("equivalent", f"Equivalent {word}")
            )
            items.append(
                Item(f"{name}:{equivalent[0]}", equivalent[1], name, equivalent[0], group, unit)
            )
            for what, text in (
                ("p1", "Maximum principal"),
                ("p2", "Middle principal"),
                ("p3", "Minimum principal"),
            ):
                items.append(Item(f"{name}:{what}", f"{text} {word}", name, what, group, unit))
            if name == "stress":
                items.append(
                    Item("stress:max_shear", "Maximum shear stress", name, "max_shear", group, unit)
                )
            for c in comps:
                kind = "Normal" if c in ("xx", "yy", "zz") else "Shear"
                items.append(
                    Item(
                        f"{name}:{c}", f"{kind} {word} {pair_names.get(c, c)}", name, c, group, unit
                    )
                )
        else:
            group, unit = SCALARS.get(name, (words(name), None))
            items.append(Item(f"{name}:value", group, name, "value", group, unit))
            if name in PER_FPY:
                items.append(Item(f"{name}:per_fpy", PER_FPY[name], name, "per_fpy", group,
                                  None))  # fmt: skip
    return items


def label_of(key: str) -> str:
    """A listed result's name from its key alone ("stress:von_mises" -> "Equivalent (von
    Mises) stress"), for places that have no run at hand (the tree's probes)."""
    field = key.split(":")[0]
    base = field.removesuffix("_range").removesuffix("_mean")
    if base in VECTORS:
        comps = ["x", "y", "z"]
    elif base in TENSORS:
        comps = ["xx", "yy", "zz", "xy", "yz", "zx"]
    else:
        comps = [""]
    found = next((i for i in catalog([(field, "node", comps)]) if i.key == key), None)
    return found.label if found is not None else words(field)


def words(name: str) -> str:
    """A field name in words: "electric_potential" -> "Electric potential"."""
    text = name.replace("_", " ")
    return text[:1].upper() + text[1:]


def default(items: list[Item]) -> Item | None:
    """What a run shows first: deformation, else temperature, else velocity, else the first."""
    for key in ("displacement:total", "temperature:value", "velocity:total", "stress:von_mises"):
        hit = next((i for i in items if i.key == key), None)
        if hit:
            return hit
    return items[0] if items else None


def compute(item: Item, values: np.ndarray, components: list[str]) -> np.ndarray:
    """The item's value at each node or element, from the field's (n, c) values (SI)."""
    v = np.asarray(values, float)
    if v.ndim == 1:
        v = v[:, None]
    if item.what == "value":
        return v[:, 0]
    if item.what == "per_fpy":
        return v[:, 0] * FPY_S
    if item.what in components:
        return v[:, components.index(item.what)]
    if item.what == "total":
        return np.linalg.norm(v, axis=1)
    xx, yy, zz, xy, yz, zx = (v[:, components.index(c)] for c in PAIRS)
    if item.what == "von_mises":
        return np.sqrt(
            0.5 * ((xx - yy) ** 2 + (yy - zz) ** 2 + (zz - xx) ** 2) + 3 * (xy**2 + yz**2 + zx**2)
        )
    tensors = np.stack(
        [np.stack([xx, xy, zx], -1), np.stack([xy, yy, yz], -1), np.stack([zx, yz, zz], -1)], -2
    )
    finite = np.isfinite(tensors).all(axis=(1, 2))
    principal = np.full((len(v), 3), np.nan)
    principal[finite] = np.linalg.eigvalsh(tensors[finite])[:, ::-1]  # largest first
    if item.what in ("p1", "p2", "p3"):
        return principal[:, int(item.what[1]) - 1]
    if item.what == "max_shear":
        return 0.5 * (principal[:, 0] - principal[:, 2])
    if item.what == "equivalent":
        mean = (xx + yy + zz) / 3
        dev = [xx - mean, yy - mean, zz - mean]
        inner = sum(d**2 for d in dev) + 2 * (xy**2 + yz**2 + zx**2)
        return np.sqrt(2.0 / 3.0 * inner)
    raise KeyError(f"no result '{item.what}' for {item.field}")
