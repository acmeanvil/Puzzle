"""An OpenMC run from Puzzle's files (ADR 0112 step 2), in OpenMC's own Python without
Puzzle: `spec.py` copies this file into the run folder beside `spec.json`.

    python openmc_job.py spec.json

1. DAGMC: MOAB writes `dagmc/dagmc.h5m` from Puzzle's facets (`dagmc_h5m_job.py`, copied
   beside this), each volume a material `v<id>`; DAGMC's check_watertight must pass.
2. The model: materials from compositions (elements expanded on the library actually
   read), the DAGMC universe in a vacuum box round it and the sources, the nuclear data
   from the library (and its fill: an index of both, the library first).
3. Tallies: heating (all particles: photons pass theirs to electrons and positrons),
   neutron flux and tritium production (H3-production, step 4) on Puzzle's own mesh
   (libMesh reading `tally_mesh.e`, collision estimator), and the heating and tritium
   production in each volume (track length: right in a thin or dilute body too).
4. `results.npz`: each mesh element's centroid (cm), volume (cm³), heating (eV), flux
   (cm) and tritons per source particle with their standard deviations, each volume's
   heating and tritons, and k_eff; `openmc.json`: what ran (versions, libraries and their
   checksums, facets) and the normalisation, which `output.py` applies.
Prints "RESULT {json}" last.
"""

import json
import re
import sys
from pathlib import Path

import numpy as np

EV = 1.602176634e-19  # J
# Neutron scores on the mesh (collision) and per body (track length), read back by
# position: the statepoint renames some ("H3-production" comes back "(n,Xt)").
# Damage energy (MT 444, eV) makes NRT dpa; helium is He3 + He4, hydrogen H1 + H2 + H3.
REACTIONS = ["H3-production", "damage-energy", "He3-production", "He4-production",
             "H1-production", "H2-production"]  # fmt: skip


def cross_sections(spec, work):
    """The library's index (this machine's path, else the container's mount); with a fill,
    an index of both in `work`, the library's entries first and the fill's for the rest."""
    import openmc.data

    paths = []
    for lib in spec["libraries"]:
        for p in (lib["host"], lib["container"]):
            if Path(p).is_file():
                paths.append(Path(p))
                break
        else:
            raise SystemExit(f"ERROR: nuclear data {lib['id']} not found at {lib['container']} "
                             "(not mounted into the run?)")  # fmt: skip
    if len(paths) == 1:
        return paths[0]
    merged = openmc.data.DataLibrary()
    seen = set()
    for path in paths:
        lib = openmc.data.DataLibrary.from_xml(path)
        for entry in lib.libraries:
            key = (entry["type"], tuple(entry["materials"]))
            if entry["type"] == "neutron" and set(entry["materials"]) & seen:
                continue
            if key in seen:
                continue
            seen.add(key)
            seen.update(entry["materials"] if entry["type"] == "neutron" else ())
            merged.libraries.append(dict(entry, path=str(Path(entry["path"]).resolve())))
    out = work / "cross_sections.xml"
    merged.export_to_xml(out)
    return out


def material(name, m):
    import openmc

    mat = openmc.Material(name=name)
    kind = "wo" if m["basis"] == "weight" else "ao"
    target = m.get("enrichment_target") or "U235"
    symbol = target.rstrip("0123456789")
    for what, comp, fraction in m["components"]:
        if what == "nuclide":
            mat.add_nuclide(comp, fraction, percent_type=kind)
        elif m.get("enrichment") and comp == symbol:
            mat.add_element(
                comp,
                fraction,
                percent_type=kind,
                enrichment=m["enrichment"],
                enrichment_target=target,
                enrichment_type="wo" if m["enrichment_type"] == "weight" else "ao",
            )
        else:
            mat.add_element(comp, fraction, percent_type=kind)
    mat.set_density("g/cm3", m["density_g_cm3"])
    for table in m.get("thermal_scattering", ()):  # step 6: bound atoms' S(alpha, beta)
        mat.add_s_alpha_beta(table)
    if m.get("temperature_K"):
        mat.temperature = m["temperature_K"]
    return mat


def energy(s):
    import openmc.stats as st

    kind = s["spectrum"]
    if kind == "monoenergetic":
        return st.Discrete([s["E_eV"]], [1.0])
    if kind == "dt":  # D + T -> n + He4: 14.08 MeV, broadened (Muir)
        return st.muir(e0=14.08e6, m_rat=5.0, kt=s["kT_eV"])
    if kind == "dd":  # D + D -> n + He3: 2.45 MeV
        return st.muir(e0=2.45e6, m_rat=4.0, kt=s["kT_eV"])
    if kind == "watt":  # U-235 thermal fission (OpenMC's own example values)
        return st.Watt(a=0.988e6, b=2.249e-6)
    if kind == "maxwell":
        return st.Maxwell(theta=s["kT_eV"])
    raise SystemExit(f"ERROR: unknown spectrum {kind}")


def plasmas(spec, info):
    """Each plasma source built (openmc-plasma-source), its own neutron rate set as its
    strength (n/s) in the spec; its fusion power and volume recorded."""
    import openmc_plasma_source as ops

    built = {}
    for i, s in enumerate(spec["sources"]):
        if s["kind"] != "plasma":
            continue
        made = ops.tokamak_source(**s["params"])
        built[i] = made.source
        s["strength"] = float(made.source.strength)
        info.setdefault("plasma", []).append({
            "neutrons_per_s": s["strength"], "fusion_power_MW": float(made.fusion_power),
            "volume_m3": float(made.plasma_volume), "openmc_plasma_source": ops.__version__,
        })  # fmt: skip
    return built


def table_sources(s, work, space, share, extra):
    """A tabulated source (spec["sources"][i]["table"]): one source per angle band about
    its axis, uniform in cos(theta) and phi within it, its spectrum the band's row as a
    histogram, its strength the band's share of `share`."""
    import h5py
    import openmc
    import openmc.stats as st

    with h5py.File(work / s["table"], "r") as h5:
        e, theta, y = (np.asarray(h5[k][()], float) for k in ("energy_bins", "theta_bins",
                                                              "yields"))  # fmt: skip
    axis = np.asarray(s["axis"], float)
    # a direction square to the axis, for phi's reference (its value doesn't matter: phi
    # is uniform over the whole turn)
    other = np.eye(3)[int(np.argmin(np.abs(axis)))]
    ref = np.cross(axis, other)
    ref /= np.linalg.norm(ref)
    band = y.sum(axis=1)
    out = []
    for i in np.flatnonzero(band > 0):
        mu = st.Uniform(float(np.cos(theta[i + 1])), float(np.cos(theta[i])))
        angle = st.PolarAzimuthal(mu, st.Uniform(0.0, 2 * np.pi), reference_uvw=axis.tolist(),
                                  reference_vwu=ref.tolist())  # fmt: skip
        spectrum = st.Tabular(e, np.append(y[i] / band[i], 0.0), interpolation="histogram")
        strength = share * band[i] / band.sum()
        out.append(openmc.IndependentSource(space=space, angle=angle, energy=spectrum,
                                            strength=strength, **extra))  # fmt: skip
    return out


def sources(spec, mats, lo, hi, built=None, work=None):
    import openmc
    import openmc.stats as st

    out = []
    # Each source's share of the whole: OpenMC multiplies fixed-source tallies by the
    # strengths' sum (0.15.3), and the results here are per source particle.
    total = sum(s["strength"] for s in spec["sources"])
    for i, s in enumerate(spec["sources"]):
        if s["kind"] == "plasma":
            plasma = built[i]
            plasma.strength = s["strength"] / total
            out.append(plasma)
            continue
        if s["kind"] == "point":
            space, extra = st.Point(s["at"]), {}
        else:
            space = st.Box(*s["box"])
            extra = {"constraints": {"domains": [mats[n] for n in s["materials"]]}}
        if s["spectrum"] == "table":
            out += table_sources(s, work, space, s["strength"] / total, extra)
            continue
        out.append(openmc.IndependentSource(space=space, angle=st.Isotropic(), energy=energy(s),
                                            strength=s["strength"] / total, **extra))  # fmt: skip
    if not out:  # eigenvalue with no source given: start in the fissionable material
        out.append(openmc.IndependentSource(space=st.Box(lo, hi),
                                            constraints={"fissionable": True}))  # fmt: skip
    return out


def atoms(mats, spec):
    """Each material's atoms per cm³ and its displacement threshold (eV): the material's
    own, else its elements' (spec["displacement_eV"]) averaged by atoms, NaN when under
    95 % of its atoms have one (no dpa there)."""
    table = spec.get("displacement_eV", {})
    out = {}
    for name, mat in mats.items():
        dens = mat.get_nuclide_atom_densities()  # atoms per barn-cm
        n = float(sum(dens.values()))
        given = spec["materials"][name].get("Ed_eV")
        if given:
            ed = float(given)
        else:
            symbol = {k: re.match(r"[A-Z][a-z]?", k).group(0) for k in dens}  # Am242_m1: Am
            known = {k: v for k, v in dens.items() if symbol[k] in table}
            share = sum(known.values()) / n if n else 0.0
            ed = (sum(v * table[symbol[k]] for k, v in known.items())
                  / sum(known.values())) if share >= 0.95 else float("nan")  # fmt: skip
        out[name] = (n * 1e24, ed)
    return out


def dosimetry_tallies(spec, mats, neutron):
    """Each dosimetry reaction (step 4): the neutron track length in its body's materials
    weighted by IRDFF-II's sigma(E) (an EnergyFunctionFilter, b), and unweighted."""
    import openmc

    out = []
    for i, d in enumerate(spec.get("dosimetry", [])):
        where = openmc.MaterialFilter([mats[n] for n in d["materials"]])
        response = openmc.EnergyFunctionFilter(d["energy_eV"], d["sigma_b"])
        response.interpolation = d["interpolation"]
        for name, filters in ((f"dosimetry {i}", [where, neutron, response]),
                              (f"dosimetry flux {i}", [where, neutron])):  # fmt: skip
            t = openmc.Tally(name=name)
            t.filters, t.scores = filters, ["flux"]
            out.append(t)
    return out


def dosimetry_results(spec, sp):
    """Per reaction, over its body: sigma-weighted track length (cm b) and track length
    (cm) per source particle, with standard deviations (the body's materials summed)."""
    rows = {"dosimetry_rr": [], "dosimetry_rr_sd": [], "dosimetry_flux": [],
            "dosimetry_flux_sd": []}  # fmt: skip
    for i, _ in enumerate(spec.get("dosimetry", [])):
        for key, name in (("dosimetry_rr", f"dosimetry {i}"),
                          ("dosimetry_flux", f"dosimetry flux {i}")):  # fmt: skip
            t = sp.get_tally(name=name)
            rows[key].append(float(t.mean.sum()))
            rows[key + "_sd"].append(float(np.sqrt((t.std_dev**2).sum())))
    return {k: np.array(v, float) for k, v in rows.items()} if rows["dosimetry_rr"] else {}


# H*(10) per photon fluence (pSv cm2), ICRP-74 table A.21, at 10 keV to 10 MeV (eV)
H10_EV = 1e6 * np.array([0.01, 0.015, 0.02, 0.03, 0.04, 0.05, 0.06, 0.08, 0.1, 0.15, 0.2,
                         0.3, 0.4, 0.5, 0.6, 0.8, 1.0, 1.5, 2.0, 3.0, 4.0, 5.0, 6.0, 8.0,
                         10.0])  # fmt: skip
H10_PSV_CM2 = np.array([0.061, 0.83, 1.05, 0.81, 0.64, 0.55, 0.51, 0.53, 0.61, 0.89, 1.20,
                        1.80, 2.38, 2.93, 3.44, 4.38, 5.20, 6.90, 8.60, 11.1, 13.4, 15.5,
                        17.6, 21.6, 25.6])  # fmt: skip


def dose_function(kind):
    """The photon dose per fluence (eV, pSv cm2): ICRP-116's effective dose (AP), or
    ICRP-74's ambient dose equivalent H*(10)."""
    import openmc.data

    if kind == "ambient":
        return H10_EV, H10_PSV_CM2
    return openmc.data.dose_coefficients("photon", "AP")


def reduced_chain(path, mats, depth, work):
    """The chain cut to what the materials' nuclides reach in `depth` steps (decay or
    reaction), written to the run; the chain itself for depth 0."""
    import openmc.deplete

    if not depth:
        return path, None
    chain = openmc.deplete.Chain.from_xml(path)
    start = sorted({n for m in mats.values() for n in m.get_nuclides()} & set(chain.nuclide_dict))
    cut = chain.reduce(start, level=int(depth))
    out = work / "chain_reduced.xml"
    cut.export_to_xml(out)
    return str(out), {"nuclides": len(cut.nuclides), "of": len(chain.nuclides), "depth": depth}


def fast_collapse(info):
    """OpenMC 0.15.3's flux mode collapses each region's multigroup flux with the cross
    sections in a session of its own (`MicroXS.from_multigroup_flux`), reloading the
    library each time: days at 30,000 regions. Its result is linear in the flux, so each
    (nuclide, reaction)'s rate for a unit flux in each group is found once (the same
    `collapse_rate`) and every region's is a dot product with its own spectrum: the same
    numbers. Patches the class method for this run; `info` gets the table's size."""
    import openmc.lib
    from openmc.deplete import microxs as mx
    from openmc.mgxs import GROUP_STRUCTURES

    cache = {}

    def table(energies, chain_file, temperature, nuclides, reactions):
        chain = mx._get_chain(chain_file)
        with_data = mx._get_nuclides_with_data(mx._find_cross_sections(model=None))
        names = nuclides or [n.name for n in chain.nuclides]
        reactions = chain.reactions if reactions is None else reactions
        mts = [mx.REACTION_MT[r] for r in reactions]
        groups = len(energies) - 1
        out = np.zeros((len(names), len(mts), groups))
        unit = np.eye(groups)
        for i, name in enumerate(names):
            if name not in with_data:
                continue
            nuc = openmc.lib.load_nuclide(name) or openmc.lib.nuclides[name]
            for j, mt in enumerate(mts):
                out[i, j] = [nuc.collapse_rate(mt, temperature, energies, unit[g])
                             for g in range(groups)]  # fmt: skip
        info["collapse_table"] = list(out.shape)
        return names, list(reactions), out

    @classmethod
    def from_multigroup_flux(cls, energies, multigroup_flux, chain_file=None,
                             temperature=293.6, nuclides=None, reactions=None,
                             **init_kwargs):  # fmt: skip
        if isinstance(energies, str):
            energies = GROUP_STRUCTURES[energies]
        key = (tuple(energies), str(chain_file), temperature, tuple(nuclides or ()),
               None if reactions is None else tuple(reactions))  # fmt: skip
        if key not in cache:
            if openmc.lib.is_initialized:
                cache[key] = table(energies, chain_file, temperature, nuclides, reactions)
            else:
                with openmc.lib.TemporarySession(**init_kwargs):
                    cache[key] = table(energies, chain_file, temperature, nuclides,
                                       reactions)  # fmt: skip
        names, rx, t = cache[key]
        flux = np.asarray(multigroup_flux, float)
        total = flux.sum()
        rates = t @ (flux / total) if total > 0 else np.zeros(t.shape[:2])
        return cls(rates[:, :, None], names, rx)

    mx.MicroXS.from_multigroup_flux = from_multigroup_flux


PHOTON_BATCH = 4  # cooling times per decay-photon process
R2S_IDS = 9001  # the dose tally's and the voxel mesh's: the same in every process


def r2s_models(spec, work, geometry, mats, settings, lo, hi, cooling_geometry=None,
               reuse=False):  # fmt: skip
    """The R2S manager's models: the voxel mesh, the neutron model and the photon model
    with its dose tally (`irradiate`, and each decay-photon process with `reuse`, the
    chain cut already written)."""
    import openmc
    import openmc.deplete

    irr = spec["irradiation"]
    irr["chain"] = next(
        p for p in (irr["chain_host"], irr["chain_container"]) if Path(p).is_file()
    )  # this machine's path, else the mount
    if reuse and irr.get("chain_depth") and (work / "chain_reduced.xml").is_file():
        irr["chain"], cut = str(work / "chain_reduced.xml"), None
    else:
        irr["chain"], cut = reduced_chain(irr["chain"], mats, irr.get("chain_depth", 0), work)
    irr.setdefault("photon_particles", spec["particles"])
    openmc.config["chain_file"] = irr["chain"]  # decay photons read their data there
    if irr.get("box_cm"):  # the activated bodies' box, a hair wider
        lo, hi = (np.asarray(b, float) for b in irr["box_cm"])
        pad = 1e-6 * float((hi - lo).max())
        lo, hi = lo - pad, hi + pad
    size = hi - lo
    voxel = irr["voxel_cm"] or float(size.max()) / 20.0
    dims = [max(1, int(np.ceil(x / voxel))) for x in size]
    mesh = openmc.RegularMesh(mesh_id=R2S_IDS)
    mesh.lower_left, mesh.upper_right, mesh.dimension = lo.tolist(), hi.tolist(), dims
    total = float(sum(s["strength"] for s in spec["sources"]))  # n/s at full strength
    neutron = openmc.Model(geometry, openmc.Materials(mats.values()), copy_settings(settings))
    neutron.settings.photon_transport = False
    photon_settings = copy_settings(settings)
    photon_settings.photon_transport = True
    photon_settings.particles = irr["photon_particles"]
    # A voxel's decay photons are sampled across it and kept where its material is: a thin
    # wall fills a small share of a voxel, below OpenMC's default 5 % acceptance
    photon_settings.source_rejection_fraction = 1e-6
    dose = openmc.Tally(tally_id=R2S_IDS, name="dose")
    energies, coefficients = dose_function(irr.get("dose", "effective"))  # eV, pSv cm2
    dose.filters = [openmc.MeshFilter(mesh), openmc.ParticleFilter(["photon"]),
                    openmc.EnergyFunctionFilter(energies, coefficients)]  # fmt: skip
    dose.scores, dose.estimator = ["flux"], "tracklength"  # voids too
    # Removed bodies (a different geometry): R2S drops the decay photons of each (voxel,
    # material) missing from it, and the photons fly through the space left
    photon = openmc.Model(cooling_geometry or geometry, openmc.Materials(mats.values()),
                          photon_settings, openmc.Tallies([dose]))  # fmt: skip
    return irr, mesh, dims, voxel, size, cut, total, neutron, photon


def ray_samples(irr, dims):
    """Each (voxel, material)'s volume by ray tracing: some 20 rays across a voxel each
    way, so a thin wall's share of a voxel (what its activity is divided by) is good."""
    return irr["ray_samples"] or 3 * (20 * max(dims)) ** 2


def irradiate(spec, work, geometry, mats, settings, lo, hi, info, cooling_geometry=None):
    """An irradiation (step 5) through OpenMC's R2S manager: a regular voxel mesh over
    the model (or the activated bodies' box), a neutron transport for each (voxel,
    material)'s flux in CCFE-709's groups (the cross sections collapsed with it,
    `fast_collapse`), the activation of each
    (voxel, material) under the history then its cooling, and with the shutdown dose a
    decay-photon transport at each cooling time (on `cooling_geometry`, the removed
    bodies void, when there is one), the photon fluence on the voxels weighted by the
    dose function (`dose_function`). Returns arrays for results.npz, prefixed "irr_".

    The decay photons run `PHOTON_BATCH` cooling times to a process of their own
    (`photons`, this script with `--photons=`): OpenMC 0.15.3's loop over them grows by
    some 5.6 GB a time at 35,000 regions and keeps it, past 97 GB at FNG-ITER campaign
    2's 19 times."""
    import gc
    import subprocess

    import openmc
    import openmc.deplete

    irr, mesh, dims, voxel, size, cut, total, neutron, photon = r2s_models(
        spec, work, geometry, mats, settings, lo, hi, cooling_geometry)  # fmt: skip
    lo, hi = np.asarray(mesh.lower_left, float), np.asarray(mesh.upper_right, float)  # the box's
    fast_collapse(info)
    r2s = openmc.deplete.R2SManager(neutron, mesh, photon)
    steps, shares = irr["timesteps_s"], irr["shares"]
    print(f"PROGRESS irradiation: {dims[0]}x{dims[1]}x{dims[2]} voxels of {voxel:.3g} cm, "
          f"{len(steps)} steps, chain {Path(irr['chain']).name}", flush=True)  # fmt: skip
    out = r2s.run(
        steps, [share * total for share in shares], timestep_units="s",
        photon_time_indices=[],  # each batch of cooling times in its own process, below
        output_dir=work / "r2s", chain_file=irr["chain"],
        # each region's flux in CCFE-709's groups, the cross sections collapsed with it
        # (`fast_collapse`): "direct" tallies every chain nuclide's reactions in every
        # region, past 100 GB (and many hours) at FNG-ITER's 30,000 regions
        micro_kwargs={"energies": "CCFE-709", "reaction_rate_mode": "flux"},
        mat_vol_kwargs={"n_samples": ray_samples(irr, dims)},
    )  # fmt: skip
    cooling = list(irr["cooling_indices"]) if irr["shutdown_dose"] else []
    if cooling:
        del r2s
        gc.collect()
        for at in range(0, len(cooling), PHOTON_BATCH):
            batch = cooling[at : at + PHOTON_BATCH]
            print(f"PROGRESS decay photons: cooling times {at + 1}-{at + len(batch)} of "
                  f"{len(cooling)}", flush=True)  # fmt: skip
            done = subprocess.run([sys.executable, str(Path(__file__).resolve()),
                                   str(work / "spec.json"),
                                   "--photons=" + ",".join(str(t) for t in batch)])  # fmt: skip
            if done.returncode != 0:
                raise SystemExit(f"ERROR: the decay photons at cooling steps {batch} failed "
                                 f"(exit {done.returncode})")  # fmt: skip
        r2s = openmc.deplete.R2SManager(neutron, mesh, photon)
        r2s.load_results(work / "r2s")
    mmv = r2s.results["mesh_material_volumes"]
    act_mats = r2s.results["activation_materials"]
    results = r2s.results["depletion_results"]
    names = {m.id: n for n, m in mats.items()}
    elem, mat_name, volume = [], [], []
    for m in act_mats:  # "Element <voxel>, Material <id>"
        voxel_index, mat_id = (int(x.split()[-1]) for x in m.name.split(","))
        elem.append(voxel_index)
        mat_name.append(names.get(mat_id, ""))
        volume.append(float(m.volume))
    times = np.asarray(results.get_times(time_units="s"), float)
    activity = np.zeros((len(times), len(act_mats)))
    heat = np.zeros_like(activity)
    for t in range(len(times)):
        for k, m in enumerate(act_mats):
            now = results[t].get_material(str(m.id))
            now.volume = m.volume
            activity[t, k] = now.get_activity(units="Bq")
            heat[t, k] = now.get_decay_heat(units="W")
    arrays = {
        "irr_times_s": times, "irr_voxel_centroids_cm": np.asarray(mesh.centroids).reshape(
            -1, 3, order="F"),  # OpenMC's bin order: x fastest
        "irr_voxel_cm3": np.full(int(np.prod(dims)), float(np.prod(size / np.array(dims)))),
        "irr_mesh": np.array([*lo, *hi, *dims], float),
        "irr_elem": np.array(elem, int), "irr_material": np.array(mat_name),
        "irr_volume_cm3": np.array(volume), "irr_activity_Bq": activity, "irr_heat_W": heat,
    }  # fmt: skip
    if irr["shutdown_dose"]:
        rows, sds = [], []
        for t in irr["cooling_indices"]:
            (tally,) = r2s.results["photon_tallies"][t]
            rows.append(np.asarray(tally.mean).ravel())
            sds.append(np.asarray(tally.std_dev).ravel())
        arrays["irr_dose"] = np.array(rows)  # pSv cm3 per s (strengths are photons/s)
        arrays["irr_dose_sd"] = np.array(sds)
    info["irradiation"] = {"voxels": dims, "voxel_cm": voxel, "activation_regions":
                           len(act_mats), "output": str(out), "mesh_material_volumes":
                           int(mmv.num_elements), "dose": irr.get("dose", "effective"),
                           "box_cm": [lo.tolist(), hi.tolist()], "chain_reduced": cut,
                           "removed_volumes": irr.get("removed", []),
                           "collapse_table": info.pop("collapse_table", None)}  # fmt: skip
    return arrays


def photons(spec, work, geometry, mats, settings, lo, hi, cooling_geometry, indices):
    """The decay-photon transports at cooling steps `indices`, in this process alone
    (`irradiate`): R2S's saved neutron and activation results loaded, the photon model's
    volume fractions the first process's (`r2s/photon_transport/mesh_material_volumes.npz`),
    each time's statepoint in `r2s/photon_transport/time_<n>`."""
    import openmc
    import openmc.deplete

    irr, mesh, dims, *_, neutron, photon = r2s_models(
        spec, work, geometry, mats, settings, lo, hi, cooling_geometry, reuse=True)  # fmt: skip
    openmc.config["chain_file"] = irr["chain"]
    r2s = openmc.deplete.R2SManager(neutron, mesh, photon)
    r2s.load_results(work / "r2s")
    saved = work / "r2s" / "photon_transport" / "mesh_material_volumes.npz"
    if saved.is_file():  # removed bodies: worked out once, by the first process
        volumes = openmc.MeshMaterialVolumes.from_npz(saved)
        mesh.material_volumes = lambda *args, **kwargs: volumes
    r2s.step3_photon_transport(indices, None, work / "r2s" / "photon_transport",
                               mat_vol_kwargs={"n_samples": ray_samples(irr, dims)})  # fmt: skip


def copy_settings(settings):
    import copy

    return copy.deepcopy(settings)


def padding(spec, lo, hi):
    """The vacuum box's distance from the DAGMC model (cm): every point source inside."""
    pad = 1.0
    for s in spec["sources"]:
        if s["kind"] == "point":
            p = np.asarray(s["at"])
            outside = np.maximum(np.maximum(lo - p, p - hi), 0.0)
            pad = max(pad, float(outside.max()) + 1.0)
    return pad


def cooling_geometry(spec, work, lo, hi, reflecting, reuse=False):
    """Removed bodies void for the cooling: a second .h5m without them (written once; a
    decay-photon process `reuse`s it), or None when nothing is removed."""
    import openmc

    volumes = spec["irradiation"].get("volumes_cooling")
    if not volumes:
        return None
    h5m = work / "dagmc" / "dagmc_cooling.h5m"
    if not (reuse and h5m.is_file()):
        import dagmc_h5m_job

        h5m = dagmc_h5m_job.write_h5m(work / "dagmc", volumes, filename="dagmc_cooling.h5m",
                                      reflecting=reflecting)  # fmt: skip
    dag = openmc.DAGMCUniverse(str(h5m), auto_geom_ids=True)
    pad = padding(spec, lo, hi)
    return openmc.Geometry(dag if reflecting else dag.bounded_universe(padding_distance=pad))


def main(argv):
    import openmc

    spec_path = Path(argv[0]).resolve()
    xml_only = "--xml" in argv[1:]  # step 6: the model for Cardinal, which runs it itself
    batch = next((a.split("=", 1)[1] for a in argv[1:] if a.startswith("--photons=")), None)
    work = spec_path.parent
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    sys.path.insert(0, str(work))
    import dagmc_h5m_job

    libraries = [{k: lib[k] for k in ("id", "checksum")} for lib in spec["libraries"]]
    info = {"openmc": openmc.__version__, "facets": spec["facets"], "libraries": libraries}
    reflecting = spec.get("reflecting", ())
    if xml_only or batch is not None:  # Cardinal's image has no pymoab: the .h5m was built
        h5m = work / "dagmc" / "dagmc.h5m"  # and checked beside (or by the first process)
    else:
        h5m = dagmc_h5m_job.write_h5m(work / "dagmc", spec["volumes"], reflecting=reflecting)
        sealed = dagmc_h5m_job.check(h5m)
        info["watertight"] = sealed
        if sealed["watertight"] is False:
            raise SystemExit(f"ERROR: DAGMC finds the geometry leaky: {sealed['check']}")
        print("PROGRESS DAGMC model written and watertight", flush=True)

    xs = cross_sections(spec, work)
    openmc.config["cross_sections"] = str(xs)  # before elements expand: on this library
    mats = {name: material(name, m) for name, m in spec["materials"].items()}
    built = plasmas(spec, info)
    dag = openmc.DAGMCUniverse(str(h5m), auto_geom_ids=True)
    lo, hi = (np.asarray(b) for b in dag.bounding_box)
    if reflecting:  # every outer face a mirror (spec._reflecting): nothing leaves
        geometry = openmc.Geometry(dag)
    else:
        geometry = openmc.Geometry(dag.bounded_universe(padding_distance=padding(spec, lo, hi)))

    settings = openmc.Settings()
    settings.run_mode = spec["mode"]
    settings.particles = spec["particles"]
    settings.batches = spec["batches"]
    if spec["mode"] == "eigenvalue":
        settings.inactive = spec["inactive"]
    settings.seed = spec["seed"]
    settings.photon_transport = spec["photon_transport"]
    settings.source = sources(spec, mats, lo, hi, built, work)
    settings.output = {"tallies": False}
    if any(m.get("temperature_K") for m in spec["materials"].values()):
        # step 6: bodies' temperatures, the library's between them interpolated
        settings.temperature = {"method": "interpolation", "default": 294.0}
    if xml_only:  # Cardinal sets the temperatures, adds the tallies and runs it
        settings.temperature = {"method": "interpolation", "default": 294.0,
                                "range": [250.0, 2500.0]}  # fmt: skip
        materials = openmc.Materials(mats.values())
        materials.cross_sections = str(xs)
        openmc.Model(geometry, materials, settings).export_to_xml(work)
        (work / "openmc.json").write_text(json.dumps(info, indent=1), encoding="utf-8")
        print("RESULT " + json.dumps(info), flush=True)
        return 0

    if batch is not None:  # a batch of decay-photon transports (`irradiate`)
        cooling = cooling_geometry(spec, work, lo, hi, reflecting, reuse=True)
        photons(spec, work, geometry, mats, settings, lo, hi, cooling,
                [int(t) for t in batch.split(",")])  # fmt: skip
        return 0

    umesh = openmc.UnstructuredMesh(
        str(work / spec["tally_mesh"]), library="libmesh", length_multiplier=100.0
    )  # Puzzle's metres -> cm
    # With photons followed, their energy goes to electrons and positrons, which deposit
    # it: total heating, no particle filter (step 0). Without, heating-local puts the
    # photons' energy where they are born.
    score = "heating" if spec["photon_transport"] else "heating-local"
    neutron = openmc.ParticleFilter(["neutron"])
    t_heat = openmc.Tally(name="mesh heating")
    t_heat.filters = [openmc.MeshFilter(umesh)]
    t_heat.scores = [score]
    t_heat.estimator = "collision"  # libMesh tallies: collision only
    t_flux = openmc.Tally(name="mesh flux")
    t_flux.filters = [openmc.MeshFilter(umesh), neutron]
    t_flux.scores = ["flux", *REACTIONS]
    t_flux.estimator = "collision"
    order = list(mats)
    t_body = openmc.Tally(name="volume heating")
    t_body.filters = [openmc.MaterialFilter([mats[n] for n in order])]
    t_body.scores = [score]
    t_react = openmc.Tally(name="volume reactions")  # neutrons' alone, as on the mesh
    t_react.filters = [openmc.MaterialFilter([mats[n] for n in order]), neutron]
    t_react.scores = list(REACTIONS)
    t_bred = openmc.Tally(name="tritium")  # the whole model's: its own error, not a sum's
    t_bred.scores = ["H3-production"]
    tallies = [t_heat, t_flux, t_body, t_react, t_bred, *dosimetry_tallies(spec, mats, neutron)]
    model = openmc.Model(geometry, openmc.Materials(mats.values()), settings,
                         openmc.Tallies(tallies))  # fmt: skip
    print(f"PROGRESS OpenMC {openmc.__version__}: {spec['mode']}, {spec['batches']} batches "
          f"of {spec['particles']} particles", flush=True)  # fmt: skip
    statepoint = model.run(cwd=str(work / "openmc"), output=True)

    with openmc.StatePoint(statepoint) as sp:
        heat = sp.get_tally(name="mesh heating")
        flux = sp.get_tally(name="mesh flux")
        body = sp.get_tally(name="volume heating")
        react = sp.get_tally(name="volume reactions")
        bred = sp.get_tally(name="tritium")
        mesh = heat.find_filter(openmc.MeshFilter).mesh

        def of(tally, k, value="mean"):  # the k-th score, by position
            return np.asarray(getattr(tally, value))[:, :, k].ravel()

        arrays = {
            "centroids_cm": np.asarray(mesh.centroids).reshape(-1, 3),
            "volumes_cm3": np.asarray(mesh.volumes).ravel(),
            "heating_eV": heat.mean.ravel(),
            "heating_eV_sd": heat.std_dev.ravel(),
            "flux_cm": of(flux, 0),
            "flux_cm_sd": of(flux, 0, "std_dev"),
            "body_heating_eV": of(body, 0),
            "body_heating_eV_sd": of(body, 0, "std_dev"),
            "tritium_total": np.array(
                [float(bred.mean.ravel()[0]), float(bred.std_dev.ravel()[0])]
            ),
        }
        # Each reaction on the mesh (after flux) and per body; helium and hydrogen summed,
        # their deviations added (an upper bound: the parts are correlated)
        groups = {"tritium": [0], "damage_eV": [1], "helium": [2, 3], "hydrogen": [0, 4, 5]}
        for key, ks in groups.items():
            for prefix, tally, shift in (("", flux, 1), ("body_", react, 0)):
                arrays[prefix + key] = sum(of(tally, k + shift) for k in ks)
                arrays[prefix + key + "_sd"] = sum(of(tally, k + shift, "std_dev") for k in ks)
        arrays.update(dosimetry_results(spec, sp))
        if spec["mode"] == "eigenvalue":
            k = sp.keff
            arrays["k_eff"] = np.array([k.nominal_value, k.std_dev])
            info["k_eff"] = [k.nominal_value, k.std_dev]
        info["histories"] = int(sp.n_particles) * int(sp.n_batches)
    total = float(arrays["body_heating_eV"].sum())  # eV per source particle
    if spec["mode"] == "eigenvalue":  # power / (energy per source neutron)
        rate = spec["power_W"] / (total * EV) if spec["power_W"] > 0 and total > 0 else 1.0
    else:
        rate = float(sum(s["strength"] for s in spec["sources"]))
    info["source_rate_per_s"] = rate
    info["heating_eV_per_source"] = total
    info["bodies"] = {
        spec["materials"][n]["label"] + f" ({n})": [float(m), float(s)]
        for n, m, s in zip(order, arrays["body_heating_eV"], arrays["body_heating_eV_sd"],
                           strict=True)
    }  # fmt: skip
    # Tritons per source particle (a fixed source's: the tritium breeding ratio)
    info["tritium_per_source"] = arrays["tritium_total"].tolist()
    info["mesh_heating_over_bodies"] = (
        float(arrays["heating_eV"].sum()) / total - 1.0 if total else 0.0
    )
    per = atoms(mats, spec)
    arrays["material_atoms_cm3"] = np.array([per[n][0] for n in order])
    arrays["material_Ed_eV"] = np.array([per[n][1] for n in order])
    info["displacement_eV"] = {n: (None if np.isnan(per[n][1]) else per[n][1]) for n in order}
    if spec.get("irradiation"):
        cooling = cooling_geometry(spec, work, lo, hi, reflecting)
        arrays.update(irradiate(spec, work, geometry, mats, settings, lo, hi, info, cooling))
    np.savez(work / "results.npz", rate=np.array([rate]), body_names=np.array(order), **arrays)
    (work / "openmc.json").write_text(json.dumps(info, indent=1), encoding="utf-8")
    print("RESULT " + json.dumps(info), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
