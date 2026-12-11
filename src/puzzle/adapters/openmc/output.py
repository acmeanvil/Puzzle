"""OpenMC's results as Puzzle's (ADR 0112 decision 6): `results.npz` from `openmc_job.py`,
per source particle, made SI at the run's source rate (fixed source: the sources'
strengths; eigenvalue: the step's power over the heating per source neutron) and put on
Puzzle's element ids by centroid.

- `nuclear_heating` (W/m³) and `neutron_flux` (1/(m²·s)) per element, each with
  `<name>_rel_error` (its standard deviation over its mean: 1 where nothing scored);
- `k_eff` (global) and `k_eff_std_dev`, from an eigenvalue step;
- `body_nuclear_heating` (W, global, a component per body: track length) with its
  relative error;
- where tritons are made (step 4: lithium, mostly): `tritium_production` (atoms/(m³·s))
  per element with its relative error, `body_tritium_production` (atoms/s, global, a
  component per body, from track length: right in a thin or dilute body, where the
  mesh's collision estimate scores almost nothing) with its relative error, and with a
  fixed source `tritium_breeding_ratio` (tritons per source neutron) and its standard
  deviation;
- in materials with atoms (step 4: damage and gas in a first wall): `dpa_rate` (NRT
  displacements per atom per second, 0.8 T_dam / (2 E_d) from the damage energy, MT 444),
  `helium_production` and `hydrogen_production` (appm/s: He3 + He4, H1 + H2 + H3, per
  million atoms) per element with relative errors, and `body_dpa_rate`,
  `body_helium_production`, `body_hydrogen_production` (each body's average, track
  length, global) with theirs. No dpa where a material has no displacement threshold;
- each dosimetry reaction (IRDFF-II, global, a component per reaction and body):
  `dosimetry_rate` (reactions per target atom per second: the body's sigma-weighted
  track length over its volume, at the rate) and `dosimetry_cross_section` (m²: the
  flux-averaged sigma, in barns ×1e-28), with `dosimetry_rate_rel_error`;
- an irradiation (step 5): the fields above at full strength as step 1 (time 0), then a
  step per time point of the history and its cooling (value: seconds from the start)
  with what has accumulated, `neutron_fluence` (1/m²), `dpa`, `helium` and `hydrogen`
  (appm), each element's `activity` (Bq/m³) and `decay_heat` (W/m³) from its own
  material in its voxel, and after shutdown `dose_rate` (Sv/h: ICRP-116 effective, AP,
  or ICRP-74's H*(10), the step's `dose`) with its relative error; `total_activity` (Bq)
  and `total_decay_heat` (W) global. With `activated` bodies the activation mesh spans
  their box, and these per-element fields cover the elements in it alone.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from puzzle.adapters.common import InputError
from puzzle.results.model import Field, Results, StepResult

EV = 1.602176634e-19  # J
CM3 = 1e-6  # m³
CM2 = 1e-4  # m²


def _relative(sd: np.ndarray, mean: np.ndarray) -> np.ndarray:
    out = np.ones_like(mean)  # nothing scored: no estimate at all
    np.divide(sd, mean, out=out, where=mean > 0)
    return out


def match(puzzle_cm: np.ndarray, openmc_cm: np.ndarray) -> np.ndarray:
    """For each of OpenMC's mesh elements, the row of Puzzle's element at its centroid;
    InputError unless one to one and within 1e-6 of the model's size."""
    from scipy.spatial import cKDTree

    if len(puzzle_cm) != len(openmc_cm):
        raise InputError(f"OpenMC's tally mesh has {len(openmc_cm)} elements, Puzzle's "
                         f"{len(puzzle_cm)}", code="solver_failed")  # fmt: skip
    dist, rows = cKDTree(puzzle_cm).query(openmc_cm)
    size = float(np.ptp(puzzle_cm, axis=0).max()) or 1.0
    if dist.max() > 1e-6 * size or len(np.unique(rows)) != len(rows):
        raise InputError("OpenMC's tally mesh doesn't match Puzzle's elements one to one "
                         f"(furthest centroid {dist.max():.3g} cm)",
                         code="solver_failed")  # fmt: skip
    return rows


def read(folder: Path) -> Results:
    folder = Path(folder)
    found = folder / "results.npz"
    if not found.is_file():
        raise InputError("OpenMC left no results (results.npz): see the run's log",
                         code="solver_failed")  # fmt: skip
    r = np.load(found)
    mine = np.load(folder / "elements.npz")
    rows = match(mine["centroids"] * 100.0, r["centroids_cm"])
    ids = mine["ids"][rows]
    rate = float(r["rate"][0])
    volume = r["volumes_cm3"] * CM3
    heat, heat_sd = r["heating_eV"], r["heating_eV_sd"]
    flux, flux_sd = r["flux_cm"], r["flux_cm_sd"]
    # Heating: eV per source particle in the element, over its volume, at the rate.
    # Flux: track length (cm) per source particle over the element's volume (cm³) is a
    # fluence per source particle (1/cm²): times 1e4 per m², times the rate.
    fields = {
        "nuclear_heating": heat * EV * rate / volume,
        "nuclear_heating_rel_error": _relative(heat_sd, heat),
        "neutron_flux": flux / r["volumes_cm3"] / CM2 * rate,
        "neutron_flux_rel_error": _relative(flux_sd, flux),
    }
    out = {k: Field(k, "element", [""], ids, v.reshape(-1, 1)) for k, v in fields.items()}
    if "k_eff" in r.files:
        k, sd = (float(x) for x in r["k_eff"])
        out["k_eff"] = Field("k_eff", "global", [""], np.array([0]), np.array([[k]]))
        out["k_eff_std_dev"] = Field("k_eff_std_dev", "global", [""], np.array([0]),
                                     np.array([[sd]]))  # fmt: skip
    if (folder / "spec.json").is_file():
        out.update(_body_heating(folder, r, rate))
    if "tritium" in r.files and float(r["tritium_total"][0]) > 0:
        out.update(_tritium(folder, r, ids, rate, eigen="k_eff" in r.files))
    if "dosimetry_rr" in r.files:
        out.update(_dosimetry(folder, r, rate))
    if "damage_eV" in r.files and "material" in mine.files:
        out.update(_damage(folder, r, mine["material"][rows], ids, rate))
    kind = "eigenvalue" if "k_eff" in r.files else "stationary"
    if "irr_times_s" in r.files:
        steps = [StepResult(1, "irradiation", 0.0, fields=out)]
        steps += _irradiation(folder, r, mine, rows, ids, out)
        return Results("openmc", steps)
    return Results("openmc", [StepResult(1, kind, 0.0, fields=out)])


def _global(name: str, components: list[str], values) -> Field:
    return Field(name, "global", components, np.array([0]), np.array([list(values)], float))


def _tritium(folder: Path, r, ids: np.ndarray, rate: float, eigen: bool) -> dict:
    """Tritium production per element and per body, and the breeding ratio."""
    spec = json.loads((folder / "spec.json").read_text(encoding="utf-8"))
    bodies = [spec["materials"][str(n)].get("body") or str(n) for n in r["body_names"]]
    t, t_sd = r["tritium"], r["tritium_sd"]
    names = list(dict.fromkeys(b.replace(",", " ") for b in bodies))  # bodies of one name
    at = np.array([names.index(b.replace(",", " ")) for b in bodies])  # summed (their errors
    body, body_var = np.zeros(len(names)), np.zeros(len(names))  # as if independent)
    np.add.at(body, at, r["body_tritium"])
    np.add.at(body_var, at, r["body_tritium_sd"] ** 2)
    body_sd = np.sqrt(body_var)
    out = {
        "tritium_production": t / (r["volumes_cm3"] * CM3) * rate,
        "tritium_production_rel_error": _relative(t_sd, t),
    }
    out = {k: Field(k, "element", [""], ids, v.reshape(-1, 1)) for k, v in out.items()}
    out["body_tritium_production"] = _global("body_tritium_production", names, body * rate)
    out["body_tritium_production_rel_error"] = _global(
        "body_tritium_production_rel_error", names, _relative(body_sd, body)
    )
    if not eigen:  # per source neutron: a fixed source's breeding ratio
        tbr, sd = (float(x) for x in r["tritium_total"])
        out["tritium_breeding_ratio"] = _global("tritium_breeding_ratio", [""], [tbr])
        out["tritium_breeding_ratio_std_dev"] = _global("tritium_breeding_ratio_std_dev", [""],
                                                        [sd])  # fmt: skip
    return out


NRT = 0.8  # the NRT model's displacement efficiency: N_d = 0.8 T_dam / (2 E_d)


def _damage(folder: Path, r, material: np.ndarray, ids: np.ndarray, rate: float) -> dict:
    """dpa, helium and hydrogen per element and per body, per atom of the material
    there; nothing when no body has any."""
    names = [str(n) for n in r["body_names"]]
    atoms = dict(zip(names, r["material_atoms_cm3"], strict=True))  # per cm^3
    ed = dict(zip(names, r["material_Ed_eV"], strict=True))
    if not any(float(r[f"body_{k}"].sum()) > 0 for k in ("damage_eV", "helium", "hydrogen")):
        return {}
    n = np.array([atoms.get(str(m), 0.0) for m in material])  # 0 in a void
    e_d = np.array([ed.get(str(m), np.nan) for m in material])
    held = r["volumes_cm3"] * n  # atoms in each element
    per_atom = np.divide(rate, held, out=np.zeros_like(held), where=held > 0)
    dpa = NRT / (2 * np.where(np.isfinite(e_d), e_d, np.inf))  # dpa per eV of damage
    fields = {
        "dpa_rate": (r["damage_eV"] * dpa * per_atom, r["damage_eV_sd"], r["damage_eV"]),
        "helium_production": (r["helium"] * 1e6 * per_atom, r["helium_sd"], r["helium"]),
        "hydrogen_production": (r["hydrogen"] * 1e6 * per_atom, r["hydrogen_sd"], r["hydrogen"]),
    }
    out = {}
    for key, (value, sd, mean) in fields.items():
        out[key] = Field(key, "element", [""], ids, value.reshape(-1, 1))
        out[f"{key}_rel_error"] = Field(f"{key}_rel_error", "element", [""], ids,
                                        _relative(sd, mean).reshape(-1, 1))  # fmt: skip
    # Each body's average: its total over its atoms (bodies of one name together)
    spec = json.loads((folder / "spec.json").read_text(encoding="utf-8"))
    bodies = [(spec["materials"][m].get("body") or m).replace(",", " ") for m in names]
    labels = list(dict.fromkeys(bodies))
    at = np.array([labels.index(b) for b in bodies])
    count = np.array([atoms[m] * spec["materials"][m].get("volume_cm3", 0.0) for m in names])
    e_b = np.array([ed[m] for m in names])
    per_ev = np.where(np.isfinite(e_b), NRT / (2 * np.where(np.isfinite(e_b), e_b, 1.0)), 0.0)
    for key, total, sd, scale, among in (
        ("body_dpa_rate", r["body_damage_eV"] * per_ev, r["body_damage_eV_sd"] * per_ev, 1.0,
         count * np.isfinite(e_b)),
        ("body_helium_production", r["body_helium"], r["body_helium_sd"], 1e6, count),
        ("body_hydrogen_production", r["body_hydrogen"], r["body_hydrogen_sd"], 1e6, count),
    ):  # fmt: skip
        num, var, den = (np.zeros(len(labels)) for _ in range(3))
        np.add.at(num, at, total)
        np.add.at(var, at, sd**2)
        np.add.at(den, at, among)
        mean = np.divide(num * rate * scale, den, out=np.zeros_like(num), where=den > 0)
        out[key] = _global(key, labels, mean)
        out[f"{key}_rel_error"] = _global(f"{key}_rel_error", labels,
                                          _relative(np.sqrt(var), num))  # fmt: skip
    return out


BARN = 1e-28  # m^2


def _dosimetry(folder: Path, r, rate: float) -> dict:
    """Each reaction's rate per target atom and flux-averaged cross section."""
    spec = json.loads((folder / "spec.json").read_text(encoding="utf-8"))
    entries = spec.get("dosimetry", [])
    labels = [d["label"].replace(",", " ") for d in entries]
    volume = np.array([d["volume_cm3"] for d in entries])
    rr, flux = r["dosimetry_rr"], r["dosimetry_flux"]
    # cm b per source particle over cm^3: 1e-24 per target atom per source particle
    per_atom = rr * 1e-24 / volume * rate
    sigma = np.divide(rr, flux, out=np.zeros_like(rr), where=flux > 0) * BARN
    return {
        "dosimetry_rate": _global("dosimetry_rate", labels, per_atom),
        "dosimetry_rate_rel_error": _global("dosimetry_rate_rel_error", labels,
                                            _relative(r["dosimetry_rr_sd"], rr)),
        "dosimetry_cross_section": _global("dosimetry_cross_section", labels, sigma),
    }  # fmt: skip


def _bodies(folder: Path, r) -> tuple[list[str], np.ndarray]:
    """Each body's name (its selections but the part's own, `spec.write`) and, for each
    of OpenMC's materials, which of them it is in: bodies of one name are one."""
    spec = json.loads((folder / "spec.json").read_text(encoding="utf-8"))
    bodies = [(spec["materials"].get(str(n), {}).get("body") or str(n)).replace(",", " ")
              for n in r["body_names"]]  # fmt: skip
    labels = list(dict.fromkeys(bodies))
    return labels, np.array([labels.index(b) for b in bodies], dtype=int)


def _body_heating(folder: Path, r, rate: float) -> dict:
    """Each body's nuclear heating (W): the track-length tally per material, summed by
    body (errors as if independent)."""
    labels, at = _bodies(folder, r)
    power, var = np.zeros(len(labels)), np.zeros(len(labels))
    np.add.at(power, at, r["body_heating_eV"])
    np.add.at(var, at, r["body_heating_eV_sd"] ** 2)
    return {
        "body_nuclear_heating": _global("body_nuclear_heating", labels, power * EV * rate),
        "body_nuclear_heating_rel_error": _global("body_nuclear_heating_rel_error", labels,
                                                  _relative(np.sqrt(var), power)),
    }  # fmt: skip


PSV_CM3_S_TO_SV_H = 1e-12 * 3600.0  # pSv cm^3 per s over cm^3 -> Sv/h


def _voxels(r, centroids_m: np.ndarray) -> np.ndarray:
    """Each element's voxel in OpenMC's bin order (x fastest), by its centroid; -1 for an
    element whose centroid is outside the mesh (round the activated bodies alone)."""
    lo, hi, dims = r["irr_mesh"][:3], r["irr_mesh"][3:6], r["irr_mesh"][6:].astype(int)
    width = (hi - lo) / dims
    at = centroids_m * 100.0
    out_of = np.any((at < lo) | (at > hi), axis=1)
    ijk = np.clip(np.floor((at - lo) / width).astype(int), 0, dims - 1)
    flat = ijk[:, 0] + dims[0] * (ijk[:, 1] + dims[1] * ijk[:, 2])
    near = r["irr_voxel_centroids_cm"][flat]
    inside = ~out_of
    if inside.any() and np.abs(near[inside] - at[inside]).max() > 0.5 * width.max() * (1 + 1e-9):
        raise InputError("an irradiation's voxels don't line up with the elements",
                         code="solver_failed")  # fmt: skip
    return np.where(out_of, -1, flat)


def _irradiation(folder: Path, r, mine, rows, ids, base: dict) -> list:
    """A step per time point after the start: accumulated damage, activation and dose."""
    spec = json.loads((folder / "spec.json").read_text(encoding="utf-8"))
    irr = spec["irradiation"]
    times = r["irr_times_s"]
    steps, shares = np.array(irr["timesteps_s"]), np.array(irr["shares"])
    full = np.concatenate([[0.0], np.cumsum(steps * shares)])  # s at full strength so far
    voxel = _voxels(r, mine["centroids"][rows])
    keep = voxel >= 0  # elements in the activation mesh
    full_ids, ids, voxel, rows = ids, ids[keep], voxel[keep], rows[keep]
    none = np.array([""] * len(ids))
    material = mine["material"][rows] if "material" in mine.files else none
    pairs = zip(r["irr_elem"], r["irr_material"], strict=True)
    where = {(int(v), str(m)): k for k, (v, m) in enumerate(pairs)}  # (voxel, material)
    mine_pairs = zip(voxel, material, strict=True)
    region = np.array([where.get((int(v), str(m)), -1) for v, m in mine_pairs])
    has = region >= 0
    per_m3 = np.where(has, 1e6 / r["irr_volume_cm3"][np.maximum(region, 0)], 0.0)
    dose_at = {}
    if "irr_dose" in r.files:
        dose_at = {int(t): i for i, t in enumerate(irr["cooling_indices"])}
    accumulate = {"neutron_flux": "neutron_fluence", "dpa_rate": "dpa",
                  "helium_production": "helium", "hydrogen_production": "hydrogen"}  # fmt: skip
    out = []
    for t in range(1, len(times)):
        fields = {}
        for rate_name, name in accumulate.items():
            if rate_name in base:
                fields[name] = Field(name, "element", [""], full_ids,
                                     base[rate_name].values * full[t])  # fmt: skip
        act = np.where(has, r["irr_activity_Bq"][t][np.maximum(region, 0)], 0.0) * per_m3
        heat = np.where(has, r["irr_heat_W"][t][np.maximum(region, 0)], 0.0) * per_m3
        fields["activity"] = Field("activity", "element", [""], ids, act.reshape(-1, 1))
        fields["decay_heat"] = Field("decay_heat", "element", [""], ids, heat.reshape(-1, 1))
        fields["total_activity"] = _global("total_activity", [""],
                                           [float(r["irr_activity_Bq"][t].sum())])  # fmt: skip
        fields["total_decay_heat"] = _global("total_decay_heat", [""],
                                             [float(r["irr_heat_W"][t].sum())])  # fmt: skip
        if t in dose_at:
            i = dose_at[t]
            dose, sd = r["irr_dose"][i][voxel], r["irr_dose_sd"][i][voxel]
            rate = dose / r["irr_voxel_cm3"][voxel] * PSV_CM3_S_TO_SV_H
            fields["dose_rate"] = Field("dose_rate", "element", [""], ids, rate.reshape(-1, 1))
            fields["dose_rate_rel_error"] = Field("dose_rate_rel_error", "element", [""], ids,
                                                  _relative(sd, dose).reshape(-1, 1))  # fmt: skip
        out.append(StepResult(t + 1, "irradiation", float(times[t]), fields=fields))
    return out
