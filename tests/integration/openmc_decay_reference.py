"""Run in OpenMC's Python by test_openmc_activation.py: a nuclide's decay data from the
depletion chain and ICRP-116's photon dose coefficients, independent of Puzzle's job.

    python openmc_decay_reference.py CHAIN NUCLIDE

Prints "RESULT {json}": its decay constant (1/s), energy released per decay (eV), its
photon lines (eV, per decay), and the effective dose (AP) per unit fluence at each line,
interpolated as OpenMC's EnergyFunctionFilter does (linear-linear), pSv cm^2.
"""

import json
import sys

import numpy as np
import openmc
import openmc.data

chain, nuclide = sys.argv[1], sys.argv[2]
openmc.config["chain_file"] = chain
lines = openmc.data.decay_photon_energy(nuclide)  # photons/s per atom: lambda x yield
lam = float(openmc.data.decay_constant(nuclide))
parts = lines.distribution if isinstance(lines, openmc.stats.Mixture) else [lines]
weights = lines.probability if isinstance(lines, openmc.stats.Mixture) else [1.0]
x, p = [], []
for w, d in zip(weights, parts, strict=True):
    if not isinstance(d, openmc.stats.Discrete):
        raise SystemExit(f"{nuclide}'s photons aren't all lines: {type(d).__name__}")
    x += list(d.x)
    p += list(np.asarray(d.p) * w / lam)  # per decay
energies, coefficients = openmc.data.dose_coefficients("photon", "AP")
out = {
    "decay_constant": lam,
    "decay_energy_eV": float(openmc.data.decay_energy(nuclide)),
    "lines_eV": x,
    "per_decay": p,
    "dose_pSv_cm2": [float(v) for v in np.interp(x, energies, coefficients)],
}
print("RESULT " + json.dumps(out), flush=True)
