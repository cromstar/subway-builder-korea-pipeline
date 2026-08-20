# Golden Baseline plan

The `migration/reference/` tree is a compact, Git-safe regression contract. It records canonical ZIP identity and tested semantic signatures; it never includes canonical ZIPs or raw inputs.

Metric modes: `EXACT` (same scalar/hash), `SEMANTIC` (same identity despite representation), `BOUNDED` (only when an existing tolerance is preserved), and `INFORMATIONAL` (record only). No tolerance has been invented here.

Stage 3 keeps methodology and canonical totals separately: SEL airport methodology is 94,039 while canonical same-pop-ID flow is 92,621, with destination/O-D/distance/time identity preserved. Stage 4 similarly separates SEL methodology 454,733 from canonical 444,314; TAE Stage 4 is exact at 118,057. Stage 5 is exact for both cities.

The Stage 0–2 files intentionally contain only provenance/version placeholders until final/stable evidence is promoted. They must not become automated gates until their metrics are evidenced.
