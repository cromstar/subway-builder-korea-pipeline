# Stage 04 — University Demand

Stage 4 adds student commute demand by **physical campus**, never by an
institution name alone. The portable sequence is campus inventory → approved
enrollment reconciliation → fixed `0.80` conversion → destination/origin O/D
→ routing → university-only layer → additive merge with the prior payload.

Raw enrollment pages and source tables stay outside Git. Records retain source
class/period/provenance and explicit campus allocation mode only.

## Allocation policy

Supported modes are `OFFICIAL_CAMPUS_VALUE`, `APPROVED_EQUAL_SPLIT`,
`APPROVED_HISTORICAL_RATIO`, and `EXCLUDED_UNVERIFIED`. Equal/historical split
requires explicit approved proxy evidence; it is never a default.

SEL is conservative: official campus values are used and unresolved campus
splits are excluded. TAE permits only its recorded approved equal-split or
historical-ratio proxy cases. These differences live in city profiles, not
city-name branches.

## Conversion and merge

The approved conversion is enrollment × 0.80 with deterministic half-up
integerization. No staff demand or new commute-rate estimate is added. The
university layer links base origins to campus destinations, preserves route
fields, and merges without mutating earlier-stage populations.

## Regression

SEL methodology total 454,733 and canonical same-popIds total 444,314 are
separate provenance states (`PARTIALLY_INCLUDED / STRONG`). TAE's 5,349
populations totaling 118,057 are exact canonical carry-forward
(`CONFIRMED_INCLUDED / STRONG`). Full university OSRM reruns are not run here.
