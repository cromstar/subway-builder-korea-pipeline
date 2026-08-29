# Stage 3 — Terminal Demand

Transport-hub demand is an additive layer over the Stage 2 commute payload.
`transport_hub.py` supplies generic, profile-driven source receipts, exact
activity conversion, stable largest-remainder integerization, resident-origin
allocation, routable O/D construction, group sharding, and additive merging.

City data lives in `cities/<CITY>/transport_hub.json`; generic modules have no
city-specific control flow. A production candidate must still provide certified
Stage 2 payload, approved evidence/receipt inputs, and routing inputs; it fails
closed if any required input or invariant is unavailable. See the durable
[Stage 3 methodology](../../docs/03_terminal_demand.md), including the
game-facing `point.jobs`, `AIR_`, and endpoint-`popIds` contracts.
