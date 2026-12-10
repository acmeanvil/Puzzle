"""A phase field on MOOSE (ADR 0111, MOOSE's other modules: phase_field).

One phase variable phi between 0 and 1 with the double-well free energy density

    f(phi) = W phi² (1 - phi)²,    F = ∫ f(phi) + kappa/2 |grad phi|² dV,

evolved by Allen–Cahn (an order parameter, not conserved: d(phi)/dt = -L dF/d(phi);
MOOSE's `AllenCahn` and `ACInterface` kernels) or Cahn–Hilliard (a concentration,
conserved: d(phi)/dt = div(M grad mu), mu = f'(phi) - kappa lap(phi); split into phi and
mu by `SplitCHParsed`, `SplitCHWRes` and `CoupledTimeDerivative`). People give the
interface instead of W and kappa (`catalog.PHYSICS_DEFAULTS`): its width delta (the
tanh profile 1/2 (1 + tanh(2x / delta)), about its 10-90 % width) and its energy per area
sigma = sqrt(2 kappa W) / 6, so kappa = 3 sigma delta / 2 and W = 12 sigma / delta; then
Allen–Cahn's interface mobility m (the interface moves at v = m sigma H, H the sum of its
principal curvatures), L = 2 m / (3 delta); or Cahn–Hilliard's diffusivity D in either
phase (f'' = 2 W at 0 and 1), M = D / (2 W).

Features: `initial_phase` on bodies (phi, and a random spread `noise` about it: MOOSE's
`RandomIC`, seeded, so a run repeats) and `phase_value` on faces (phi held); a face left
alone has zero gradient and, for Cahn–Hilliard, no flux. Results: `phase` and
`chemical_potential` (Cahn–Hilliard's mu, J/m³) at the nodes, and the global
`free_energy` (J) and `phase_content` (the integral of phi, m³) per output time.
"""

from __future__ import annotations

from puzzle.adapters.common import InputError
from puzzle.model.catalog import PHYSICS_DEFAULTS

FEATURES = frozenset({"initial_phase", "phase_value"})
MODELS = ("allen_cahn", "cahn_hilliard")
PHASE, MU = "phase", "mu"  # MOOSE's variables
GLOBALS = {"free_energy": "free_energy", "phase_content": "phase_content"}  # postprocessors
# Newton's absolute floor: a change of phi this small over the whole model in a step
# counts as none (the residuals in SI are ~1e-13 on a millimetre model, under MOOSE's
# usual floor of 1e-12, which would have taken the first iterate)
FLOOR = 1e-13


def settings(physics) -> dict:
    """The physics' model and interface in SI, its defaults where unset, and the
    constants written: W, kappa and L or M."""
    out: dict = {}
    for key, (value, unit) in PHYSICS_DEFAULTS["phase_field"].items():
        given = physics.settings.get(key)
        if unit is None:
            out[key] = value if given is None else str(given)
            continue
        if given is None:
            from puzzle.model.schema import Quantity

            given = Quantity(value=value, unit=unit)
        out[key] = float(given.to_si() if hasattr(given, "to_si") else given)
    if out["phase_model"] not in MODELS:
        raise InputError(f"a phase field's model is {' or '.join(MODELS)}, not "
                         f"'{out['phase_model']}'", code="invalid_input")  # fmt: skip
    rate = "interface_mobility" if out["phase_model"] == "allen_cahn" else "diffusivity"
    for key in ("interface_width", "interface_energy", rate):
        if out[key] <= 0:
            raise InputError(f"a phase field's {key.replace('_', ' ')} is positive",
                             code="invalid_input")  # fmt: skip
    delta, sigma = out["interface_width"], out["interface_energy"]
    out["W"] = 12 * sigma / delta
    out["kappa"] = 1.5 * sigma * delta
    if out["phase_model"] == "allen_cahn":
        out["L"] = 2 * out["interface_mobility"] / (3 * delta)
    else:
        out["M"] = out["diffusivity"] / (2 * out["W"])
    return out


def floor(volume: float, dt: float) -> float:
    """Newton's absolute floor for this model: `FLOOR` of the whole model's phase
    changing in one step (Allen–Cahn's residual and Cahn–Hilliard's mu equation are in
    m³/s)."""
    return FLOOR * volume / dt


def write(inp, comp, step, features, names: dict[str, str], order: str) -> dict:
    """The phase (and mu), its free energy, kernels, starting values, held faces and
    postprocessors into `inp` (the executioner is the caller's). Returns what the reader
    needs."""
    physics = next(p for p in comp.physics if p.type == "phase_field")
    if step.type != "transient":
        raise InputError(f"MOOSE's phase field evolves in time: a transient step, not "
                         f"{step.type}", code="unsupported")  # fmt: skip
    if step.settings.get("time_scheme", "backward_euler") not in ("backward_euler", "bdf2"):
        raise InputError("MOOSE's phase field steps in time by backward Euler or BDF2 (Crank–"
                         "Nicolson rings after a sharp start)", code="unsupported")  # fmt: skip
    s = settings(physics)
    hilliard = s["phase_model"] == "cahn_hilliard"
    variables = inp["Variables"]
    variables.block(PHASE, order=order, family="LAGRANGE")  # 0 where no body sets it
    if hilliard:
        variables.block(MU, order=order, family="LAGRANGE")
    mats = inp["Materials"]
    rate = ("M", s["M"]) if hilliard else ("L", s["L"])
    mats.block("phase_constants", type="GenericConstantMaterial",
               prop_names=f"'{rate[0]} kappa'", prop_values=[rate[1], s["kappa"]])  # fmt: skip
    mats.block("double_well", type="DerivativeParsedMaterial", property_name="F",
               coupled_variables=PHASE, constant_names="W", constant_expressions=s["W"],
               expression=f"'W*{PHASE}^2*(1-{PHASE})^2'", derivative_order=2)  # fmt: skip
    kernels = inp["Kernels"]
    if hilliard:
        kernels.block("phase_bulk", type="SplitCHParsed", variable=PHASE, f_name="F",
                      kappa_name="kappa", w=MU)  # fmt: skip
        kernels.block("phase_flux", type="SplitCHWRes", variable=MU, mob_name="M")
        kernels.block("phase_rate", type="CoupledTimeDerivative", variable=MU, v=PHASE)
    else:
        kernels.block("phase_rate", type="TimeDerivative", variable=PHASE)
        kernels.block("phase_bulk", type="AllenCahn", variable=PHASE, f_name="F", mob_name="L")
        kernels.block("phase_interface", type="ACInterface", variable=PHASE,
                      kappa_name="kappa", mob_name="L")  # fmt: skip
    ics = inp["ICs"]
    seen: set[str] = set()
    for i, f in enumerate(features, start=1):
        v = {key: float(q.to_si()) for key, q in f.values.items()}
        phi = v.get("phi", 0.0)
        if f.type == "initial_phase":
            if f.selection in seen:
                raise InputError(f"'{f.selection}' has two initial phases", code="invalid_input",
                                 path=f.selection)  # fmt: skip
            seen.add(f.selection)
            noise = v.get("noise", 0.0)
            if noise < 0:
                raise InputError("an initial phase's noise is a spread, zero or more",
                                 code="invalid_input", path=f.selection)  # fmt: skip
            if noise:  # uniform in phi ± noise, the same each run
                ics.block(f"initial_{i}", type="RandomIC", variable=PHASE,
                          block=names[f.selection], min=phi - noise, max=phi + noise,
                          seed=i)  # fmt: skip
            else:
                ics.block(f"initial_{i}", type="ConstantIC", variable=PHASE,
                          block=names[f.selection], value=phi)  # fmt: skip
        else:
            inp["BCs"].block(f"phase_value_{i}", type="DirichletBC", variable=PHASE,
                      boundary=names[f.selection], value=phi)  # fmt: skip
    inp["AuxVariables"].block("free_energy_density", order="CONSTANT", family="MONOMIAL")
    inp["AuxKernels"].block("free_energy_density", type="TotalFreeEnergy",
                            variable="free_energy_density", f_name="F", kappa_names="kappa",
                            interfacial_vars=PHASE)  # fmt: skip
    pps = inp["Postprocessors"]
    pps.block(GLOBALS["free_energy"], type="ElementIntegralVariablePostprocessor",
              variable="free_energy_density")  # fmt: skip
    pps.block(GLOBALS["phase_content"], type="ElementIntegralVariablePostprocessor",
              variable=PHASE)  # fmt: skip
    inp["Preconditioning"].block("smp", type="SMP", full=True)
    return {"phase_field": s["phase_model"]}
