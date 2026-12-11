"""Cardinal's run (ADR 0112 step 6), in one folder:

- route A's OpenMC inputs (`openmc.spec.write`: `spec.json`, the DAGMC facets, the tally
  mesh `tally_mesh.e`, `elements.npz`), the `.h5m` built now in OpenMC's image (Cardinal's
  has no pymoab), the model's XML written at the run's start by `openmc_job.py --xml`;
- MOOSE's heat conduction for the heat alone, or with the structure by thermal expansion
  (`moose.inputfile.write`: `job.i`, `mesh.msh`, `moose.json`), untouched: the
  sub-application's command line adds the
  heating (`heat_source`, a `CoupledForce` on the temperature) and its integral, which
  the transfer conserves;
- `main.i`: OpenMC the main application, `OpenMCCellAverageProblem` on the tally mesh in
  metres (`scaling = 100`: OpenMC's cm), every block's temperature from the heat solve,
  the heating a `MeshTally` (`heating` with photons followed, else `heating_local`),
  normalised to the step's power (eigenvalue) or the sources' strength (fixed source);
  each time step a pass, the heat a `FullSolveMultiApp` at its end; per pass the
  elements' heating and cell temperature (`main_out_elements_<n>.csv`) and the totals
  (`main_out.csv`);
- `run.sh`: the XML, then `cardinal-opt` (MOOSE refuses CRLF: everything is LF).

Puzzle's tet ids start after its boundary triangles, and Cardinal's mesh tally pairs bins
with elements by index from 0 (step 0): the mesh is renumbered (`allow_renumbering`) and
the elements put back on Puzzle's ids by centroid (`output.read`).
"""

from __future__ import annotations

import json
from pathlib import Path

from puzzle.adapters.common import InputError
from puzzle.model.schema import Component, Project, Study

MAIN = "main.i"
TEMPERATURE = "temperature"  # moose.inputfile's variable


def _hit(blocks: list[tuple[str, list]]) -> str:
    """MOOSE's block text from (name, [(key, value) | (sub-name, [...])])."""

    def emit(name: str, body: list, depth: int) -> list[str]:
        pad = "  " * depth
        out = [f"{pad}[{name}]"]
        for key, value in body:
            if isinstance(value, list):
                out += emit(key, value, depth + 1)
            else:
                out.append(f"{pad}  {key} = {value}")
        return [*out, f"{pad}[]"]

    lines = []
    for name, body in blocks:
        lines += emit(name, body, 0)
    return "\n".join(lines) + "\n"


def _quoted(items) -> str:
    return "'" + " ".join(str(i) for i in items) + "'"


def write(project: Project, study: Study, mesh, workdir: Path, step, settings: dict,
          assembly) -> Path:  # fmt: skip
    from puzzle.adapters.moose import inputfile as moose_input
    from puzzle.adapters.openmc import spec as openmc_spec
    from puzzle.mesh import dagmc
    from puzzle.mesh.mesh import Mesh

    comp = project.get(study.component, Component)
    if step.type not in ("stationary", "eigenvalue"):
        raise InputError(f"Cardinal solves a fixed source or an eigenvalue step with the "
                         f"heat, not a {step.type} step", code="unsupported")  # fmt: skip
    workdir.mkdir(parents=True, exist_ok=True)
    # 1. OpenMC, as route A writes it
    openmc_spec.write(project, study, mesh, workdir, step, settings, assembly)
    spec = json.loads((workdir / openmc_spec.SPEC).read_text(encoding="utf-8"))
    dagmc.build_h5m(workdir / "dagmc", {int(k): v for k, v in spec["volumes"].items()},
                    reflecting=spec.get("reflecting", ()))  # fmt: skip
    # 2. The heat, with the structure if the component has it, a steady solve
    kinds = {ph.type for ph in comp.physics}
    solved = ["heat_transfer", *(["solid_mechanics"] if "solid_mechanics" in kinds else [])]
    heat_step = step.model_copy(update={"type": "stationary", "physics": solved,
                                        "settings": {}})  # fmt: skip
    moose_input.write(project, study, mesh, workdir, heat_step, 1)
    # 3. Cardinal's main application
    eigen = step.type == "eigenvalue"
    feedback = bool(settings["temperature_feedback"])
    passes = int(settings["iterations"]) if feedback else 1
    tally: Mesh = openmc_spec._elements(mesh)[0]
    blocks = list(range(1, len(tally.blocks) + 1))  # Puzzle's Exodus numbers its blocks so
    problem = [
        ("type", "OpenMCCellAverageProblem"),
        ("scaling", "100.0"),  # the mesh in m, OpenMC in cm: heating comes out in W/m^3
        ("temperature_blocks", _quoted(blocks)),
        # the DAGMC universe sits inside the bounding box's cell, or is the root (mirrors)
        ("cell_level", 0 if spec.get("reflecting") else 1),
        ("initial_properties", "xml"),  # the first pass at the bodies' given temperatures
    ]
    if eigen:
        if not spec["power_W"] > 0:
            raise InputError("Cardinal's eigenvalue step needs a power above zero: the "
                             "heating is normalised to it", code="invalid")  # fmt: skip
        problem.append(("power", f"{spec['power_W']:.10g}"))
    else:
        problem.append(("source_strength",
                        f"{sum(s['strength'] for s in spec['sources']):.10g}"))  # fmt: skip
    relax = float(settings["relaxation"])
    if relax < 1.0:
        problem += [("relaxation", "constant"), ("relaxation_factor", f"{relax:.6g}")]
    score = "heating" if spec["photon_transport"] else "heating_local"
    problem.append(("Tallies", [("heat", [
        ("type", "MeshTally"), ("score", score), ("name", "heat_source"),
        ("output", "'unrelaxed_tally_std_dev'")])]))  # fmt: skip
    sub = {
        "AuxVariables/heat_source/family": "MONOMIAL",
        "AuxVariables/heat_source/order": "CONSTANT",
        "Kernels/nuclear_heating/type": "CoupledForce",
        "Kernels/nuclear_heating/variable": TEMPERATURE,
        "Kernels/nuclear_heating/v": "heat_source",
        "Postprocessors/source_integral/type": "ElementIntegralVariablePostprocessor",
        "Postprocessors/source_integral/variable": "heat_source",
        "Postprocessors/source_integral/execute_on": "transfer",
        "Outputs/file_base": "job_out",  # where moose.output reads the heat
    }
    transfers = [("heating_to_heat", [
        ("type", "MultiAppGeneralFieldShapeEvaluationTransfer"), ("to_multi_app", "heat"),
        ("source_variable", "heat_source"), ("variable", "heat_source"),
        ("from_postprocessors_to_be_preserved", "heating"),
        ("to_postprocessors_to_be_preserved", "source_integral")])]  # fmt: skip
    if feedback:
        transfers.append(("temperature_from_heat", [
            ("type", "MultiAppGeneralFieldShapeEvaluationTransfer"), ("from_multi_app", "heat"),
            ("source_variable", TEMPERATURE), ("variable", "temp")]))  # fmt: skip
    post = [("heating", [("type", "ElementIntegralVariablePostprocessor"),
                         ("variable", "heat_source")]),
            ("tally_rel_error", [("type", "TallyRelativeError")]),
            ("max_cell_temperature", [("type", "ElementExtremeValue"),
                                      ("variable", "cell_temperature")])]  # fmt: skip
    if eigen:
        post += [("k", [("type", "KEigenvalue")]),
                 ("k_std_dev", [("type", "KEigenvalue"), ("output", "std_dev")])]  # fmt: skip
    text = _hit([
        ("Mesh", [("file", [("type", "FileMeshGenerator"), ("file", "tally_mesh.e")]),
                  ("allow_renumbering", "true")]),
        ("AuxVariables", [("cell_temperature", [("family", "MONOMIAL"), ("order", "CONSTANT")])]),
        ("AuxKernels", [("cell_temperature", [("type", "CellTemperatureAux"),
                                              ("variable", "cell_temperature")])]),
        ("Problem", problem),
        ("Executioner", [("type", "Transient"), ("num_steps", passes)]),
        ("MultiApps", [("heat", [
            ("type", "FullSolveMultiApp"), ("input_files", "job.i"),
            ("execute_on", "timestep_end"),
            ("cli_args", "'" + ";".join(f"{k}={v}" for k, v in sub.items()) + "'")])]),
        ("Transfers", transfers),
        ("Postprocessors", post),
        ("VectorPostprocessors", [("elements", [
            ("type", "ElementValueSampler"), ("sort_by", "id"),
            ("variable", "'heat_source heat_source_std_dev cell_temperature'")])]),
        ("Outputs", [("csv", "true"), ("file_base", "main_out")]),
    ])  # fmt: skip
    (workdir / MAIN).write_text(f"# Puzzle: {study.name} on Cardinal (ADR 0112 step 6)\n" + text,
                                encoding="utf-8", newline="\n")  # fmt: skip
    record = {"passes": passes, "feedback": feedback, "eigenvalue": eigen, "sub": solved,
              "relaxation": relax, "score": score, "component": comp.name}  # fmt: skip
    (workdir / "cardinal.json").write_text(json.dumps(record, indent=1), encoding="utf-8")
    run = workdir / "run.sh"
    run.write_bytes(
        b"#!/bin/sh\nset -e\n"
        b'PY=/opt/venv/bin/python; [ -x "$PY" ] || PY=python3\n'
        b'"$PY" openmc_job.py spec.json --xml\n'
        b"exec cardinal-opt -i main.i --n-threads=$(nproc) --color off\n"
    )
    return run
