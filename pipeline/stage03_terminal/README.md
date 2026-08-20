# Stage 3 — Terminal Demand

Current executable scope is **AIRPORT ONLY**. Airport demand is created as an
additive layer and merged without changing the Stage 2 commute payload.

Railway, bus, ferry/passenger, and other terminal demand are
**NOT_IMPLEMENTED**. Unsupported hub types fail validation and do not fall
back to airport methodology. See [the Stage 3 contract](../../docs/03_terminal_demand.md).
