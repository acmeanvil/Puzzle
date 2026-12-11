"""Run in OpenMC's Python by test_openmc_activation.py: a nuclide's decay data from the
depletion chain and ICRP-116's photon dose coefficients, independent of Puzzle's job.

    python openmc_decay_reference.py CHAIN NUCLIDE

Prints "RESULT {json}": its decay constant (1/s), energy released per decay (eV), its
photon lines (eV, per decay), and the effective dose (AP) and the ambient dose equivalent
H*(10) (ICRP-74 table A.21, typed here from the publication) per unit fluence at each
line, interpolated as OpenMC's EnergyFunctionFilter does (linear-linear), pSv cm^2.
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
# ICRP-74 table A.21: H*(10)/fluence, photons, MeV and pSv cm^2
H10 = [(0.010, 0.061), (0.015, 0.83), (0.020, 1.05), (0.030, 0.81), (0.040, 0.64),
       (0.050, 0.55), (0.060, 0.51), (0.080, 0.53), (0.100, 0.61), (0.150, 0.89),
       (0.200, 1.20), (0.300, 1.80), (0.400, 2.38), (0.500, 2.93), (0.600, 3.44),
       (0.800, 4.38), (1.000, 5.20), (1.500, 6.90), (2.000, 8.60), (3.000, 11.1),
       (4.000, 13.4), (5.000, 15.5), (6.000, 17.6), (8.000, 21.6), (10.000, 25.6)]  # fmt: skip
out = {
    "decay_constant": lam,
    "decay_energy_eV": float(openmc.data.decay_energy(nuclide)),
    "lines_eV": x,
    "per_decay": p,
    "dose_pSv_cm2": [float(v) for v in np.interp(x, energies, coefficients)],
    "h10_pSv_cm2": [
        float(v) for v in np.interp(x, [e * 1e6 for e, _ in H10], [h for _, h in H10])
    ],  # fmt: skip
}
print("RESULT " + json.dumps(out), flush=True)
