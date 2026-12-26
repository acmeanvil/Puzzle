# 0091. Keep future work in one list

- Status: Proposed
- Date: 2026-11-17

## Context

ADR 0090's review and its clean-up packages keep turning up work that is worth doing but is not part of the clean-up. ADR 0072 lists what earlier ADRs left unbuilt; this record is for work asked for since, so the clean-up can finish without growing. The maintainer opened it on 2026-11-17, while the ADR freeze still stands for everything else.

## Decision

Future work is listed here, each item with who asked, why, and what "done" means. An item becomes its own ADR (or an amendment to its source ADR) when it is taken up. Nothing here is built until the review's work is complete and pushed to `main`.

### 1. Preloaded bolts under temperature: the harder cases

Taken up 2026-12-25 as ADR 0117, its steps the cases listed here (step 1, cryogenic cool-down with expansion tables and NIST's reference data, built that day).

### 2. Unknown value keys on a feature are refused

Taken up 2026-12-25 as ADR 0015's amendment of that date (the code `unknown_value`).

### 3. Every material has a group

Taken up 2026-12-25 as ADR 0020's amendment of that date (the problem `material_group`, Materials → Set group…).

## Consequences

One place to look for what was asked and deferred. The list must be pruned as items are taken up, or it becomes a second ADR 0072.

## Alternatives considered

- **Add these to ADR 0072's list:** that list is what earlier ADRs promised and did not build; these are new requests.
- **One ADR per request now:** the freeze exists so the code settles first.
