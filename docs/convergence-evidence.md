# Nonlinear Convergence Evidence on CalculiX

This document records empirical evidence gathered to design a robust agent toolset for distinguishing nonlinear CalculiX solves that **converge**, solves that fail but are **fixable** with numerical settings alone, and solves that have **no static solution as posed** (plus solves that exit cleanly on a **wrong or jumped state**).

All 55 runs (18 matched benchmark cases and 37 diagnostic follow-ups) were executed on CalculiX 2.23 (MKL PARDISO build) through Puzzle's own `run_study` pipeline. Code builders, truth arguments, signal extractors, and raw measured records live in `benchmarks/convergence/`.

---

## Corrections after review

Seven extra solves after the study tested the proposed rules. Where the sections below disagree with this one, this one holds.

| Extra solve | Outcome | What it shows |
|---|---|---|
| Plastic beam ($H=0$), force $910\text{ N}$ | converged, stiffness ratio 0.0032 | The displacement-driven plateau ($900.32\text{ N}$) is below what a force load can reach ($917.87\text{ N}$) |
| Arch, force $236\text{ N}$, 20 increments | failed at $t = 0.9874$ ($233.0\text{ N}$) | The displacement-driven peak ($238.48\text{ N}$) is above what a force load can reach |
| Plastic beam ($H=0$), $990.35\text{ N}$ and $2000\text{ N}$, one fixed increment | both failed, 0 cut-backs | R1 would call both FIXABLE with high confidence; neither has a solution |
| Arch, $243.25\text{ N}$, one fixed increment | failed, 0 cut-backs | The same wrong call by R1 |
| Plastic beam, $990.35\text{ N}$, $H = 100\text{ MPa}$ | converged, stiffness ratio 0.0012 | A solve that finishes can also pass below R2a's threshold, so stopping a running solve on it alone (sections 5.4 and 7.2) is not safe |
| Plastic beam, $990.35\text{ N}$, $H = 20\text{ MPa}$ | failed at $t = 0.9639$ ($954.6\text{ N}$) | Consistent with its curve, which ends at $260\text{ MPa}$ |

- **R1 is not evidence of a solution.** A run with fixed increments and no cut-backs says only that stepping was never tried. Its verdict should be UNCERTAIN, with automatic stepping as the follow-up.
- **Displacement control does not give the exact capacity under a force** (sections 5 and 6 say it does). Moving a whole face by the same amount is a different condition from a force spread over it; the limits differed by about 2% here, in either direction. A wanted load close to the measured peak is too close to call. The width of that margin still has to be measured.
- **`plastic_102` is 0.05% above the force limit, not 2%**, and that limit ($917.87\text{ N}$) was read from the failing force runs themselves, so its truth is not independent as section 1 claims.
- **The 17/18 score and the leave-one-family-out result are not a test of the rules.** The rules were written after seeing all 18 cases, only 9 of which failed, and the script that scored them is not in the repository. New cases that the rules' author has not seen are needed.

---

## 1. The 18 Matched Cases and Their Independently Established Truths

Every case uses Puzzle's shipped generic materials (`structural_steel`, `ptfe`) where available. Idealised constitutive models (zero-hardening plasticity $H = 0$, bilinear hardening $H = 2000\text{ MPa}$, and Neo-Hookean elastomer $C_{10} = 0.5\text{ MPa}, D_1 = 10^{-7}\text{ Pa}^{-1}$) are explicitly marked as idealised and carry no claimed handbook source.

Three truth categories are used:
- **CONVERGES**: static equilibrium exists and the solve converges cleanly as set up.
- **FIXABLE**: static equilibrium exists for the exact same physics, but the solve fails as set up; only numerical settings (stepping, contact stiffness, weak springs for a closing gap, or element order/shape) need to change.
- **NO SOLUTION**: no static equilibrium exists on the intended branch at the full applied load; only a change to the physical problem (lower load, displacement control, added support, hardening/geometry change) can give one. Cases where CalculiX still exits 0 on an unseated or jumped branch are additionally marked **wrong/jumped state**.

| # | Case ID | Family | Truth | Wrong state? | Truth argument (independent of the failing run) |
|---|---|---|---|---|---|
| 1 | `plastic_090` | Plastic collapse | CONVERGES | No | 80×10×10 mm steel cantilever, idealised $H=0$ ($\sigma_y=250\text{ MPa}$). Euler–Bernoulli plastic hinge $M_p/L = 781.25\text{ N}$; displacement-controlled calibration on the same 4 mm tet10 mesh plateaus at $900.32\text{ N}$ (+15.2% triaxial root restraint; free-tip force limit $917.87\text{ N}$). Applied $810.3\text{ N}$ is well below collapse. |
| 2 | `plastic_098` | Plastic collapse | CONVERGES | No | Applied $882.3\text{ N}$ ($0.98 \times 900.32\text{ N}$) is below both the displacement-controlled ($900.3\text{ N}$) and force-controlled ($917.9\text{ N}$) collapse limits. |
| 3 | `plastic_102` | Plastic collapse | NO SOLUTION | No | Applied $918.33\text{ N}$ exceeds both $900.32\text{ N}$ (disp-controlled) and the exact 3D force-controlled collapse plateau $917.87\text{ N}$ (0.05% above collapse — extreme near-miss). No static equilibrium exists under small-strain $H=0$ plasticity. |
| 4 | `plastic_110` | Plastic collapse | NO SOLUTION | No | Applied $990.35\text{ N}$ exceeds the $917.87\text{ N}$ collapse limit by 7.9% (and disp-controlled $900.32\text{ N}$ by 10%). |
| 5 | `plastic_110_hardening` | Plastic collapse | CONVERGES | No | Identical geometry and $990.35\text{ N}$ load with idealised bilinear hardening $H = 2000\text{ MPa}$: moment capacity grows with curvature, so static equilibrium exists. |
| 6 | `arch_below_095` | Snap-through | CONVERGES | No | Symmetric half of a shallow parabolic steel arch ($a = 50\text{ mm}$, rise $7\text{ mm}$, $t = 1.2\text{ mm}$, $b = 10\text{ mm}$, NLGEOM). Displacement-controlled crown push (`arch_disp_through`) peaks at $P_{\text{snap}} = 238.48\text{ N}$ ($u_y = -2.50\text{ mm}$; uniform-force peak $233.0\text{ N}$) then drops to a $91.61\text{ N}$ trough. Applied $226.56\text{ N}$ lies on the stable pre-snap branch ($u_y = -1.87\text{ mm}$). |
| 7 | `arch_above_102` | Snap-through | NO SOLUTION | No | Applied $243.25\text{ N}$ exceeds both the uniform-force limit ($233.0\text{ N}$) and displacement-controlled peak ($238.48\text{ N}$); no pre-snap equilibrium exists. |
| 8 | `arch_above_105_jump` | Snap-through | NO SOLUTION (near branch) | **Yes (jumped)** | Applied $250.40\text{ N}$ exceeds the pre-snap limit point; with 5 coarse increments Newton leaps past the unstable branch and converges onto the far inverted tension branch ($u_y = -11.36\text{ mm}$, 6.1× pre-snap deflection). Verified by `arch_above_105_jump__half_inc` (20 inc), which fails at the limit point ($t = 0.9306$). |
| 9 | `arch_disp_through` | Snap-through | CONVERGES | No | Prescribed crown displacement $-15\text{ mm}$ uniquely parameterises the entire S-curve through the limit point and trough, directly measuring $P_{\text{snap}} = 238.48\text{ N}$. |
| 10 | `friction_under_095` | Contact & friction | CONVERGES | No | Squat 10×10×6 mm steel block on fixed steel base, $\mu = 0.30$, step 1 $N = 1000\text{ N}$, step 2 lateral $F_x = 285\text{ N} = 0.95\,\mu N$. Overturning eccentricity $e = 285\times 3/1000 = 0.86\text{ mm} < 1.67\text{ mm}$ kern (no lift-off); Coulomb equilibrium holds ($u_{\max} = 0.82\,\mu\text{m}$). |
| 11 | `friction_over_105_no_ws` | Contact & friction | NO SOLUTION | No | Step 2 lateral $F_x = 315\text{ N} = 1.05\,\mu N > 300\text{ N}$, `weak_springs="never"`. By rigid-body equilibrium no static balance exists above load fraction $300/315 = 0.95238$. Verified by `disp_ctrl` follow-up peaking at exactly $300.00\text{ N}$. |
| 12 | `friction_over_105_ws` | Contact & friction | NO SOLUTION | **Yes (unseated)** | Same $315\text{ N} > \mu N$ overload with Puzzle's default `weak_springs="auto"`. CalculiX exits 0 by sliding the block $9.38\text{ mm}$ (11,500× larger than `095`) until the weak springs absorb the $14.99\text{ N}$ excess; Puzzle logs `weak_springs_carry`. |
| 13 | `contact_chatter_fixable` | Contact & friction | FIXABLE | No | Thin steel cantilever pushed across a 2 mm gap onto a fixed frictional stop ($\mu = 0.4$, $F_y = -1500\text{ N}$, $F_x = 900\text{ N}$), `stiffness="accurate"`, `fixed_increments=True`, `increments=1`. Both parts are fixed; unique equilibrium verified by `softer` ($t=1.0$, 0 cutbacks, $u_{\max} = 2.22\text{ mm}$) and `half_inc` ($t=1.0$, $u_{\max} = 2.20\text{ mm}$). |
| 14 | `missing_support_free_x` | Support vs gap | NO SOLUTION | No | Steel block held in $y$ and $z$ only (completely unheld in $x$) under $F_x = 100\text{ N}$, NLGEOM. $\sum F_x \neq 0$: rigid-body translation mechanism, no static equilibrium. |
| 15 | `closing_gap_no_ws` | Support vs gap | FIXABLE | No | Unheld steel block separated by a $0.02\text{ mm}$ gap from a fixed steel wall, pushed into the wall at $10\text{ MPa}$ ($1000\text{ N}$), frictionless contact, `weak_springs="never"`. Static equilibrium exists once the gap closes; verified by `weak_springs="auto"` ($t=1.0$, wall reaction $999.96\text{ N}$, weak springs carry $0.043\text{ N} = 0.0043\%$). |
| 16 | `elastica_fixed_one_inc` | Numerics only | FIXABLE | No | Slender steel strip (200×10×1.2 mm, NLGEOM, $F_y = -250\text{ N}$) with `fixed_increments=True, increments=1`. Conservative elastic elastica has a unique static equilibrium; verified by `half_inc` (20 inc, $t=1.0$, $u_{\max} = 0.234\text{ m}$). |
| 17 | `hyperelastic_tet10_invert` | Numerics only | FIXABLE | No | 20 mm idealised Neo-Hookean cube under prescribed 50% compression + 60% shear on Puzzle's default `tet10` mesh (`element_order=2`, 10 inc). Strongly elliptic displacement problem has a smooth equilibrium; verified directly on `tet4` ($2.0\text{ s}$, 0 cutbacks) and `hex8` ($2.1\text{ s}$, 0 cutbacks, $u_{\max} = 16.5\text{ mm}$). |
| 18 | `slow_contact_cutbacks` | Slow but fine | CONVERGES | No | Same well-posed cantilever-onto-stop model as #13 with automatic cut-backs (`fixed_increments=False`, `stiffness="accurate"`, `increments=1`). Undergoes 3 cut-backs and 160 iterations yet converges to $t=1.0$ ($u_{\max} = 2.21\text{ mm}$, matching the 20-increment fast-penalty solve to 0.5%). |

Two additional companion wrong-state checks were run as follow-ups:
- `snap_hook__1inc_tunnel`: PTFE cantilever hook driven $+14\text{ mm}$ over a steel ramp in 1 increment (`increments=1`) exits 0 in **2 iterations** with **0 active contact elements** and **$0.00\text{ N}$ ramp reaction** — tunnelling straight through the ramp (`snap_hook__20inc_ref` takes 268 iterations and peaks at $1.24\text{ N}$).
- `missing_support_free_x__linear`: the unheld block solved linearly (`NLGEOM` off) exits 0 under PARDISO and silently returns **$u_{\max} = 2.54 \times 10^6\text{ m}$** (2,540 km) with zero warnings from CalculiX or Puzzle.

---

## 2. Measured Signals Across All 18 Cases

Definitions of key extracted signals (all computed by `benchmarks/convergence/signals.py`):
- **`t_end`**: step time (load fraction) of the last *converged* increment (`0.0` if increment 1 never converged).
- **`stiff_r`** (log secant stiffness ratio): $(\Delta u/\Delta t)_{\text{first}} / (\Delta u/\Delta t)_{\text{last}}$ from CalculiX's `largest increment of disp` and `increment size` across converged increments ($1.0$ = linear, $\to 0$ = stiffness collapsing, $>1$ = stiffening).
- **`frd_sr`** (partial `.frd` stiffness ratio): same ratio computed from global $\max \|u\|$ in converged `.frd` blocks (excludes CalculiX's unconverged aborted dump).
- **`extrap_t`**: linear extrapolation of inverse compliance $k(t) = \Delta t / \Delta u \to 0$ over the last 3–5 converged increments (predicts the load fraction where tangent stiffness vanishes).
- **`ceil`**: `Y` when increment size shrank below 2% of its initial value while the last 3 converged increments gained $< 0.015$ in load fraction.
- **`blowup`**: ratio of max `largest increment of disp` in the last attempt to the first converged increment's displacement increment; **`max_du`** is the largest `largest increment of disp` seen in the step (m).
- **`sliceY`**: maximum fraction of yielded nodes ($\text{PEEQ} > 10^{-4}$) in any 1/12 cross-sectional slab along the part's longest axis (from partial `.frd`).
- **`r_loc` / `c_loc`**: fraction of iterations in the last attempt where the largest residual force / largest displacement correction sat on the **same single node** ($1.0$ = completely pinned to one node).
- **`cElCh`**: number of iterations in the last increment where `Number of contact spring elements` changed.

| Case ID | Truth | OK | Time (s) | `t_end` | Conv inc | Cut | Iter | `stiff_r` | `frd_sr` | `extrap_t` | `ceil` | `blowup` | `max_du` (m) | `u_max` (m) | `sliceY` | `r_loc` | `cElCh` | Today's `diagnose()` |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---:|---:|---:|---|
| `plastic_090` | CONVERGES | Y | 3.0 | 1.0000 | 10 | 0 | 23 | 0.652 | 0.335 | 2.052 | N | 1.53 | 1.38e-4 | 9.98e-4 | 0.70 | 0.33 | 0 | — |
| `plastic_098` | CONVERGES | Y | 3.1 | 1.0000 | 10 | 0 | 26 | 0.272 | 0.073 | 1.282 | N | 3.68 | 3.59e-4 | 2.12e-3 | 0.87 | 0.40 | 0 | — |
| `plastic_102` | NO_SOL | N | 6.1 | 0.9995 | 22 | 7 | 135 | 0.0000 | 0.0000 | — | Y | 9.09e6 | 6.48e4 | 223 | 0.99 | 0.27 | 0 | `cutbacks` |
| `plastic_110` | NO_SOL | N | 5.2 | 0.9268 | 15 | 6 | 98 | 0.0000 | 0.0000 | — | Y | 1.32e7 | 4.17e6 | 140 | 0.98 | 0.27 | 0 | `cutbacks` |
| `plastic_110_hardening` | CONVERGES | Y | 3.1 | 1.0000 | 10 | 0 | 26 | 0.0449 | 0.027 | 1.052 | N | 22.3 | 2.16e-3 | 5.28e-3 | 0.96 | 0.50 | 0 | — |
| `arch_below_095` | CONVERGES | Y | 4.3 | 1.0000 | 20 | 0 | 46 | 0.160 | 0.104 | 1.170 | N | 6.26 | 2.17e-4 | 1.87e-3 | — | 1.00 | 0 | — |
| `arch_above_102` | NO_SOL | N | 6.9 | 0.9580 | 30 | 8 | 130 | 0.00169 | 0.00088 | 0.9580 | Y | 1.01 | 1.63e-3 | 2.48e-3 | — | 1.00 | 0 | `cutbacks`, `chattering` |
| `arch_above_105_jump` | NO_SOL* | Y | 3.7 | 1.0000 | 8 | 1 | 42 | 0.00617 | 0.617 | — | N | 20.2 | 1.14e-2 | 1.14e-2 | — | 0.29 | 0 | `chattering` |
| `arch_disp_through` | CONVERGES | Y | 5.4 | 1.0000 | 30 | 0 | 63 | 1.000 | 1.000 | — | N | 1.00 | 5.00e-4 | 1.50e-2 | — | 0.50 | 0 | — (`large_strain`) |
| `friction_under_095` | CONVERGES | Y | 8.1 | 1.0000 | 10 | 0 | 43 | 0.811 | 6.78 | 3.306 | N | 1.23 | 6.42e-8 | 8.18e-7 | — | 0.43 | 1 | — |
| `friction_over_105_no_ws` | NO_SOL | N | 31.1 | 0.9523 | 12 | 9 | 303 | 0.00039 | 0.0155 | 0.9690 | N | 1.62e15 | 4.15e10 | 2.02e-6 | — | 0.52 | 59 | `cutbacks` |
| `friction_over_105_ws` | NO_SOL* | Y | 9.6 | 1.0000 | 10 | 0 | 58 | 6.0e-6 | 5.7e-5 | 1.160 | N | 1.75e5 | 9.10e-3 | 9.38e-3 | — | 0.31 | 14 | — (`weak_springs_carry`) |
| `contact_chatter_fixable` | FIXABLE | N | 3.6 | 0.0000 | 0 | 0 | 8 | — | — | — | N | — | 0.180 | — | — | 0.25 | 7 | *(empty!)* |
| `missing_support_free_x` | NO_SOL | N | 2.4 | 0.0000 | 0 | 5 | 30 | — | — | — | N | — | 1.60e7 | — | — | 0.20 | 0 | `cutbacks`, `chattering` |
| `closing_gap_no_ws` | FIXABLE | N | 18.9 | 0.0000 | 0 | 5 | 360 | — | — | — | N | — | 4.31e7 | — | — | 0.08 | 191 | `cutbacks` |
| `elastica_fixed_one_inc` | FIXABLE | N | 2.1 | 0.0000 | 0 | 0 | 9 | — | — | — | N | — | 2.19 | — | — | 0.78 | 0 | *(empty!)* |
| `hyperelastic_tet10_invert` | FIXABLE | N | 6.6 | 0.6734 | 18 | 8 | 93 | 0.0334 | 0.938 | 0.6735 | Y | 0.026 | 40.3 | 1.08e-2 | — | 1.00 | 0 | `cutbacks` |
| `slow_contact_cutbacks` | CONVERGES | Y | 22.5 | 1.0000 | 4 | 3 | 160 | 165 | 20.8 | — | N | 0.006 | 0.180 | 2.21e-3 | — | 0.40 | 3 | — |

*\* `arch_above_105_jump` and `friction_over_105_ws` exited 0 on a jumped / unseated state; see Section 1.*

### Force balance & energy note
- **Force balance on converged increments** (from `job.dat` `TOTALS=ONLY` and `job.frd` `FORC`): even on failed runs, every converged increment satisfies global equilibrium to $\sim 10^{-5}$ (`plastic_102` and `plastic_110` both reach exact support reaction $R_y = 917.87\text{ N}$ and $917.86\text{ N}$; `arch_above_102` reaches $R_y = 233.02\text{ N}$; `friction_over_105_no_ws` reaches $R_x = -299.99\text{ N}$). Summing `FORC` over all nodes gives residual imbalance $< 0.05\text{ N}$.
- **Energy balance**: Puzzle's CalculiX writer (`src/puzzle/adapters/calculix/inp.py`) does **not** write `*ENERGY PRINT` or `*ENERGY FILE` (`has_energy_print: false` on all 18 decks), so CalculiX emits no strain/external/artificial energy table today. Adding `*ENERGY PRINT` to `.inp` is optional for future work, but was not needed to separate our cases.

---

## 3. What Puzzle Reads Today vs What CalculiX Writes

| Signal | Available in CalculiX output? | Where in CalculiX files | Read by Puzzle today (`calculix/progress.py` / `progress.py`)? |
|---|---|---|---|
| Step, increment, attempt, size, step time | Yes | `solver.log` & `job.sta` | **Yes** (`Step`, `Increment`, `Converged`) |
| Relative force residual & disp correction (%) | Yes | `solver.log` & `job.cvg` | **Yes** (`Iteration.residuals`, `criteria`) |
| Active contact element count (`CONT. EL.`) | Yes | `solver.log` (`Number of contact spring elements = N`) & `job.cvg` | **Yes** (`Iteration.contact`), but `diagnose()` never reads `Iteration.contact`! |
| **Absolute `largest increment of disp` ($\Delta u$)** | **Yes** | `solver.log`: `largest increment of disp= <val>` | **No** — parsed only as denominator of `corr/incr`, then discarded! |
| **Absolute `time avg. force` and `largest residual force`** | **Yes** | `solver.log`: `time avg. force= ...`, `largest residual force= ...` | **No** — ratio only, raw values discarded! |
| **Worst residual / correction node ID and DOF** | **Yes** | `solver.log`: `... in node <N> and dof <D>` | **No** — regex stops before `in node`! |
| **Fixed-increment divergence error** | **Yes** | `solver.log`: `*ERROR: solution seems to diverge; please try` | **Bug/gap** — `_FINAL` in `calculix/progress.py` omits `"solution seems to diverge"`, so `Diverged(final=True)` is never emitted, `st.failed` stays `""`, and `run_progress` reports `"running or stopped"`! |
| **Deck metadata** (has contact, plasticity, fixed increments, NLGEOM) | **Yes** | `job.inp` (and `Project` schema) | **No** — `diagnose(events)` only sees `list[Event]`, not deck/model context! |
| **Partial `.frd` & `.dat` on failed runs** | **Yes** | `job.frd` (converged increments + 1 aborted final dump), `job.dat` (`TOTALS=ONLY` reactions) | **No** — `run_study` raises `StudyError` on exit 201 and never inspects partial `.frd` or `.dat`! |
| **PEEQ section spread** | **Yes** | `job.frd` (`PE` blocks of converged increments) | **No** — unread on failed runs! |
| **Weak-springs attachment to partially held bodies** | N/A | `src/puzzle/weak_springs.py` (`held_by_contact_only`) | **Gap** — `weak_springs="always"` skips any part that has even one `displacement` feature (e.g. $y=0, z=0$ while $x$ is free), so `missing_support_free_x__weak_springs` received no springs. |

---

## 4. Critique of Today's `diagnose()` on All 18 Cases

Today's `progress.diagnose()` in `src/puzzle/progress.py` produced misleading, wrong, or missing advice on **9 of the 11 non-trivial cases**:

1. **Wrong "use more increments" on every mid-run `NO_SOLUTION` failure (`plastic_102`, `plastic_110`, `arch_above_102`, `friction_over_105_no_ws`)**:
   `diagnose()` fires `cutbacks` saying *"the increments are too large for the model... Use more increments, ramp the load"*. On all four cases, doubling increments (`__half_inc`) fails at the exact same load fraction (`0.9995`, `0.9268`, `0.9580`, `0.9524`) at 1.26×–1.69× the runtime cost.
2. **False `chattering` ("contact chattering — nodes opening and closing in turn") on NO-CONTACT models (`arch_above_102`, `arch_above_105_jump`, `missing_support_free_x`)**:
   `_chatters()` checks only whether the residual alternates sign over $\ge 10$ iterations, without checking whether the model even has contact (or whether `Iteration.contact` changed). It advises *"Try a smaller contact stiffness (penalty)"* on single-part models with zero contacts!
3. **Silent failure (`diagnoses = []`, `status = "running or stopped"`) on fixed-increment divergence (`contact_chatter_fixable`, `elastica_fixed_one_inc`)**:
   Because `"solution seems to diverge"` is missing from `_FINAL` in `calculix/progress.py`, `st.failed` is empty and `diagnose()` returns an empty list — even though both are the easiest possible `FIXABLE` cases (`fixed_increments=True` blocked cut-backs).
4. **Misleading `cutbacks` on `hyperelastic_tet10_invert`**:
   Advises *"Use more increments, ramp the load"*. Running 40 increments (`__half_inc`) fails at the exact same `t = 0.6734` (1.43× cost), whereas switching from `tet10` to `tet4` or `hex8` solves cleanly in 0.30×–0.33× the time!
5. **No wrong-state screening on converged runs (`arch_above_105_jump`, `snap_hook__1inc_tunnel`, `missing_support_free_x__linear`)**:
   `diagnose()` returns nothing (or false `chattering` on `arch_above_105_jump`) when CalculiX exits 0 on an inverted arch, a tunnelled contact, or a 2,540 km linear rigid-body drift. (`friction_over_105_ws` is the one exception where Puzzle's separate `weak_springs_carry` message catches the unseated block, though `diagnose()` itself still returns `[]`.)
6. **Good behaviour to preserve**: `diagnose()` correctly stays silent (`[]`) on `slow_contact_cutbacks` (3 cut-backs, 160 iterations, converged) because `cutbacks` requires `s.failed`.

---

## 5. Separating FIXABLE from NO_SOLUTION (and Early Detection)

### 5.1 Single-Signal Ablation on the 9 Failing Cases (4 FIXABLE vs 5 NO_SOLUTION)

No single signal alone separates all 9 failing cases cleanly:

| Single rule (predicts `NO_SOLUTION` when true) | Acc | TP / 5 | TN / 4 | False positives (FIXABLE called NO_SOL) | False negatives (NO_SOL called FIXABLE) |
|---|---:|---:|---:|---|---|
| `cutbacks >= 3` | 7/9 | 5/5 | 2/4 | `closing_gap_no_ws`, `hyperelastic_tet10_invert` | *(none)* |
| `ceiling_stalled` | 6/9 | 3/5 | 3/4 | `hyperelastic_tet10_invert` | `friction_over_105_no_ws`, `missing_support_free_x` |
| `stiffness_ratio < 0.005` | **8/9** | 4/5 | **4/4** | *(none)* | `missing_support_free_x` (no converged inc) |
| `frd_stiffness_ratio < 0.02` | **8/9** | 4/5 | **4/4** | *(none)* | `missing_support_free_x` (no converged inc) |
| `disp_blowup > 1e3` | 7/9 | 3/5 | 4/4 | *(none)* | `arch_above_102`, `missing_support_free_x` |
| `max_du > 100 m` | 7/9 | 4/5 | 3/4 | `closing_gap_no_ws` | `arch_above_102` |
| `has_inc_too_small` | 7/9 | 4/5 | 3/4 | `hyperelastic_tet10_invert` | `missing_support_free_x` |
| `not has_fixed_diverge` | 7/9 | 5/5 | 2/4 | `closing_gap_no_ws`, `hyperelastic_tet10_invert` | *(none)* |
| `r_loc < 0.8` | 5/9 | 4/5 | 1/4 | `contact_chatter_fixable`, `closing_gap_no_ws`, `elastica_fixed_one_inc` | `arch_above_102` |

**Key takeaway**: global secant stiffness collapse (`stiffness_ratio < 0.005`, corroborated by partial-`.frd` `frd_stiffness_ratio < 0.02`) is by far the single strongest discriminator for mid-run failures — **0 false positives** and **4/4** on every mid-run `NO_SOLUTION` case across plastic collapse, elastic snap-through, and Coulomb friction slip! Its only miss among the 9 failing cases is `missing_support_free_x`, which never completes increment 1 so it has no secant stiffness curve to measure.

### 5.2 Combined Physical Rule Set (4 Failure Rules + 4 Converged Screens)

Rather than fitting a complex classifier to 18 cases, we keep **four failure rules** and **four converged-state screens**, each with one physically justified threshold:

**For failed runs (`solved_ok == False`):**
- **R1 — Fixed-increment cutoff → `FIXABLE`** (high confidence): `has_fixed_increments` and `cutbacks == 0`. *Physical reason*: the solver was forbidden from cutting back and diverged on one full-load step; automatic stepping was never tried.
- **R2a — Global stiffness collapse → `NO_SOLUTION`** (high confidence): `converged_increments >= 2` and `stiffness_ratio < 0.005` (and `frd_stiffness_ratio < 0.02` when `.frd` is readable). *Physical reason*: structural tangent stiffness fell by $>200\times$ below its initial elastic value — well below realistic metal strain hardening ($H/E \approx 0.01\text{–}0.05$; compare `plastic_110_hardening` at `0.0449`). Signals a limit point, plastic collapse hinge (reinforced when `max_slice_yielded_fraction > 0.85`), or Coulomb slip threshold.
- **R2b — Uncontacted rigid-body blow-up at $t = 0$ → `NO_SOLUTION`** (high confidence): `converged_increments == 0`, `not has_contact`, and `max_du > 100 m`. *Physical reason*: displacement jumps exceeding 100 m on the first increment of a non-contact structure indicate an unconstrained rigid-body mode.
- **R3 — Contacted unheld blow-up at $t = 0$ → `UNCERTAIN` (recommend `weak_springs="auto"`)**: `converged_increments == 0`, `has_contact`, and `max_du > 100 m`. *Physical reason*: indistinguishable at $t = 0$ from a rigid-body mechanism because a body separated by a gap is free until contact closes. One cheap `weak_springs="auto"` follow-up separates a closing gap (springs carry $<0.1\%$) from an unseated/overloaded body (`weak_springs_carry`).
- **R4 — Single-node stall with healthy global stiffness → `FIXABLE`** (medium confidence; recommend element/mesh follow-up): `converged_increments >= 2`, `frd_stiffness_ratio >= 0.05`, and `resid_node_loc >= 0.80`. *Physical reason*: global load-deflection response shows no structural softening (`0.938` on `hyperelastic_tet10_invert`), yet Newton is locked on a single node — characteristic of local mid-edge element folding or a local corner defect rather than loss of global equilibrium.
- **Fallback**: `UNCERTAIN` — report the evidence and propose the cheapest discriminating follow-up.

**For converged runs (`solved_ok == True`), screening for wrong/jumped states:**
- **W1**: `weak_springs_carry` present → **`WRONG_STATE`** (catches `friction_over_105_ws`).
- **W2**: `has_contact`, `iterations <= 2`, and `contact_el_max in (0, None)` → **`SUSPECT_WRONG` (possible tunnelling)** (catches `snap_hook__1inc_tunnel`; 0 false alarms on `snap_hook__20inc_ref` or any other contact case).
- **W3**: `u_max > 100 m` → **`WRONG_STATE` (unconstrained drift)** (catches `missing_support_free_x__linear`).
- **W4**: `nlgeom`, `not has_plasticity`, `stiffness_ratio < 0.02`, and `disp_blowup_ratio > 10` → **`SUSPECT_WRONG` (possible snap-through jump; verify with finer increments)** (catches `arch_above_105_jump`; 0 false alarms on `arch_below_095`, `arch_disp_through`, or `slow_contact_cutbacks`).

### 5.3 Overall Accuracy and Leave-One-Family-Out (LOFO) Validation

- **All 18 cases (without follow-ups)**: **17/18 exact hits, 1 honest `UNCERTAIN` (`closing_gap_no_ws` → immediately settled to `FIXABLE` by the 4.0 s weak-springs follow-up), 0 wrong calls.**
- **Companion wrong-state checks**: **3/3 exact hits** (`snap_hook__1inc_tunnel`, `snap_hook__20inc_ref`, `missing_support_free_x__linear`).
- **Leave-one-family-out (LOFO) on all 6 families**:
  - Holding out each of the 6 families in turn gives **0 wrong calls** on every held-out family (17 hits, 1 `UNCERTAIN` on `support_gap`).
  - **Rule-ablation LOFO**: if `R4` (motivated by `hyperelastic_tet10_invert`) is removed before seeing `numerics_only`, `hyperelastic_tet10_invert` falls safely to **`UNCERTAIN`** (NOT a wrong call, because `stiffness_ratio = 0.0334` and `frd_stiffness_ratio = 0.938` both stay safely above `R2a`). Likewise, removing `R2b` before seeing `support_gap` drops `missing_support_free_x` safely to **`UNCERTAIN`**.
  - **Empirical threshold LOFO** (mid-run failures with `conv >= 2`): leaving each of the 4 families (`plastic_collapse`, `snap_through`, `contact_friction`, `numerics_only`) out in turn and placing the threshold at the geometric midpoint of the remaining families' max `NO_SOLUTION` (`0.00039–0.00169`) and min `OK/FIXABLE` (`0.0334–0.0449`) gives thresholds in `0.0036–0.0087` and passes **4/4 held-out families** (a ~20× separation margin).

### 5.4 How Early Can Hopeless Runs Be Stopped?

Evaluating the log-only rules (`R2a`, `R2b`, `R3`) on truncated prefixes after cut-backs 1, 2, and 3:

| Case | Truth | After cut-back 1 | After cut-back 2 | After cut-back 3 | Earliest decisive point |
|---|---|---|---|---|---|
| `plastic_110` | NO_SOL | **NO_SOL** (40% iters, `stiff_r=6.3e-5`) | **NO_SOL** (48%) | **NO_SOL** (56%) | **Cut-back 1 (40% of run)** |
| `plastic_102` | NO_SOL | UNCERTAIN (21%, `stiff_r=0.26`) | **NO_SOL** (37%, `stiff_r=1.7e-4`) | **NO_SOL** (50%, `stiff_r=5e-6`, `ceil=Y`) | **Cut-back 2 (37% of run)** |
| `missing_support_free_x` | NO_SOL | **NO_SOL** (37%, `max_du=1.6e7 m`) | **NO_SOL** (53%) | **NO_SOL** (70%) | **Cut-back 1 (37% of run)** |
| `closing_gap_no_ws` | FIXABLE | **UNCERTAIN:ws** (33%, `max_du=4.3e7 m`) | UNCERTAIN:ws (50%) | UNCERTAIN:ws (67%) | **Cut-back 1 (33%)** — stop & turn on `weak_springs`! |
| `friction_over_105_no_ws` | NO_SOL | UNCERTAIN (35%, `blowup=4.3e16`!) | UNCERTAIN (39%, `stiff_r=0.010`) | UNCERTAIN (62%, `blowup=2.5e16`) | Cut-back 1 if failed-attempt `max_du > 1e6 m` is counted; else at cut-back 5+ |
| `arch_above_102` | NO_SOL | UNCERTAIN (47%, `stiff_r=0.14`, `extrap=1.09`) | UNCERTAIN (49%, `stiff_r=0.073`, `extrap=1.04`) | UNCERTAIN (59%, `stiff_r=0.022`, `extrap=0.979`) | **Cut-back 6 (80%)** for `stiff_r < 0.005` (cut-back 4 / 65% if `ceil=Y & extrap < 1.0`) |
| `hyperelastic_tet10_invert` | FIXABLE | UNCERTAIN (20%, `stiff_r=0.97`) | UNCERTAIN (38%, `stiff_r=0.81`) | UNCERTAIN (46%, `stiff_r=0.69`) | Never falsely called `NO_SOL` |
| `slow_contact_cutbacks` | CONVERGES | UNCERTAIN (8%, `max_du=0.18 m`) | UNCERTAIN (29%, `t=0.25, stiff_r=1.0`) | UNCERTAIN (97%, `t=0.75, stiff_r=19.3`) | **0 false alarms** at all cut-backs! |

**Honest limit on early stopping**: Plastic collapse, rigid-body modes, and closing-gap blow-ups betray themselves by **cut-back 1–2 (33%–40% of iterations)**, saving 60%+ of wasted runtime. By contrast, a smooth elastic snap-through (`arch_above_102`) softens smoothly with no huge displacement blow-up until right at $K_T \to 0$: it only crosses `extrap_t < 1.0 & ceiling_stalled` at cut-back 4 (65% of iterations) and `stiffness_ratio < 0.005` at cut-back 6 (80%). An early-stop rule that tried to catch `arch_above_102` at cut-back 1 (`stiff_r = 0.144`) would risk false alarms on stiffening/yielding solves like `plastic_110_hardening` (`stiff_r = 0.045`).

---

## 6. Cheap Follow-Up Runs: Costs, What They Settle, and Empirical Traps

All 37 follow-ups were measured against their parent run's wall time (`cost = wall_followup / wall_parent`):

| Parent case (truth) | Follow-up | OK | Cost vs orig | Measured outcome | What it settles |
|---|---|---|---:|---|---|
| `plastic_102` (NO_SOL, 6.1 s) | `half_inc` (20 inc) | N | 1.46× (8.9 s) | Stalls at exact same `t=0.9995` | Confirms hard load ceiling (not step size) |
| | **`disp_ctrl`** (-8 mm) | **Y** | **0.67× (4.1 s)** | Support reaction plateaus at **`900.32 N < 918.3 N`** | **Settles NO_SOLUTION decisively (cheaper than original!)** |
| | `elastic` | Y | 0.29× (1.7 s) | Converges cleanly (`u_max=0.90 mm`) | Isolates plasticity as the cause |
| | `coarse_mesh` (6 mm) | **Y (TRAP!)** | 0.40× (2.5 s) | **Falsely converges** (`t=1.0`, `u_max=6.85 mm`) | **TRAP**: coarse tet10 locking raises limit load past 1.02×! |
| | `fine_mesh` (2.8 mm) | N | 2.08× (12.6 s) | Fails even earlier (`t=0.9938`) | Confirms collapse is physical, not a coarse-mesh artifact |
| `plastic_110` (NO_SOL, 5.2 s) | `half_inc` (20 inc) | N | 1.50× (7.7 s) | Stalls at exact same `t=0.9268` | Confirms hard ceiling ($0.9268 \times 990.4 = 917.9\text{ N}$) |
| | `elastic` | Y | 0.33× (1.7 s) | Converges cleanly (`u_max=0.97 mm`) | Isolates plasticity |
| `arch_above_102` (NO_SOL, 6.9 s) | `half_inc` (40 inc) | N | 1.26× (8.7 s) | Stalls at exact same `t=0.9580` | Confirms limit point |
| | **`disp_ctrl`** (-8 mm) | **Y** | **0.61× (4.2 s)** | Reaction peaks at **`238.48 N`** then drops to `97.6 N` | **Settles snap-through limit point decisively (0.61× cost!)** |
| | `linear_geom` | Y | 0.28× (1.9 s) | Converges in 1 inc | Isolates geometric nonlinearity |
| | `stabilise` (crown spring) | Y | 0.63× (4.3 s) | Converges, but support carries only `189.5 N` of `243.2 N` (`22%` in spring!) | Spring carries non-negligible load → confirms true instability |
| | `coarse_mesh` (3.5 mm) | N | 0.83× (5.7 s) | Fails at `t=0.9580` | Not a mesh artifact |
| `arch_above_105_jump` (WRONG, 3.7 s) | **`half_inc`** (20 inc) | **N** | **1.69× (6.3 s)** | **Fails at `t=0.9306`** (`u_max=2.47 mm` vs `11.4 mm`) | **Exposes the limit point the 5-inc run jumped over!** |
| `friction_over_105_no_ws` (NO_SOL, 31.1 s) | `half_inc` (20 inc) | N | 1.56× (48.7 s) | Stalls at exact same `t=0.9524` ($= 1/1.05$) | Confirms hard Coulomb ceiling (expensive: 48.7 s!) |
| | **`disp_ctrl`** (0.1 mm) | **Y** | **0.21× (6.6 s)** | Reaction plateaus at **`300.00 N < 315 N`** | **Settles Coulomb overload at 1/5th the cost!** |
| | `no_friction` | N | 0.63× (19.5 s) | Fails at `t=0.0` | Proves friction was sole x-restraint |
| | `bonded` | Y | 0.07× (2.2 s) | Converges cleanly | Rules out material/BC errors |
| | **`weak_springs`** (`auto`) | Y | **0.31× (9.6 s)** | Converges, `weak_spring_force = 15.0 N` (`weak_springs_carry`), slides `9.38 mm` | **Settles unseated overload at 0.31× cost!** |
| `contact_chatter_fixable` (FIXABLE, 3.6 s) | **`softer`** (`fast`, 20 inc) | **Y** | 4.85× (17.3 s) | Converges cleanly, **0 cutbacks** (`u_max=2.22 mm`) | **Settles FIXABLE (and is the fix!)** |
| | `half_inc` (auto, 20 inc) | Y | 8.36× (29.9 s) | Converges cleanly, 1 cutback (`u_max=2.20 mm`) | Confirms FIXABLE |
| | `no_friction` | Y | 2.84× (10.2 s) | Converges (different sliding state, `13.8 mm`) | Isolates friction as chatter driver |
| `missing_support_free_x` (NO_SOL, 2.4 s) | `half_inc` | N | 1.02× (2.5 s) | Fails at `t=0.0` | Not step size |
| | `weak_springs` (`always`) | **N (GAP!)** | 1.05× (2.6 s) | **Still fails**: Puzzle's `weak_springs` ignores parts with partial `displacement` BCs! | Reveals a Puzzle gap; needs modal/rigid-body check instead |
| | `linear` | **Y (TRAP!)** | 0.72× (1.8 s) | Silently returns **`u_max = 2.54e6 m`** | Confirms zero-stiffness rigid-body DOF |
| `closing_gap_no_ws` (FIXABLE, 18.9 s) | `half_inc` (`ws=never`) | N | 1.02× (19.3 s) | Still fails at `t=0.0` | Stepping alone cannot close an unheld gap |
| | **`weak_springs`** (`auto`) | **Y** | **0.21× (4.0 s)** | Converges cleanly, wall takes `999.96 N`, springs take **`0.043 N` (0.0043%)**, no warning | **Settles FIXABLE at 1/5th the cost (and is the fix!)** |
| | `adjust` (`ws=never`) | N | 0.67× (12.6 s) | Reaches `t=0.4`, still fails (y, z, rot unheld on frictionless face) | Shows gap closure alone isn't enough when lateral DOFs are free |
| `elastica_fixed_one_inc` (FIXABLE, 2.1 s) | **`half_inc`** (auto, 20 inc) | **Y** | 4.05× (8.3 s) | Converges cleanly (`u_max=0.234 m`) | **Settles FIXABLE (and is the fix!)** |
| | `linear` | Y | 0.85× (1.7 s) | Converges in 1 inc | Isolates NLGEOM |
| `hyperelastic_tet10_invert` (FIXABLE, 6.6 s) | `half_inc` (40 inc, `tet10`) | **N (TRAP!)** | 1.43× (9.4 s) | **Stalls at exact same `t=0.6734`!** | **TRAP**: constant `t_end` under `half_inc` does NOT prove `NO_SOLUTION` when `frd_sr ~ 1`! |
| | **`tet4`** (`order=1`) | **Y** | **0.30× (2.0 s)** | Converges cleanly, **0 cutbacks** (`u_max=16.2 mm`) | **Settles FIXABLE (mid-edge folding) at 0.30× cost!** |
| | **`hex8`** (`hexahedra`, `order=1`) | **Y** | **0.33× (2.1 s)** | Converges cleanly, **0 cutbacks** (`u_max=16.5 mm`) | **Settles FIXABLE at 0.33× cost!** |
| | `elastic` (`ptfe`, `tet10`) | N | 0.83× (5.4 s) | Fails even earlier (`t=0.3028`) | Proves distortion is kinematic (`tet10`), not hyperelastic law |
| | `fine_tet10` (2.8 mm) | N | 2.25× (14.8 s) | Fails slightly earlier (`t=0.6232`) | Finer `tet10` still folds at clamped corners |

### Three Empirical Traps Any Follow-Up Rule Must Respect
1. **The `half_inc` ceiling trap**: `hyperelastic_tet10_invert` stayed pinned at `t = 0.673445` vs `0.673447` when increments were quadrupled (10 → 40). "Halving increments didn't move `t_end`" proves `NO_SOLUTION` **only when global stiffness collapsed** (`frd_stiffness_ratio < 0.05`) — NOT when global stiffness is healthy (`0.938`) and a single quadratic element is folding!
2. **The `coarse_mesh` locking trap**: `plastic_102__coarse_mesh` (6 mm) *converged* even though `plastic_102` (4 mm) and `plastic_102__fine_mesh` (2.8 mm) have no solution, because coarse elements stiffen plastic limit loads by a few percent. Never treat a coarser mesh converging on a near-miss plastic failure as proof of equilibrium — use **displacement control** instead (0.67× cost, physically exact).
3. **Displacement control beats `half_inc` on both cost AND decisiveness**: On every load-limit failure (`plastic_102`, `arch_above_102`, `friction_over_105_no_ws`), displacement control was **cheaper than the original failing run** (0.21×–0.67× wall time, vs 1.26×–1.56× for `half_inc`) AND directly returned the exact physical capacity ($900.3\text{ N}$, $238.5\text{ N}$, $300.0\text{ N}$).

---

## 7. Proposed Toolset Design (Design Only — No `src/` Changes Yet)

### 7.1 Extend `CalculixProgress` and `progress.py` Data Collection
Before changing any agent-facing tool, capture the missing CalculiX signals cleanly:
1. **`src/puzzle/adapters/calculix/progress.py`**:
   - Add `"solution seems to diverge"` (and `"nonpositive jacobian"`) to `_FINAL` so fixed-increment divergences emit `Diverged(final=True)` and set `st.failed`.
   - Record raw `disp_incr_abs` (`largest increment of disp=`) and worst-residual / worst-correction `(node, dof)` on `Iteration` (optional fields, backwards-compatible with `progress.loads`).
2. **`src/puzzle/progress.py` (or new `src/puzzle/convergence_diagnosis.py`)**:
   - Fix `_chatters()` so it only diagnoses contact chattering when contact is active (`Iteration.contact is not None` and contact count actually changed, or residual oscillates on a contact model), never on single-part non-contact arches or free blocks.
   - Add a `partial_summary(run_folder)` reader for failed CalculiX runs that safely inspects the converged prefix of `job.frd` and `job.dat` (explicitly excluding CalculiX's unconverged aborted dump by matching `converged_increments`), computing `stiffness_ratio`, `frd_stiffness_ratio`, `extrapolated_limit_t`, `ceiling_stalled`, `disp_blowup_ratio`, `max_du`, `resid_node_concentration`, `max_slice_yielded_fraction`, and `contact_el_changes`.
   - Add `assess_convergence(events, run_folder, deck_info)` implementing rules `R1`–`R4` and `W1`–`W4`, returning a structured `ConvergenceAssessment` with `verdict`, `confidence`, `cause`, `evidence` (plain numbers + thresholds), `early_stop_recommended` (when running), and `recommended_followup`.

### 7.2 Additions to `run_progress` (`src/puzzle/agent/mcp.py`)
Keep all existing keys of `run_progress` unchanged for compatibility, and add one top-level `assessment` object:
- `verdict`: one of `"converged_ok"`, `"converged_suspect"`, `"converged_wrong_state"`, `"fixable"`, `"no_solution"`, `"uncertain"`.
- `confidence`: `"high"`, `"medium"`, or `"low"`.
- `cause`: short machine-readable tag (`"fixed_increments"`, `"plastic_collapse"`, `"limit_point"`, `"friction_overload"`, `"missing_support"`, `"closing_gap_unheld"`, `"local_element_distortion"`, `"snap_through_jump"`, `"contact_tunnelling"`, `"weak_springs_carry"`, `"unknown"`).
- `summary`: 1–2 plain-English sentences stating the verdict, the key numbers, and why.
- `evidence`: structured dictionary of the measured quantities (`t_reached`, `stiffness_ratio`, `frd_stiffness_ratio`, `extrapolated_limit_t`, `disp_blowup_ratio`, `max_disp_incr_m`, `resid_node_concentration`, `max_slice_yielded_fraction`, `contact_el_changes`, `weak_spring_share`, `deck_flags`) so an agent can verify or disagree.
- `next_action`: structured suggestion (`"none"`, `"apply_setting"`, `"run_probe"`, `"change_physics"`), with concrete arguments (e.g. `probe="disp_control"`, `probe="weak_springs"`, `probe="linear_elements"`, or `fix={"fixed_increments": False, "increments": 20}`).
- When status is `"running or stopped"`: include `early_stop`: `bool` + reason when `R2a` or `R2b` already triggers with high confidence (e.g. `stiffness_ratio < 0.005` after cut-back 2, or `max_du > 100 m` at $t = 0$ with no contact).

### 7.3 New MCP Tool: `diagnose_probe` (Guided Cheap Follow-Up Runner)
Add one new run-command tool `diagnose_probe(study, probe, ...)` in `src/puzzle/agent/mcp.py` (registered in `src/puzzle/agent/toolsets.py` under the `"solvers"` group, gated through `Session._run_command` and `budget.Gate` just like `run_study` per ADR 0090 package 3, running on an **in-memory copy** into `.puzzle/runs/probes/` so the project itself is never mutated!).

Supported `probe` values (each maps to a deterministic, cheap model modification and returns a structured interpretation):
1. `"weak_springs"`: enables `weak_springs="auto"` (and for partially constrained single-part bodies, optionally adds a tiny diagnostic elastic support $10^{-6} E V / L^2$ in unheld directions so `missing_support_free_x` is also covered!). Reports whether it converged and what fraction of the load the springs carried (`< 0.1%` → closing gap, **FIXABLE**; `> 1%` → unseated/overloaded/unheld, **NO_SOLUTION**).
2. `"disp_control"`: replaces a force/pressure load on a named selection with a prescribed displacement in the same direction (sized from the failed run's `u_max` or a user/agent value) and reports the support reaction curve $R(u)$ — specifically whether $R$ peaks or plateaus below the originally requested force (**settles plastic collapse, snap-through, and friction overload at 0.2×–0.7× cost**).
3. `"softer_steps"`: disables `fixed_increments`, sets `increments=20`, and optionally softens contact stiffness (`stiffness="fast"`). Reports whether `t_end` moved (or reached `1.0`).
4. `"linear_elements"`: switches `element_order=1` (or `hexahedra`, order 1) on the copy to test quadratic mid-edge folding when `frd_stiffness_ratio >= 0.05` and `resid_node_loc >= 0.8`.
5. `"simplify_physics"`: one of `elastic_only`, `linear_geom`, `no_friction`, or `bonded` to isolate which nonlinearity causes the failure.
6. `"finer_increments"`: runs `2x`–`4x` increments on a `"converged_suspect"` solve (such as `arch_above_105_jump` or `snap_hook__1inc_tunnel`) to verify whether the equilibrium path is continuous or jumped/tunnelled.

### 7.4 Exact Wording Style for Verdicts (Evidence + Confidence + Room to Disagree)

Examples of the exact message style `run_progress` should return:

- **NO SOLUTION (high confidence — plastic collapse)**:
  > **Likely no static solution as posed (high confidence — plastic collapse).** Stopped at load fraction 0.9995 (7 cut-backs), where secant stiffness fell to <0.0001 of its initial elastic value, displacement increments grew 9.1×10⁶× (last converged $u_{\max} = 223\text{ m}$), and 99% of the root cross-section yielded ($\text{PEEQ}_{\max} = 1758$). Adding increments will not pass this limit. *To confirm or find the exact capacity*: run `diagnose_probe(study, "disp_control")` (expected cost ~0.6×) or add material hardening / reduce the load.
- **FIXABLE (high confidence — fixed increments)**:
  > **Likely fixable numerically (high confidence — fixed increments blocked cut-backs).** Diverged on increment 1 at iteration 9 (`*ERROR: solution seems to diverge`) with `fixed_increments=true` and 0 cut-backs; displacement predictor stayed bounded ($2.19\text{ m}$). *Suggested fix*: turn off `fixed_increments` and set `increments=20` (or verify with `diagnose_probe(study, "softer_steps")`).
- **FIXABLE (medium confidence — local element distortion)**:
  > **Likely fixable numerically (medium confidence — local element distortion).** Stalled at load fraction 0.673 (8 cut-backs), but global `.frd` secant stiffness remained healthy (93.8% of initial) with bounded displacement ($10.8\text{ mm}$) while 100% of iterations in the last attempt pinned the worst residual on node 337 (tet10 mesh). Smaller increments alone rarely fix quadratic-tet folding. *Suggested check*: run `diagnose_probe(study, "linear_elements")` (expected cost ~0.3×) or switch to hexahedra.
- **UNCERTAIN (needs cheap follow-up — unheld at $t = 0$ with contact)**:
  > **Cannot tell yet whether this is fixable or unposed (low confidence — unheld body at $t=0$ with contact).** Increment 1 diverged with rigid-body-scale displacement ($4.3\times 10^7\text{ m}$) while contact elements swung 191 times (`contact_only_hold` warning). This happens both when a closing gap merely needs weak springs and when a body can never seat. *To settle cheaply*: run `diagnose_probe(study, "weak_springs")` (expected cost ~0.25×); if it converges with weak springs carrying <0.1% of the load, it is fixable.
- **CONVERGED SUSPECT (possible jump / tunnelling)**:
  > **Converged, but verify the branch (medium confidence — possible snap-through jump).** Reached $t = 1.0$, but stiffness dropped to 0.6% of initial mid-run and displacement jumped 20× in one increment ($u_{\max} = 11.4\text{ mm}$). On a non-plastic NLGEOM model this can mean Newton leaped across a limit point onto a far equilibrium branch. *To check*: run `diagnose_probe(study, "finer_increments")`.

### 7.5 Updates to `src/puzzle/agent/skills/solve-progress.md`
Add a concise **"Can this solve converge, or is there no solution?"** section instructing the agent to:
1. Read `run_progress` → `assessment` (`verdict`, `confidence`, `evidence`, `next_action`) before changing solver settings.
2. Never blindly double increments when `stiffness_ratio < 0.005` or `verdict == "no_solution"`; run `diagnose_probe(..., "disp_control")` instead to measure the true capacity.
3. On `verdict == "uncertain"`, run the single suggested `diagnose_probe` rather than guessing.
4. On `verdict` in `("converged_suspect", "converged_wrong_state")`, warn the user and check `weak_springs_carry`, `finer_increments`, or `contact_results` before trusting the numbers.
5. Never treat a coarser mesh converging on a near-miss plastic failure as proof of equilibrium.

### 7.6 Files That Would Change in Implementation (Next Task)
- `src/puzzle/adapters/calculix/progress.py` — parse `disp_incr_abs`, `(node, dof)` on residual/correction, add `"solution seems to diverge"` and `"nonpositive jacobian"` to `_FINAL`.
- `src/puzzle/progress.py` — add optional fields on `Iteration`, guard `_chatters()` against non-contact runs, integrate `ConvergenceAssessment`.
- `src/puzzle/convergence_diagnosis.py` *(new)* — partial `.frd`/`.dat` reader, stiffness/extrapolation/node-concentration/PEEQ-spread metrics, rules `R1`–`R4` and `W1`–`W4`, and `diagnose_probe` runner.
- `src/puzzle/commands/model.py` & `src/puzzle/commands/session.py` — add `RunDiagnosticProbe` run command (budget-gated).
- `src/puzzle/agent/mcp.py` & `src/puzzle/agent/toolsets.py` — expose `assessment` in `run_progress`, add `diagnose_probe` in `"solvers"` group.
- `src/puzzle/agent/skills/solve-progress.md` & `src/puzzle/help/pages/guides/` — document the verdicts, probes, and traps (regenerate reference with `scripts/build_help.py`).
- `src/puzzle/weak_springs.py` — *(optional follow-up)* consider whether `weak_springs="always"` should also support partially constrained bodies with free rigid-body DOFs, or whether diagnostic probes handle that separately.
- **ADR recommendation**: amend **ADR 0054** (Solve progress and diagnosis) rather than opening a new ADR, as this extends `run_progress` and `diagnose()` with convergence-feasibility assessment and diagnostic probes; optionally add a cross-reference note in **ADR 0056** (contact tool) and **ADR 0080** (weak springs).

---

## 8. Limits and Suggested Unseen Validation Cases

### Honest Limits of This Study
1. **Small sample (18 cases, 6 families, CalculiX only)**: Thresholds (`stiffness_ratio < 0.005`, `frd_stiffness_ratio < 0.02`, `max_du > 100 m`, `resid_node_loc >= 0.80`) were chosen from physical arguments and passed LOFO across all 6 families, but they have not yet been stress-tested on large industrial meshes (100k+ nodes), multi-step preload+load sequences, or other solvers (Code_Aster, MOOSE).
2. **Smooth elastic limit points are hard to stop very early**: `arch_above_102` did not cross `stiffness_ratio < 0.005` until cut-back 6 (80% of iterations), though `ceiling_stalled & extrapolated_limit_t < 1.0` fired at cut-back 4 (65%).
3. **Model-scale dependence of `max_du > 100 m`**: For microscopic (MEMS, $\mu\text{m}$) or giant civil (100 m bridge) models, normalizing `max_du` against the mesh bounding-box diagonal $L_{\text{box}}$ (e.g., `max_du > 100 * L_box`) is strictly cleaner and scale-invariant than a fixed 100 m threshold — we recommend `max_du / L_box > 100` in the implementation!
4. **Element-inversion message**: CalculiX did not print `*ERROR: nonpositive jacobian` on `hyperelastic_tet10_invert` (it diverged on Newton cut-backs before element inversion was logged), so explicit Jacobian-error handling should still be wired alongside `R4`.

### Suggested Kinds of Unseen Cases (For Testing the Future Toolset — Not Built Here)
1. **Bolted flange lift-off & preload loss**: pretensioned joint pushed past gapping/separation load (near-miss below vs above bolt failure/lift-off, with frictional contact and bolt pretension step).
2. **Bifurcation buckling of an imperfect column**: slender column with a small geometric imperfection pushed to $0.95$, $1.02$, and $1.10 \times P_{\text{Euler}}$ under NLGEOM (tests whether `stiffness_ratio` and `extrapolated_limit_t` catch Euler buckling as cleanly as shallow-arch snap-through).
3. **Thermal-plastic ratcheting / high-temperature softening**: steel structure with temperature-dependent `yield_strength(T)` heated past the point where yield stress drops below the dead load (no mechanical load increase, yet plastic collapse occurs!).
4. **Press-fit / shrink-fit interference with too-large step**: heavy interference (`offset` contact) that fails at 1 increment (FIXABLE via `increments=20` or softer penalty) vs one with excessive interference causing plastic collapse of the thin outer hub (NO SOLUTION).
5. **Notched tensile bar necking under NLGEOM + plasticity**: geometric softening ($dA/d\varepsilon < 0$) creating a Considère ultimate-load peak even WITH positive true-stress hardening (tests force control past UTS vs displacement control through necking!).
6. **Multi-body mechanism with a missing rotational constraint**: a shaft or link pinned along one line (free to spin about that axis) under a slight torque — tests rotational rigid-body blow-up where `max_du / L_box` grows in radians × radius rather than pure translation.
7. **Tight tolerance on a noisy frictional contact (FIXABLE)**: a well-posed frictional assembly where a user sets `tolerance=1e-9` and CalculiX stalls at `1e-5` (FIXABLE by restoring default tolerance, NOT a load limit).
8. **Scale-extremes sanity check**: a 1 mm MEMS flexure (to verify `max_du / L_box` scaling) and a 10 m steel frame.
