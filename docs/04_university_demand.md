# Stage 04 — University Demand

Stage 4 (`UNIVERSITY_SPECIAL_DEMAND`) adds student commute demand by **physical
campus**, never by an institution name alone. It is strictly additive to the
certified Stage 3 payload: it neither reweights earlier residents/jobs nor
changes earlier routes. The portable sequence is campus inventory → approved
enrollment reconciliation → fixed `0.80` conversion → destination/origin O/D
→ routing → university-only layer → additive merge with the prior payload.

Raw enrollment pages and source tables stay outside Git. Records retain source
class/period/provenance and explicit campus allocation mode only.

## Inclusion, enrollment, and campus policy

Only a regular teaching campus with authoritative, compatible enrollment is
included. The required metric is active enrolled students (`재학생`), with
leave-of-absence students excluded. Graduate students are included only when
they are part of that authoritative active-student metric. Staff, admissions
quotas, and broad `재적학생` totals that include leave are never substitutes.
There is no dormitory adjustment.

An institution-wide total must not be silently split. A multi-campus allocation
requires an official campus value or explicit human-approved split/merge policy
recorded in the city profile/audit. A human exclusion, merge, or residual is
therefore data, not a generic city-name branch. Raw workbooks remain outside
Git; profile receipts retain the source filename, SHA-256, period, selected
metric, leave-exclusion contract, human policy, and auditable campus anchor.

SEL is conservative: official campus values are used and unresolved campus
splits are excluded. TAE permits only its recorded approved equal-split or
historical-ratio proxy cases. These differences live in city profiles, not
city-name branches.

## Conversion and merge

The approved conversion is `official compatible campus enrollment × 0.80`.
Campus capacities are integerized globally with round-half-up target selection
and stable largest-remainder tie breaking. No staff demand or new commute-rate
estimate is added.

Each approved campus has one destination point at a sourced campus anchor.
Its integer capacity is distributed proportionally and deterministically across
the certified Stage 2 residential origin pool; it is never allocated from a
workplace pool. Every resulting resident → campus O/D is routed, checkpointed,
and must succeed before atomic candidate promotion.

## Game-facing contract

For each university destination, `point.jobs` equals the summed inbound Stage
4 flow. Every Stage 4 population group is listed in both its residence point's
and destination point's `popIds`, and both endpoint IDs must resolve.

Subway Builder identifies university display semantics by ID rather than an
extra point type field: destination IDs use `UNI_<campusId>` and university
population IDs use `UNI_<campusId>__UORIGIN_<stable-index>...`. This is the
same prefix emitted for `amenity=university` by the legacy map generator and
recognized by the package categorizer. Do not replace it with an undocumented
metadata or icon field.

## Fail-closed certification

The profile declares its approved campus count, enrollment total, and Stage 4
flow. Receipt hash mismatch, missing leave exclusion, invalid anchor, failed
route, collision, dangling endpoint, jobs/inbound mismatch, display-prefix
mismatch, group-cap breach, or additive conservation failure aborts the build.
Certification requires deterministic rebuild evidence, focused/shared/full
regression, canonical-integrity checks, and a human game smoke. Generated
payloads, route checkpoints, raw disclosure files, OSRM graphs, smoke packages,
and detailed local audits are not versioned by default.

## Regression

SEL methodology total 454,733 and canonical same-popIds total 444,314 are
separate provenance states (`PARTIALLY_INCLUDED / STRONG`). TAE's 5,349
populations totaling 118,057 are exact canonical carry-forward
(`CONFIRMED_INCLUDED / STRONG`). Full university OSRM reruns are not run here.
