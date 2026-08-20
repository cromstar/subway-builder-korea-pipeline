# SEL-v0.5.8 Stage 5 hospital incorporation audit

## Result

**CONFIRMED_INCLUDED — STRONG.** The hospital increment finalized as `SEL-v0.5.5-rc1-hospital-demand` is preserved in `SEL-v0.5.8.zip` at record identity level.

- Canonical: `${SUBWAY_BUILDER_DATA}/canonical/SEL/0.5.8/SEL-v0.5.8.zip`
- Canonical ZIP SHA-256: `98962ee43bdb7e073132d948a1314d1c4775bb7b53d3d338b8423ae692cdc33e`
- Final candidate demand SHA-256: `5fd310b45fc814bf583845394d98472234998fc585966653de9d7c9c5cdb586b`
- Baseline demand SHA-256: `6276802715389d8b06f21e647ee3366276b8dcff8c7dfbb42e72bb76c5421dba`

## Provenance

HIRA/public inventory → `build_large_hospital_inventory_v2.py` → `prepare_hospital_demand_build.py` → `run_hospital_osrm.py` → `finalize_hospital_demand_build.py` → `verify_and_report_hospital_build.py` / final and post-smoke manifests.

The final manifest records 44 new destination points, 1,963 new pops/routes and 48,540 flow; `hospital_osrm_run_manifest.json` records 1,963 successful OSRM results and PASS. The semantic increment audit confirms increment removal restores the university baseline.

## Semantic comparison

Deterministic sorted signatures were built from the candidate-minus-baseline increment and looked up in canonical demand, ignoring gzip metadata and JSON order.

| Item | Legacy increment | SEL-v0.5.8 | Result |
| --- | ---: | ---: | --- |
| Destination IDs | 44 | 44 | exact set |
| Destination coordinates | 44 | 44 | exact set |
| Pop IDs | 1,963 | 1,963 | exact set |
| Complete pop records (`id, jobId, residenceId, size, drivingDistance, drivingSeconds`) | 1,963 | 1,963 | exact |
| Additive flow on same pop IDs | 48,540 | 48,540 | exact |

Canonical has 147,975 pops overall, so subsequent additions occurred, but none changed these Stage 5 records.

## Method and policy facts

The policy lock fixes `BASE_BBOX_INTERNAL`, 44 included classifications, 0.82 internal attribution, 0.18 external subtraction, and 0.45 conversion. It excludes staff, medical tourism, ambulance and interhospital transfer. Existing resident points only are origins; the report confirms existing resident/job/commuting records, airport and university components PASS unchanged.

## Gaps

The preserved evidence proves the final values, but does **not** prove that 0.18 was calculated from a raw patient-origin dataset: the final policy lock contains it as a fixed coefficient. No `.env` or credential file was read.

No canonical ZIP, workspace artifact, or source file was modified.
