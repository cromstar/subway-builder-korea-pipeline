# Stage 5 hospital policy audit

## SEL

| Policy | Finding | Evidence |
| --- | --- | --- |
| Large-hospital selection | CONFIRMED | 44 `AUTO_CANDIDATE`/`VOLUME_CANDIDATE`; 26 deferred |
| Higher-level automatic criterion | PARTIAL | v2 inventory contains `AUTO_CANDIDATE` rules; final lock retains classifications, but does not independently prove every higher-level category's inclusion |
| Patient-only additive | CONFIRMED | policy lock excluded-movement list and increment audit |
| Staff additive = 0 | CONFIRMED | policy lock and semantic increment audit |
| Medical tourism additive = 0 | CONFIRMED | policy lock and semantic increment audit |
| Existing SGIS/job demand preserved | CONFIRMED | build report: resident/job/commuting PASS unchanged |
| Existing nodes as origins | CONFIRMED | policy lock: existing resident demand points only |
| OSRM routing | CONFIRMED | 1,963/1,963 PASS |
| 0.45 conversion | CONFIRMED | final policy lock `transit_conversion_rate: 0.45` |
| Origin share derived | NOT_FOUND | final artifact fixes 0.82 internal / 0.18 external; no source-derived calculation evidence retained |

SEL's realized calculation is `131543.581689498 × 0.82 × 0.45`, largest-remainder integerized to **48,540**. The 18% external figure is a policy coefficient in the final lock, not a demonstrated data-derived result.

## TAE

| Policy | Finding | Evidence |
| --- | --- | --- |
| Selected hospital scope | CONFIRMED | seven base hospitals; inventory has separate INCLUDE/HOLD/EXCLUDE states |
| Patient/guardian-only additive | CONFIRMED | scenario and candidate reports |
| Staff / medical tourism = 0 | CONFIRMED | calculation basis and candidate report |
| Existing nodes as origins | CONFIRMED | 134 existing resident origins; append-only validation |
| OSRM routing | CONFIRMED | 149/149 PASS |
| 0.45 universal conversion | CONTRADICTED | BASE uses component-specific 0.35/0.25 shares, not one 0.45 rate |
| Origin share derived | NOT_FOUND | BASE 0.82 is a conservative planning factor, explicitly not evidenced as derived |

## Common-port recommendation

Port the append-only behavior: deterministic inventory selection, destination identity assignment, allocation from existing resident points, integerized patient/guardian flow, OSRM enrichment, and semantic preservation checks. Parameterize city-specific selection, activity coefficients, internal-share methodology and conversion coefficients; do not hard-code SEL's 0.45 or 0.82 as a common rule.
