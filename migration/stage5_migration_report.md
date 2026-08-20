# Stage 5 — Hospital Demand migration report

## Result

PASS for HQ review. Stage 5 ports approved hospital inventory/activity records,
parameterized internal-share and conversion policy, deterministic origin
allocation, hospital-only layer, and append-only merge. No full city build or
hospital OSRM rerun occurred.

## Policy separation

SEL retains 0.82 as `FIXED_POLICY`, not data-derived, and 0.45 as its fixed
approved conversion. TAE retains 0.82 as a fixed planning factor but requires
activity-specific coefficients: outpatient 0.35 and admission/discharge 0.25.
The engine rejects a missing coefficient and never falls back to SEL 0.45.

## Canonical provenance

SEL: 44 destinations, 1,963 complete records, total 48,540; exact canonical
preservation and `CONFIRMED_INCLUDED / STRONG`. TAE: 7 destinations, 149
complete records, total 3,353; exact canonical preservation and
`CONFIRMED_INCLUDED / STRONG`.

## Validation and safety

Nine focused synthetic tests plus SEL/TAE profile validation passed. They cover
fixed/activity-specific conversion, missing coefficient rejection, deterministic
rounding/origin allocation, route parser reuse, layer/merge, and no mutation.
No raw hospital source, generated demand, canonical ZIP, OSRM graph, secret, or
machine-local canonical path was introduced.
