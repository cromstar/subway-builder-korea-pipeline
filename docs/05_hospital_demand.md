# Stage 05 — Hospital Demand

Stage 5 adds approved patient/guardian hospital demand only. Facility review
selects eligible hospitals and retains HIRA provider identity, official
permitted-bed receipt, source period, address, and anchor provenance.
Inventory/activity, conversion, existing-resident origins, routing, and merge
are parameter-driven; the common engine never selects a city's coefficients.

SEL preserves `internal_share = 0.82` as a fixed planning/policy parameter,
not a data-derived finding, and `0.45` as its fixed approved conversion policy.
Staff, medical tourism, ambulance, and interhospital transfer are not separate
additive demand.

TAE also preserves a fixed 0.82 planning factor, but uses approved
activity-specific conversion coefficients: outpatient `0.35` and
admission/discharge `0.25`. There is no implicit SEL `0.45` fallback.

The hospital-only layer uses approved destination IDs, supplied origin weights,
and route fields; it merges append-only with Stage 0–4 payload without mutating
it. Raw activity data remains outside Git. Legacy migration evidence did not
run full hospital OSRM reruns; every newly enabled city profile must do so
before certification.

## KWJ full-map fallback

KWJ may use the recovered SEL bed-proxy only when a city policy explicitly
approves it. The policy is `FULL_MAP_ATTRIBUTION`: all modeled demand is
allocated across the map's residential-origin pool, with no external-origin
subtraction. The SEL 0.82 external-attribution factor is not reused; the
separate 0.82 bed-occupancy input remains part of the recovered proxy.

This fallback is not a universal city policy: it is appropriate only after
facility review establishes that comparable direct utilization receipts are
unavailable. Where proxy mode is approved, direct outpatient/admission/
discharge data may be validation-only; patient-days never substitute for
admissions, and ED volume is not mandatory. The full-map rule is a modelling
scope decision, not a claim that every actual patient lives within the map.

Use one sourced physical destination point per approved hospital. Distribute
the integer demand deterministically over existing Stage 2 residential origins
only, preserve Stage 2/3/4 demand unchanged, and route every resulting O/D.
Profiles must fail closed for missing/changed bed receipts, unsupported
external-flow policy, unapproved facility, invalid anchor, route failure,
capacity mismatch, group-cap breach, dangling link, or additive-conservation
failure. Global round-half-up followed by deterministic largest remainder
preserves the approved capacity total.

Hospital data identity uses `HOSP_<hospitalId>` for destination and Stage 5
population IDs. `point.jobs` equals inbound hospital flow, and each group is
listed in both endpoint `popIds`. The current game renderer has no dedicated
`HOSP_` icon or patient UI; generic workplace-style rendering is an accepted
renderer limitation, not a loss of hospital-demand identity. Renderer changes
are outside this pipeline's scope.

Certification requires receipt verification, deterministic rebuild evidence,
destination jobs and endpoint-popId validation, routing conservation, shared
regression, canonical-integrity checks, and a human game smoke. Detailed
source audits, raw HIRA workbooks, route checkpoints, candidates, and smoke
packages remain local rather than versioned; versioned profiles carry only
reproducible provenance references and hashes.
