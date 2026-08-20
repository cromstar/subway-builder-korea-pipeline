# Stage 4 — University Demand migration report

## Result

PASS for HQ review. Stage 4 ports portable physical-campus enrollment, approved allocation, fixed 0.80 conversion, destination/origin records, routing-compatible additive layer, and merge behavior. No Stage 5 work, full city build, or full university OSRM rerun occurred.

## City policy separation

SEL uses official campus values and conservatively excludes unverified splits. TAE supports only its approved equal-split or historical-ratio proxy records. Neither rule is selected with a city-name branch; profiles declare allowed allocation modes.

## Canonical baselines

SEL final methodology is 11,429 populations totaling 454,733; canonical same-popIds total is 444,314. O/D and route fields are preserved, but 209 sizes changed: `PARTIALLY_INCLUDED / STRONG`. TAE has 5,349 populations totaling 118,057 with exact size/O-D-route preservation: `CONFIRMED_INCLUDED / STRONG`.

## Validation and safety

Ten focused synthetic tests and SEL/TAE profile validation passed. Tests cover enrollment receipt and physical campus validation, official/equal/ratio/excluded allocation, rejection of unapproved split, 0.80 conversion, deterministic origin allocation, routing parser reuse, university layer validation, and non-mutating additive merge. No raw enrollment source, generated demand, canonical ZIP, OSRM graph, secret, or machine-local canonical path was introduced.
