# Stage 02 — Commute Demand

## Purpose

Stage 2 converts approved resident and job marginals plus an observed commute seed into a commute-only base demand. It does not add terminal, university, or hospital demand, and it does not regenerate Stage 1 map artifacts.

## Inputs and boundary

Inputs are approved source receipts, building/node records, administrative crosswalks, commute-purpose O/D seed data, and an environment-provided routing service when routing is explicitly authorized. Source data stays outside Git. Profiles use source identifiers and portable references only. Full-city preprocessing, demand rebuilds, and full OSRM reruns are outside this migration.

## Component contract

| Component | Contract | Cheap regression |
| --- | --- | --- |
| 2A marginal preparation | Equal, non-negative resident/job zone marginals with receipt metadata. | Exact totals |
| 2B building allocation | Supplied suitability weights, deterministic fallback, and conservation. | Allocation total |
| 2C nodes | Aggregate to the configured base-point budget without changing totals. | Budget and totals |
| 2D zones | Deterministically map every node to one approved zone. | Unique complete mapping |
| 2E O/D preparation | Retain only approved O/D scope and supported seed pairs. | Selected pair set |
| 2F IPF/RAS | Balance supported positive cells; do not create structural-zero cells. | Row/column residual |
| 2G integerization | Retain supported cells and preserve integer marginals exactly. | Exact marginals |
| 2H disaggregation | Split each administrative pair across supplied node weights exactly. | Pair conservation |
| 2I routing | Parse/cache environment-provided routing responses; mock or existing artifacts only. | Mock parser |
| 2J assembly | Commute-only point/population links, route fields, no orphan IDs. | Structural validation |

The compact implementation is dependency-free and operates only on supplied records. Production adapters may supply geospatial/table inputs, but must retain these invariants.

## Portable adapters and orchestration

`adapters.py` defines the external-data boundary: source-row canonicalization, portable `${SUBWAY_BUILDER_DATA}` template expansion, building input validation and allocation, building-to-node aggregation, deterministic zone assignment and frozen mapping serialization, node weights, and commute-only payload assembly. `orchestrate.py` documents the executable sequence from source adapters through validation. Missing external data raises a portable source/config error; no machine-local path is embedded in Git. `stage02_external_source.schema.json` defines the runtime source-profile fields.

## City profiles

`cities/<CITY>/commute.json` holds city-specific totals, base-point budget, O/D scope, and zero-zone policy. No `if city == ...` branch is permitted in common behavior.

SEL uses resident/job total `9,854,918` and a 15,000 base-point budget. Its reviewed administrative balancing preserved same-zone support and excluded external flows. TAE uses normalized resident/job total `1,095,792`, a 5,000 base-point budget, and internal/internal KTDB commute seed scope. TAE does not model external gateways or redistribute excluded external flows.

The historical TAE final population-group observation of 220 is INFORMATIONAL. It is neither a Stage 2 cap nor a profile parameter.

## Validation and approval gate

Run `python -m pipeline.stage02_commute.validate --city SEL` (and `TAE`) and the small unit suite. A production candidate additionally needs exact marginal/pair conservation, valid route fields, and no orphan links. Compare it to `reference/<CITY>/stage_baselines/stage02.json` by the stated mode.

Stage 2 approval freezes approved O/D scope, marginals, crosswalk policy, and node-linkage semantics. Changing any of them invalidates downstream Stage 3–5 assumptions.

## Provenance and limitations

The SEL contract was extracted from final representative seed, IPF, integerization, and node-disaggregation summaries. The TAE contract was extracted from the approved G3 policy lock and canonical v0.2.1 configuration. Existing routed artifacts may be analyzed read-only. Full routing remains `NOT_RUN` pending separate approval.
