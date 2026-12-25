"""The mesh against the wavelength in electromagnetic-wave studies (ADR 0111 section 4,
beside the skin-depth check in `magnetics.py`).

A wave in a material of εr and μr has λ = c / (f √(εr μr)); the elements must be a
fraction of it at the highest frequency the study reaches, or the wave travels at the
wrong speed and S-parameters' phases drift. How many elements per wavelength depends on
Palace's element order (its solver setting `order`, default 2). Measured on a WR-90
guide 1.3 wavelengths long at 10 GHz (2026-12-06), S21's error against exp(-jβL):

| order | 2 per λ | 3 per λ | 4 per λ | 6 per λ | 10 per λ |
| --- | --- | --- | --- | --- | --- |
| 1 | 0.98 | 0.71 | 0.58 | 0.11 | 4.7e-2 |
| 2 | 2.3e-2 | 4.8e-3 | 2.0e-3 | 1.8e-3 | 2.1e-4 |
| 3 | 1.7e-3 | 3.2e-4 | 2.8e-5 | 3.5e-5 | 1.3e-6 |

`PER_WAVELENGTH` is where that error comes to about 2e-3 (0.1°): 4 at order 2, 2 at
order 3 and up, and 40 at order 1 (extrapolated as h², the error falling from 4.7e-2 at
10). The error grows with the wavelengths travelled, so a long structure wants more.

- `warnings`: the recipe's size in each body (before meshing), for Problems and the
  Advisor; `mesh_warnings`: the elements meshed, at a solve's start; `mode_warnings`:
  an eigenmode study's highest mode against the mesh, once it is known (after the
  solve); `sizes`/`size_commands`: a size control per body at λ / `PER_WAVELENGTH`;
  `sweep_warnings`: an adaptive sweep that stopped at its sample cap short of its
  tolerance, and an equivalent circuit with roots growing in time; `floquet_warnings`:
  Floquet ports, which Palace answers wrongly on some meshes of a periodic cell.

Warnings never refuse a run (as the skin depth's).
"""

from __future__ import annotations

from math import pi, sqrt

from puzzle.magnetics import Warning_, _element_size, _shown, recipe_size
from puzzle.model.schema import Component, Material, MeshRecipe, Project, Quantity, Study

C0 = 299792458.0  # m/s
PER_WAVELENGTH = {1: 40, 2: 4}  # elements per wavelength by Palace's order; 3 and up: 2
PHYSICS = "electromagnetic_waves"


def per_wavelength(order: int) -> int:
    return PER_WAVELENGTH.get(order, 2)


def order_of(study: Study) -> int:
    """Palace's element order for the study (its solver setting, default 2)."""
    value = (study.solver_settings or {}).get("palace", {}).get("order", 2)
    try:
        return max(1, int(value.to_si() if isinstance(value, Quantity) else value))
    except (TypeError, ValueError):
        return 2


def _si(value) -> float:
    return value.to_si() if isinstance(value, Quantity) else float(value)


def frequency(study: Study) -> float:
    """The highest frequency (Hz) a wave study's sweep or pulse reaches before solving,
    or 0 (an eigenmode study's is known only once solved). A pulse's: its carrier plus
    3 / (2π τ), where a Gaussian of width τ has fallen to about 1 % of its peak."""
    from puzzle.adapters.common import frequency_list

    top = 0.0
    for step in study.solve_steps():
        if step.physics and PHYSICS not in step.physics:
            continue
        s = step.settings
        try:
            if step.type == "frequency_domain":
                top = max(top, max(frequency_list(step)))
            elif step.type == "transient":
                carrier = _si(s["excitation_frequency"]) if s.get("excitation_frequency") else 0
                width = _si(s["excitation_width"]) if s.get("excitation_width") else 0
                top = max(top, carrier + (3 / (2 * pi * width) if width > 0 else 0.0))
        except Exception:  # noqa: BLE001 - a bad setting is reported where it is written
            continue
    return top


def bodies(project: Project, comp: Component) -> list[tuple[str, float]]:
    """(body, √(εr μr)) of each body of a wave component: its refractive index."""
    if not any(p.type == PHYSICS for p in comp.physics):
        return []
    out = []
    for a in comp.materials:
        m = project.objects.get(a.material)
        if not isinstance(m, Material):
            continue
        eps, mu = m.properties.get("relative_permittivity"), m.properties.get(
            "relative_permeability")  # fmt: skip
        index = sqrt(max(eps.to_si() if eps else 1.0, 1e-12) * (mu.to_si() if mu else 1.0))
        out.append((a.selection, index))
    return out


def wavelength(hz: float, index: float) -> float:
    return C0 / (hz * index)


def _ghz(hz: float) -> str:
    return f"{hz / 1e9:.4g} GHz" if hz >= 1e8 else f"{hz / 1e6:.4g} MHz"


def _studies(project: Project):
    for study in project.of_type(Study):
        comp = project.objects.get(study.component)
        if isinstance(comp, Component) and any(p.type == PHYSICS for p in comp.physics):
            yield study, comp


def sizes(project: Project, study: Study, hz: float | None = None) -> dict[str, float]:
    """Each body's largest element size (m) for the study's top frequency and order."""
    hz = frequency(study) if hz is None else hz
    comp = project.get(study.component, Component)
    if not hz:
        return {}
    need = per_wavelength(order_of(study))
    found: dict[str, float] = {}
    for body, index in bodies(project, comp):
        found[body] = min(found.get(body, float("inf")), wavelength(hz, index) / need)
    return found


def warnings(project: Project) -> list[Warning_]:
    """Bodies whose recipe size is coarser than λ / per-wavelength at the top frequency."""
    out: list[Warning_] = []
    for study, comp in _studies(project):
        hz = frequency(study)
        recipe = project.objects.get(comp.mesh)
        if not hz or not isinstance(recipe, MeshRecipe):
            continue
        order = order_of(study)
        for body, limit in sizes(project, study, hz).items():
            size = recipe_size(recipe, body)
            if size is None or size <= limit * (1 + 1e-9):
                continue
            out.append(Warning_("wavelength", study.name,
                f"{body}: the wavelength is {_shown(limit * per_wavelength(order))} at "
                f"{_ghz(hz)}, its mesh recipe asks for {_shown(size)}; at element order "
                f"{order} aim "
                f"for {_shown(limit)} ({per_wavelength(order)} per wavelength: Size the "
                "mesh for the wavelength)"))  # fmt: skip
    return out


def _measured(project, study, mesh, hz: float, when: str) -> list[Warning_]:
    out = []
    order = order_of(study)
    for body, limit in sizes(project, study, hz).items():
        if body not in mesh.groups:
            continue
        size = _element_size(mesh, body)
        if size > limit * 1.05:  # a median edge, so a little slack
            out.append(Warning_("wavelength", study.name,
                f"{body}: elements of {_shown(size)} against a wavelength of "
                f"{_shown(limit * per_wavelength(order))} at {_ghz(hz)}{when}: at element "
                f"order {order} that is {limit * per_wavelength(order) / size:.3g} per "
                f"wavelength, under the {per_wavelength(order)} needed, so phases and "
                "resonances will drift"))  # fmt: skip
    return out


def mesh_warnings(project: Project, study: Study, mesh) -> list[Warning_]:
    """At a solve's start: the elements meshed against the wavelength at the sweep's or
    pulse's top frequency, and Floquet ports' known fault."""
    hz = frequency(study)
    return (_measured(project, study, mesh, hz, "") if hz else []) + floquet_warnings(
        project, study
    )


def floquet_warnings(project: Project, study: Study) -> list[Warning_]:
    """Palace issue 1368 (open, 2026-12-11; its maintainers trace it to MFEM's periodic
    mesh identification): on some meshes of a periodic cell a Floquet port's S comes out
    wrong with a converged residual, the field along one periodic pair lost. It follows
    the mesh, not the platform or the element size: Puzzle's normal-incidence sheet read
    |S11| 0.14 against 0.54 on GitHub's Linux mesh and right on Windows' (2026-12-25).
    Nothing in the solve says so, so the run is told to check at a second mesh size."""
    comp = project.objects.get(study.component)
    ports = [f for p in (comp.physics if comp else []) for f in p.features
             if f.type == "floquet_port"]  # fmt: skip
    if not ports:
        return []
    return [Warning_("floquet_mesh", study.name,
        "Floquet ports: Palace gives wrong S-parameters on some meshes of a periodic cell "
        "(its issue 1368, open), with nothing in the solve to show it; solve again at a "
        "second mesh size and compare before relying on the result")]  # fmt: skip


def mode_warnings(project: Project, study: Study, mesh, results) -> list[Warning_]:
    """After an eigenmode solve: the elements against its highest mode's wavelength."""
    modes = [s.value for s in results.steps if s.kind == "modal" and s.value]
    if not modes:
        return []
    return _measured(project, study, mesh, max(modes), " (the highest mode found)")


def sweep_warnings(study: Study, results) -> list[Warning_]:
    """After an adaptive sweep (Palace's `adaptive_tolerance`): each excited port whose
    reduced model stopped at its sample cap before meeting the tolerance, whose S
    between the samples is then only as good as the model got; and an equivalent circuit
    some of whose own roots grow in time (Palace's estimate), which holds on the band in
    an AC analysis but not in a transient circuit simulation."""
    found = []
    for step in results.steps:
        growing = step.fields.get("circuit_growing")
        if growing is not None and growing.values[0, 0] > 0:
            found.append(Warning_(
                "circuit_unstable", str(study.id),
                f"{int(growing.values[0, 0])} of the equivalent circuit's own roots grow in "
                "time: it matches the reduced model on the band (an AC analysis) but would "
                "run away in a transient circuit simulation"))  # fmt: skip
            break
    return found + _sweep_short(study, results)


def _sweep_short(study: Study, results) -> list[Warning_]:
    for step in results.steps:
        met = step.fields.get("adaptive_converged")
        if met is None:
            continue
        counts = step.fields["adaptive_samples"]
        short = [f"port {p} ({int(n)} solves)" for p, ok, n in zip(
            met.components, met.values[0], counts.values[0], strict=True) if not ok]  # fmt: skip
        if not short:
            return []
        return [Warning_("adaptive_sweep", str(study.id),
                         f"the adaptive sweep reached its sample cap before its tolerance for "
                         f"{', '.join(short)}: raise Adaptive sweep samples or loosen the "
                         "tolerance, or solve every frequency (tolerance 0)")]  # fmt: skip
    return []


def size_commands(project: Project, study: Study) -> list:
    """One Edit of the recipe setting each body's size for the wavelength, tightening a
    size control already on it (two on one selection are refused); empty when every
    body is fine enough."""
    from puzzle.commands.model import Edit, EditOp
    from puzzle.model.schema import SizeControl

    comp = project.get(study.component, Component)
    recipe = project.get(comp.mesh, MeshRecipe)
    ops = []
    for body, limit in sizes(project, study).items():
        size = recipe_size(recipe, body)
        if size is not None and size <= limit * (1 + 1e-9):
            continue
        q = Quantity(value=float(f"{limit * 1e3:.3g}"), unit="mm")
        k = next((i for i, c in enumerate(recipe.controls)
                  if c.kind == "size" and c.selection == body), None)  # fmt: skip
        if k is None:
            control = SizeControl(selection=body, size=q).model_dump(mode="json")
            ops.append(EditOp(op="append", path="controls", value=control))
        else:
            ops.append(EditOp(op="set", path=f"controls.{k}.size", value=q.model_dump()))
    return [Edit(object=str(recipe.id), ops=ops)] if ops else []
