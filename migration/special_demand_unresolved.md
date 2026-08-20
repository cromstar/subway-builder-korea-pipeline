# Special-demand provenance unresolved items

## Scope result

All 16 scripts in `scripts/special_demand/` concern SEL airport demand. They infer to Stage 3 (Terminal). No Stage 4 university or Stage 5 hospital script exists within this directory.

The scoped related workspaces do contain SEL university (Stage 4), SEL hospital (Stage 5), and TAE university evidence, but those scripts are outside `scripts/special_demand/**/*.py`; they were not inventoried as script provenance rows.

## Canonical ZIP comparison

The canonical packages inspected were:

| Package | SHA256 |
|---|---|
| `SEL-v0.5.8.zip` | `98962ee43bdb7e073132d948a1314d1c4775bb7b53d3d338b8423ae692cdc33e` |
| `TAE-v0.2.1.zip` | `d8efa387a7e0a361aa1e174cc1b4de9f39f0924cbf3099a3e780fa1e5fd22c34` |

Both archives contain a generic `demand_data.json.gz`, not separately named airport, university, or hospital outputs. The airport workspace has package evidence for `SEL-v0.5.2-rc1-airport-additive`, but no retained candidate ZIP whose SHA256 can be compared with canonical SEL v0.5.8. Therefore, none of the airport scripts has STRONG evidence of direct use in the final canonical SEL build.

## Proven facts

- Airport finalization outputs and input manifests have a final-hybrid SHA256 manifest under the scoped airport quality area.
- The airport layer build and routing runs have scoped workspace logs and SHA256SUMS.
- The candidate packager and installer are explicitly tied to SEL v0.5.2 RC1, older than the canonical SEL v0.5.8 package.
- `.env` files were not opened or read.

## Decisions required before migration

1. Confirm whether the Stage 3 implementation should reproduce airport-additive behavior, or only retain it as SEL historical reference.
2. If behavior is ported, define a city-neutral Terminal contract for capacity sources, regional allocation, routing, and package integration.
3. Select a provenance path that demonstrates whether the SEL v0.5.8 canonical `demand_data.json.gz` includes the airport addition. This should use a small approved manifest or hash-based diff—not a full rebuild.
4. Treat the v0.5.2 RC1 installer and packager as deprecated unless their release workflow remains deliberately supported.
5. Audit Stage 4 and Stage 5 scripts separately from their dedicated university and hospital workspaces; they are not represented by the airport-only `scripts/special_demand` directory.
