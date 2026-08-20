# Stage 03 — Terminal Demand

## Current implementation scope

**AIRPORT ONLY.** Railway, bus, ferry, and other terminal demand are
**NOT_IMPLEMENTED**. They must not inherit airport methodology automatically.

## Contract

Stage 3 converts an approved airport activity record through an explicitly
approved city/airport conversion policy, terminal split, deterministic origin
distribution, routing, and an airport additive layer. The layer is merged with
a validated Stage 2 commute payload without changing Stage 2 populations.

Only portable records, profiles, and source receipts belong in Git. Raw airport
activity data stays external. Full airport OSRM reruns are not part of this
migration; existing artifact evidence or a mocked route response is sufficient
for focused validation.

## Airport records and profiles

An activity record requires airport/terminal IDs, source ID and period,
activity type/value/unit, and provenance status. `terminal.json` stores only
airport terminals, source/provenance reference, conversion/origin policy
reference, and routing policy. It does not manufacture a source coefficient.

The generic conversion primitive accepts an explicitly supplied divisor and
rational multiplier; a city profile must provide approved policy values at
execution time. Terminal and origin split use deterministic integer allocation.

## Additive merge and validation

Airport populations must refer from a Stage 2 base origin to an airport
terminal point and preserve non-negative driving distance/seconds. Merge rejects
duplicate point/population IDs, leaves the base object unchanged, appends airport
`popIds` to its base origin copy, and validates all links deterministically.

## Canonical versus methodology state

SEL preserves two separate facts: legacy methodology produced 472 airport
populations totaling 94,039, while canonical SEL v0.5.8 preserves the same 472
identity/link/route records but totals 92,621; 356 sizes changed. This is
`PARTIALLY_INCLUDED / STRONG`, not an interchangeable total.

TAE v0.2.1 directly contains 173 airport populations totaling 3,408 for
`AIR_Dae Airport_TDOM/TINT`. Its release-candidate provenance is recorded as
`PARTIALLY_INCLUDED / MODERATE` because a final assembly manifest linking that
candidate to v0.2.1 was not retained.

## Approval gate and future extensions

Run the Stage 3 profile validator and airport tests. A full-city execution
additionally requires approved external activity/origin data and explicit HQ
authorization for any full routing. Future terminal types must implement their
own approved source, conversion, origin, routing, and regression contracts.
