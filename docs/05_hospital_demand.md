# Stage 05 — Hospital Demand

Stage 5 adds approved patient/guardian hospital demand only. Inventory/activity,
internal-share policy, conversion, existing-resident origins, routing, and merge
are parameter-driven; the common engine never selects coefficients.

SEL preserves `internal_share = 0.82` as a fixed planning/policy parameter,
not a data-derived finding, and `0.45` as its fixed approved conversion policy.
Staff, medical tourism, ambulance, and interhospital transfer are not separate
additive demand.

TAE also preserves a fixed 0.82 planning factor, but uses approved
activity-specific conversion coefficients: outpatient `0.35` and
admission/discharge `0.25`. There is no implicit SEL `0.45` fallback.

The hospital-only layer uses approved destination IDs, supplied origin weights,
and route fields; it merges append-only with Stage 0–4 payload without mutating
it. Raw activity data remains outside Git. Full hospital OSRM reruns are not
run in this migration.
