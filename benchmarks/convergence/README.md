# Nonlinear convergence benchmark suite (CalculiX)

Eighteen matched nonlinear static cases across six families (plus 37 cheap diagnostic
follow-up runs) built to measure which solver signals separate **CONVERGES**,
**FIXABLE** (solution exists for the exact physics; only numerics need to change), and
**NO SOLUTION AS POSED** (no static equilibrium at the full load), as well as solves
that converge to a wrong or jumped state.

## Files

- `cases.py` — 18 self-contained case builders (`CASES`, `TRUTHS`), their ground truths
  and independent arguments, and 37 follow-up builders (`FOLLOWUPS`).
- `signals.py` — extracts convergence signals from a CalculiX run folder
  (`progress.jsonl`, `solver.log`, `job.sta`, `job.cvg`, partial `job.frd`, `job.inp`),
  including early-prefix snapshots after cut-backs 1, 2, and 3.
- `results.json` — measured signals and outcomes for all 18 cases and 37 follow-ups on
  CalculiX 2.23 (PARDISO).

See `docs/convergence-evidence.md` for the full analysis, leave-one-family-out
evaluation, follow-up cost table, critique of today's `diagnose()`, and the proposed
agent toolset design.
