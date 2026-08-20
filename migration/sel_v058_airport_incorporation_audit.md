# SEL v0.5.8 airport-additive incorporation audit

## Conclusion

**PARTIALLY_INCLUDED** — **STRONG** evidence.

The legacy airport-additive semantic identity is directly present in canonical SEL v0.5.8: all 472 legacy airport pop IDs exist, their 472 job/residence pairs are identical, and every legacy driving-distance and driving-time value is identical. The four airport destination IDs and coordinates also match exactly.

The population allocation is not fully identical. Of the 472 preserved airport pop IDs, 356 have a changed `size`; their combined canonical total is **92,621**, versus the legacy airport-additive total **94,039** (delta **-1,418**). Therefore this is not an `EXACT_MATCH` or fully unchanged semantic carry-forward.

## Canonical package

- Path: `${SUBWAY_BUILDER_DATA}/canonical/SEL/0.5.8/SEL-v0.5.8.zip`
- ZIP SHA256: `98962ee43bdb7e073132d948a1314d1c4775bb7b53d3d338b8423ae692cdc33e`
- Parsed member: `demand_data.json.gz`
- Canonical demand structure: 15,119 points and 147,975 populations.

The compressed JSON was parsed in memory. Its full content was not printed.

## Legacy airport artifact and provenance

The selected final semantic artifact is:

`optimization/SEL-airport-additive-01/work/airport_additive_routing_v1/airport_additive_layer_routed.json`

Its SHA256 is `a2d750511b2b59e2a246a017b36aa4dddc971af6527f89ea7c3808e29fcdb8a1` and it is supported by the adjacent `SHA256SUMS`, routing report, and final routing log.

The airport candidate demand artifact is:

`optimization/SEL-airport-additive-01/output/SEL-v0.5.2-rc1-airport-additive-demand/demand_data.json.gz`

Its SHA256 is `26b29f1474f5f066c25430b1c9c7db5f7350f7ffc22b5ec477823d0013fd9c81`.

The package audit records that the candidate changed only `demand_data.json.gz` and its internal checksum relative to SEL v0.5.1 RC1, with 472 airport populations and total flow 94,039. The direct semantic delta against the retained pre-airport v0.5.1 demand artifact is exact: 472 added pop IDs totaling 94,039.

## Semantic comparison

| Signature item | Legacy airport result | SEL v0.5.8 result | Result |
|---|---:|---:|---|
| Destination IDs | 4 | 4 present | EXACT_MATCH |
| Destination coordinates | 4 | 4 identical | EXACT_MATCH |
| Airport pop ID set | 472 | all 472 present | EXACT_MATCH |
| Job/residence pairs | 472 | all 472 identical | EXACT_MATCH |
| Driving distances | 472 | all 472 identical | EXACT_MATCH |
| Driving times | 472 | all 472 identical | EXACT_MATCH |
| Full O/D tuple including `size` | 472 | 116 identical | PARTIAL_MATCH |
| Airport population total | 94,039 | 92,621 | PARTIAL_MATCH (-1,418) |

The deterministic hashes and all compact signatures are recorded in [sel_v058_airport_semantic_signature.json](sel_v058_airport_semantic_signature.json).

## Evidence-strength rationale

`STRONG` applies because identity-level links—not just aggregate totals—were verified directly in canonical v0.5.8: all legacy pop IDs, destinations, job/residence pairs, route distances, and route durations match. The changed `size` values prevent a fully confirmed unchanged inclusion.

## Unresolved gaps

- No retained airport candidate ZIP exists for direct ZIP SHA256 equality with SEL v0.5.8.
- No final assembly manifest explicitly names the airport RC1 candidate as a v0.5.8 input.
- The reason for the 356 changed population sizes and total -1,418 is not established by this audit. It could be a later controlled demand adjustment, but that must not be inferred without its own scoped provenance evidence.

## Safety confirmation

No SEL pipeline rebuild was run. No OSRM routing was rerun. The canonical ZIP, airport workspace, and source artifacts were not modified, moved, or deleted. No `.env`, API key, or secret was opened or output. No commit or push was made.
