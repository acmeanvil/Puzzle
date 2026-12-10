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


def sources(spec, mats, lo, hi, built=None):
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


def padding(spec, lo, hi):
    """The vacuum box's distance from the DAGMC model (cm): every point source inside."""
    pad = 1.0
    for s in spec["sources"]:
        if s["kind"] == "point":
            p = np.asarray(s["at"])
            outside = np.maximum(np.maximum(lo - p, p - hi), 0.0)
            pad = max(pad, float(outside.max()) + 1.0)
    return pad


def main(argv):
    import openmc

    spec_path = Path(argv[0]).resolve()
    work = spec_path.parent
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    sys.path.insert(0, str(work))
    import dagmc_h5m_job

    libraries = [{k: lib[k] for k in ("id", "checksum")} for lib in spec["libraries"]]
    info = {"openmc": openmc.__version__, "facets": spec["facets"], "libraries": libraries}
    h5m = dagmc_h5m_job.write_h5m(work / "dagmc", spec["volumes"])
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
    root = dag.bounded_universe(padding_distance=padding(spec, lo, hi))
    geometry = openmc.Geometry(root)

    settings = openmc.Settings()
    settings.run_mode = spec["mode"]
    settings.particles = spec["particles"]
    settings.batches = spec["batches"]
    if spec["mode"] == "eigenvalue":
        settings.inactive = spec["inactive"]
    settings.seed = spec["seed"]
    settings.photon_transport = spec["photon_transport"]
    settings.source = sources(spec, mats, lo, hi, built)
    settings.output = {"tallies": False}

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
    np.savez(work / "results.npz", rate=np.array([rate]), body_names=np.array(order), **arrays)
    (work / "openmc.json").write_text(json.dumps(info, indent=1), encoding="utf-8")
    print("RESULT " + json.dumps(info), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
