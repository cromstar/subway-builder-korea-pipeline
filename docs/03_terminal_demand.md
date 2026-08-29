# Stage 03 — Transport-Hub Special Demand

## Purpose and approval sequence

Stage 3 adds observed interregional transport-hub demand to a certified Stage 2
commute payload. It is not a replacement, rebalance, or modification of Stage
2 demand. Source audit and human producer review happen before implementation;
implementation begins only with an approved, typed city profile.

The facility policy is `ALL_INTERREGIONAL_PASSENGER_TERMINALS_PLUS_HUMAN_REVIEW`:
consider every interregional passenger terminal, with review explicitly adding
or deferring candidates. There is no ridership threshold. A profile must state
the human-review result and is rejected if its declared policy, unit, or
catchment policy is invalid.

## Evidence, units, and provenance

The unit is `DAILY_ONE_WAY_PASSENGER_TRIP_EQUIVALENTS`. Prefer sources in this
order: official operator statistics, government/public statistics, then an
approved authoritative source. Profiles record an activity receipt, source
period, metric directionality, raw activity, period days, a stable source
identifier, and—when a supplied receipt file is used—its SHA-256.

`ARRIVALS_PLUS_DEPARTURES` and `BOARDINGS_PLUS_ALIGHTINGS` are bidirectional
metrics and must be divided by two exactly once after daily normalization. A
one-way source must not be halved. Do not fabricate missing passenger counts or
substitute timetable frequency multiplied by capacity, assumed load factor, or
arbitrary allocation of a terminal total.

Direct observed facility/mode catchment evidence is preferred. When it is not
usable, `FULL_MAP_ATTRIBUTION` is permitted only for a clearly interregional
hub with explicit human approval. Access-mode shares are diagnostic unless a
separate approval makes them an input. Do not use arbitrary catchment
multipliers or reuse coefficients from another city.

Raw downloads, detailed source-audit tables, routing checkpoints, OSRM graphs,
candidate packages, and smoke ZIPs are local provenance, not Git inputs. A
versioned profile references those materials through stable provenance
identifiers and receipt hashes; an execution supplies any local receipt root
explicitly.

## Spatial, population, and routing contracts

Create one destination point per approved facility, except an airport with
multiple passenger terminals uses one point per passenger terminal. Do not
split rail entrances/platforms or bus platforms. Facility capacities use stable
largest-remainder integerization; resident-origin allocation, O/D ordering,
and population sharding are deterministic.

Stage 3 routes every allocated O/D pair through the normal routing contract and
fails closed on missing origins, invalid routes, missing approved facilities,
missing evidence, or conservation failure. Population groups default to a
maximum of 200 and may be deterministically sharded at the same location; 400
is the hard maximum.

The resulting flow is additive:

```
final flow = certified Stage 2 base flow + Stage 3 special flow
```

## Game-facing destination contracts

For every special-demand destination, `point.jobs` must equal the summed inbound
flow of population groups whose `jobId` is that point. This is a generic game
visibility requirement, not city-specific metadata.

Airport destination point IDs must begin with `AIR_`, and airport population
groups must refer to that `AIR_` ID with `jobId`; Subway Builder uses this
prefix to render the airport icon. Every special-demand population group must
be listed in both its residence point's `popIds` and its destination point's
`popIds`. Missing endpoint references, dangling groups, over-cap groups, and
jobs/inbound-flow mismatches fail validation.

## Certification gates

Certification requires source audit, facility human review, reproducible
capacity validation, complete routing, additive conservation, deterministic
output, game visibility and airport-display contracts, endpoint-link integrity,
focused/shared/full regression, and any protected canonical-city integrity
checks. A data-insufficient case is a failure requiring new evidence or human
approval; it must not silently create demand.
