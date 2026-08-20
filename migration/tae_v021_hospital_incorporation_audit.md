# TAE-v0.2.1 Stage 5 hospital incorporation audit

## Result

**CONFIRMED_INCLUDED — STRONG.** The `TAE-0.1.8-hospital-additive` candidate's seven destination points and 149 append-only hospital pops are preserved exactly in `TAE-v0.2.1.zip`.

- Canonical: `${SUBWAY_BUILDER_DATA}/canonical/TAE/0.2.1/TAE-v0.2.1.zip`
- Canonical ZIP SHA-256: `d8efa387a7e0a361aa1e174cc1b4de9f39f0924cbf3099a3e780fa1e5fd22c34`
- Candidate demand SHA-256: `d5a5ea3ef1292b69daadd2c20f81e1d0ccf8c7979d7e71fd389ddc5e0e86dda2`

## Provenance

Official/city emergency inventory → scenario and origin-allocation audits → `_build_and_route_hospital_od.py` → OSRM validation → `TAE-0.1.8-hospital-additive` assembly/validation.

The candidate report records 7 new points, 149 pops, 3,353 flow and 134 selected existing resident origins. OSRM validation reports 149 successful routes, zero failures and PASS. Its seven facilities are Gyeongbuk University Hospital, Chilgok Gyeongbuk University Hospital, Keimyung University Dongsan Hospital, Yeungnam University Hospital, Daegu Catholic University Hospital, Daegu Fatima Hospital and Daegu Medical Center.

## Semantic comparison

| Item | Candidate increment | TAE-v0.2.1 | Result |
| --- | ---: | ---: | --- |
| Destination IDs | 7 | 7 | exact set |
| Destination coordinates | 7 | 7 | exact set |
| Pop IDs | 149 | 149 | exact set |
| Complete pop records | 149 | 149 | exact |
| Additive flow on same pop IDs | 3,353 | 3,353 | exact |

Canonical contains 40,855 pops overall; later content adds records without altering the hospital increment.

## Policy limits

TAE's audit describes patient/guardian proxy demand only, staff/medical tourism/ambulance/interhospital transfer as zero, existing resident origins, and OSRM routing. Its BASE internal factor is 0.82, but it is documented as a conservative planning assumption, not a derived metric. It uses component-specific transit shares (for example 0.35 outpatient and 0.25 admission/discharge in BASE), so a universal fixed 0.45 conversion is **not** evidenced and is contradicted by the calculation basis.

No canonical ZIP, workspace artifact, or source file was modified.
