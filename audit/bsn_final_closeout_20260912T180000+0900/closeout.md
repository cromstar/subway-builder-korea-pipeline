# BSN final closeout

The user smoke-tested and accepted water surface, bathymetry, coastline,
inland depth, forest/mountain landcover, and bilingual administrative labels.

Stage 1 supersedes the earlier certified map only through approved map and
cosmetic corrections. The certified building, foundation, and allocation
provenance remains retained. Stage 2, Stage 3, and Stage 4 demand artifacts
were hash-checked and were not regenerated. Stage 5 is closed as
`OPTION_D_EVIDENCE_INSUFFICIENT_OMIT_STAGE5`: seven tertiary/general-hospital
facilities were reviewed, but no auditable facility-specific volume and no
sufficient facility-level external-flow allocation evidence were available.
Its demand addition is zero by omission policy, not a claim that hospital
demand is zero.

The final PMTiles uses the approved renderer compatibility mapping for forest
source semantics (`forest`, `wood`, `scrub`) to `landuse.kind=park`, because
the current MapLoader renders landuse only for `kind == "park"`. This is not a
source semantic reclassification.
