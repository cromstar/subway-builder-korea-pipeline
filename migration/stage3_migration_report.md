# Stage 3 — Terminal Demand migration report

## Scope and result

PASS for HQ review. Stage 3 implements **AIRPORT ONLY**. Railway, bus, ferry, and other terminal types are explicitly `NOT_IMPLEMENTED` and reject rather than falling back to airport behavior. No Stage 4/5 code, full demand build, or full airport OSRM rerun was performed.

## Evidence inspected

- SEL v0.5.8 canonical demand and frozen airport semantic signature/audit.
- TAE v0.2.1 canonical demand airport records and TAE-0.1.9 compact airport release-candidate audits.
- Selected SEL and TAE airport scripts recorded in `stage3_script_provenance.tsv`.

## Implementation

`airport.py` validates airport-only activity records, applies explicitly provided conversion policy, deterministically splits terminals/origins, and creates routed airport additive layers. `merge.py` validates and merges an airport layer with a Stage 2 payload without mutating its input. `validate.py` validates portable city profiles and rejects non-airport types. Stage 2's route response parser is reused in focused tests.

## SEL baseline

Legacy methodology had four destinations and 472 airport populations totaling 94,039. Canonical SEL v0.5.8 contains all 472 pop IDs, destinations, coordinates, job/residence pairs, route distances, and route durations; only 116 full O/D tuples including size are exact. The 356 changed sizes give a canonical same-popIds total of 92,621. Classification remains `PARTIALLY_INCLUDED / STRONG`; the two totals are intentionally separate.

## TAE baseline

Canonical TAE v0.2.1 directly contains `AIR_Dae Airport_TDOM/TINT`, 173 airport populations, total 3,408, and semantic SHA256 `36a93781265c138ddd268fc58bf903500f8c8221db3861abe2218726dc9240c8`. TAE release-candidate audit records the same two-terminal 173/3,408 additive state and KAC 2025 source metadata. Without a retained final assembly manifest, classification is `PARTIALLY_INCLUDED / MODERATE`, not stronger.

## Validation and safety

Ten airport-focused synthetic tests and SEL/TAE profile validation passed. The end-to-end fixture connects activity → conversion → terminal split → origin distribution → mocked routed records → airport layer → Stage 2 merge → validation. Tests also cover route parser reuse, duplicate/orphan detection, and unsupported terminal rejection. No raw source, generated demand, canonical ZIP, OSRM graph, secret, or machine-local canonical path was introduced.
