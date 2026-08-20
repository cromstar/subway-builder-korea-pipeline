# Stage 2 — Commute Demand migration report

## Result

PASS for HQ review. The working tree contains portable contracts, profiles, small deterministic primitives, external-data adapters, orchestration, tests, and compact baseline metadata only. No full demand build, source preprocessing, or OSRM rerun was performed.

## Evidence inspected

- SEL v0.5.8 and TAE v0.2.1 canonical package configuration plus compressed demand structural summaries, read-only.
- Frozen Stage 0/1 reference metadata and `MIGRATION_SCOPE_v1` handoff.
- SEL final representative IPF, integerization, and node-disaggregation summaries.
- TAE approved G3 policy lock and normalization approval receipt.
- SEL legacy scripts listed in `stage2_script_provenance.tsv`.

## Component results

All 2A–2J components are `IMPLEMENTATION_PORTED` with `FULL_CITY_EXECUTION_NOT_RUN` in `stage2_component_status.json`. Approved core behavior remains in `pipeline/stage02_commute/core.py`; portable adapters are in `adapters.py`, the sequence contract is in `orchestrate.py`, and profile validation is in `validate.py`. The adapters accept only caller-supplied records or `${SUBWAY_BUILDER_DATA}` templates and cover source parsing, building input, node generation, deterministic zone assignment/frozen mapping serialization, node weights, and commute-only payload assembly. They do not make source, routing, or city-selection decisions.

## City findings

SEL: final representative summaries establish 9,854,918 resident/job total, 467 administrative zones, 165,982 IPF supported pairs, 150,613 positive integer admin pairs, and 281,488 node O/D pairs. Same-zone support is retained.

TAE: approved policy establishes normalized resident/job total 1,095,792, 5,000 base point budget, internal/internal commute scope, no external gateway, and no redistribution of excluded external flows. Zero-marginal policies for 140, 141, and 238 remain profile data. The historical 1,381,030.634886 seed flow and observed final group size 220 are INFORMATIONAL only.

## Regression and validation

`stage2_regression.json` records exact/semantic/informational modes. SEL and TAE profile validation passed. The Stage 2 core plus adapter suite passed 15 focused synthetic tests, including source rows → marginals → allocated buildings → nodes → zone mapping → IPF/integerization → node O/D → mocked route fields → commute-only payload. Canonical final payload totals are explicitly informational because Stage 3–5 add demand.

## Safety and scope

No raw SGIS, KTDB, building data, canonical ZIP, OSRM graph, generated demand, secret, or machine-local path was added. No Stage 3–5 file was changed. No full routing was run. External source availability remains an execution prerequisite, not an implementation-portability gap. Deferred non-blockers are recorded in `stage2_deferred_items.md`.
