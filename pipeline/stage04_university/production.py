"""Profile-driven additive Stage 4 university special demand production runner."""
from __future__ import annotations

import copy
from dataclasses import dataclass
from decimal import Decimal
import gzip
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
from urllib.request import urlopen

from pipeline.stage03_terminal.transport_hub import (
    DEFAULT_GROUP_MAX, HARD_GROUP_MAX, allocate_origins,
    largest_remainder, payload_sha256, resident_weights,
)


class Stage4Error(ValueError):
    pass


@dataclass(frozen=True)
class Campus:
    campus_id: str
    institution_name: str
    campus_name: str
    longitude: Decimal
    latitude: Decimal
    anchor_source: str
    enrollment: int
    source_file: str
    source_sha256: str
    source_period: str
    selected_metric: str
    leave_of_absence_excluded: bool
    human_policy: str | None

    @property
    def destination_id(self) -> str:
        # Subway Builder's established game-facing campus discriminator is the
        # UNI_ prefix.  It is consumed by the map generator and release
        # categorizer; no unrecognised metadata field is required.
        return f"UNI_{self.campus_id}"

    def exact_demand(self) -> Decimal:
        return Decimal(self.enrollment) * Decimal("0.80")


def load_stage4_config(path: Path) -> tuple[dict, tuple[Campus, ...]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("schema_version") != "stage04-university-profile/v1":
        raise Stage4Error("INVALID_STAGE4_PROFILE")
    if data.get("demand_unit") != "DAILY_ONE_WAY_STUDENT_COMMUTE_EQUIVALENTS":
        raise Stage4Error("INVALID_STAGE4_DEMAND_UNIT")
    campuses = []
    for row in data.get("campuses", []):
        required = ("campus_id", "institution_name", "campus_name", "longitude", "latitude", "anchor_source", "official_enrollment", "source_file", "source_sha256", "source_period", "selected_metric", "leave_of_absence_excluded")
        if any(key not in row for key in required) or not row["leave_of_absence_excluded"]:
            raise Stage4Error("INVALID_CAMPUS_RECEIPT")
        campuses.append(Campus(str(row["campus_id"]), str(row["institution_name"]), str(row["campus_name"]), Decimal(str(row["longitude"])), Decimal(str(row["latitude"])), str(row["anchor_source"]), int(row["official_enrollment"]), str(row["source_file"]), str(row["source_sha256"]), str(row["source_period"]), str(row["selected_metric"]), bool(row["leave_of_absence_excluded"]), row.get("human_policy")))
    expected_count = data.get("expected_campus_count")
    expected_enrollment = data.get("expected_enrollment_total")
    expected_demand = data.get("expected_stage4_flow")
    if not all(isinstance(value, int) and value >= 0 for value in (expected_count, expected_enrollment, expected_demand)):
        raise Stage4Error("MISSING_STAGE4_EXPECTED_TOTALS")
    if len(campuses) != expected_count or len({c.campus_id for c in campuses}) != len(campuses):
        raise Stage4Error("INVALID_APPROVED_CAMPUS_SET")
    if sum(c.enrollment for c in campuses) != expected_enrollment:
        raise Stage4Error("APPROVED_ENROLLMENT_TOTAL_MISMATCH")
    return data, tuple(sorted(campuses, key=lambda c: c.campus_id))


def verify_receipts(campuses: tuple[Campus, ...], source_root: Path) -> None:
    for campus in campuses:
        path = source_root / campus.source_file
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != campus.source_sha256:
            raise Stage4Error("UNIVERSITY_RECEIPT_VERIFICATION_FAILED")


def _route(endpoint: str, a_lon: float, a_lat: float, b_lon: float, b_lat: float) -> tuple[int, int]:
    url = f"{endpoint}/route/v1/driving/{a_lon},{a_lat};{b_lon},{b_lat}?overview=false&steps=false&alternatives=false"
    with urlopen(url, timeout=30) as response:
        data = json.loads(response.read().decode())
    if data.get("code") != "Ok" or not data.get("routes"):
        raise Stage4Error("STAGE4_ROUTE_FAILED")
    route = data["routes"][0]
    return int(round(route["distance"])), int(round(route["duration"]))


def _read_checkpoint(path: Path) -> dict:
    return {r["key"]: r for r in json.loads(path.read_text(encoding="utf-8"))} if path.exists() else {}


def _write_checkpoint(path: Path, values: dict) -> None:
    # A shared fixed ``.tmp`` name permits two independently resumed local
    # runs to remove each other's temporary file before ``os.replace``.  Keep
    # atomic replacement, but make the staging name unique per write.
    fd, temporary_name = tempfile.mkstemp(prefix=f".{path.stem}-", suffix=".tmp", dir=path.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump([values[k] for k in sorted(values)], handle, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def merge_university_layer(stage3: dict, campuses: dict[str, Campus], routed: list[dict], *, max_group_size: int = DEFAULT_GROUP_MAX) -> dict:
    if not 0 < max_group_size <= HARD_GROUP_MAX:
        raise Stage4Error("INVALID_GROUP_SIZE_LIMIT")
    payload = copy.deepcopy(stage3)
    points = {p["id"]: p for p in payload.get("points", [])}
    if len(points) != len(payload.get("points", [])) or not isinstance(payload.get("pops"), list):
        raise Stage4Error("INVALID_STAGE3_PAYLOAD")
    for campus in campuses.values():
        if campus.destination_id in points:
            raise Stage4Error("STAGE4_DESTINATION_COLLISION")
        payload["points"].append({"id": campus.destination_id, "location": [float(campus.longitude), float(campus.latitude)], "jobs": 0, "residents": 0, "popIds": []})
    points = {p["id"]: p for p in payload["points"]}
    incoming = {campus_id: 0 for campus_id in campuses}
    new_pops = []
    existing = {p["id"] for p in payload["pops"]}
    for index, row in enumerate(sorted(routed, key=lambda x: (x["campus_id"], x["origin_id"]))):
        campus = campuses[row["campus_id"]]
        if row["flow"] <= 0 or row["routing_status"] != "SUCCESS":
            raise Stage4Error("UNROUTED_STAGE4_FLOW")
        incoming[campus.campus_id] += row["flow"]
        left, shard = row["flow"], 0
        while left:
            size = min(left, max_group_size)
            pop_id = f"{campus.destination_id}__UORIGIN_{index:08d}__SHARD_{shard:04d}"
            if pop_id in existing:
                raise Stage4Error("STAGE4_POP_ID_COLLISION")
            pop = {"id": pop_id, "size": size, "residenceId": row["origin_id"], "jobId": campus.destination_id, "drivingDistance": row["drivingDistance"], "drivingSeconds": row["drivingSeconds"], "stage": "UNIVERSITY_SPECIAL_DEMAND", "campusId": campus.campus_id}
            new_pops.append(pop)
            points[row["origin_id"]].setdefault("popIds", []).append(pop_id)
            points[campus.destination_id]["popIds"].append(pop_id)
            existing.add(pop_id); left -= size; shard += 1
    for campus_id, value in incoming.items():
        points[campuses[campus_id].destination_id]["jobs"] = value
    payload["points"] = sorted(payload["points"], key=lambda p: p["id"])
    payload["pops"] = sorted(payload["pops"] + new_pops, key=lambda p: p["id"])
    validate_stage4_payload(payload, max_group_size=max_group_size)
    return payload


def validate_stage4_payload(payload: dict, *, max_group_size: int = DEFAULT_GROUP_MAX) -> None:
    points, pops = payload.get("points"), payload.get("pops")
    if not isinstance(points, list) or not isinstance(pops, list): raise Stage4Error("INVALID_DEMAND_SCHEMA")
    by_id = {p.get("id"): p for p in points}
    pop_ids = {p.get("id") for p in pops}
    if len(by_id) != len(points) or len(pop_ids) != len(pops): raise Stage4Error("DUPLICATE_IDS")
    incoming = {}
    for pop in pops:
        # Existing certified Stage 2/3 groups may use their own target size;
        # preserve them while enforcing the Stage 4 target and universal cap.
        limit = max_group_size if pop.get("stage") == "UNIVERSITY_SPECIAL_DEMAND" else HARD_GROUP_MAX
        if not isinstance(pop.get("size"), int) or not 0 < pop["size"] <= limit: raise Stage4Error("INVALID_POPULATION_GROUP")
        if pop.get("residenceId") not in by_id or pop.get("jobId") not in by_id: raise Stage4Error("DANGLING_POPULATION_GROUP")
        if pop["id"] not in by_id[pop["residenceId"]].get("popIds", []) or pop["id"] not in by_id[pop["jobId"]].get("popIds", []): raise Stage4Error("MISSING_ENDPOINT_POP_LINK")
        if pop.get("stage") == "UNIVERSITY_SPECIAL_DEMAND": incoming[pop["jobId"]] = incoming.get(pop["jobId"], 0) + pop["size"]
    if any(by_id[key].get("jobs") != flow for key, flow in incoming.items()): raise Stage4Error("UNIVERSITY_DESTINATION_JOBS_MISMATCH")
    for pop in pops:
        if pop.get("stage") == "UNIVERSITY_SPECIAL_DEMAND":
            if not str(pop.get("jobId", "")).startswith("UNI_") or not str(pop.get("id", "")).startswith("UNI_"):
                raise Stage4Error("UNIVERSITY_DISPLAY_CONTRACT_MISMATCH")


def repair_university_display_contract(payload: dict) -> dict:
    """Apply the established UNI_ display identity without changing any O/D data.

    This is deliberately driven solely by the Stage 4 marker/campusId stored in
    the payload, so it can repair any city candidate without a city branch or a
    route recomputation.
    """
    repaired = copy.deepcopy(payload)
    points = {p["id"]: p for p in repaired.get("points", [])}
    pops = repaired.get("pops", [])
    stage4 = [p for p in pops if p.get("stage") == "UNIVERSITY_SPECIAL_DEMAND"]
    if not stage4 or any(not p.get("campusId") for p in stage4):
        raise Stage4Error("MISSING_STAGE4_DISPLAY_RECEIPT")
    destination_map = {}
    for pop in stage4:
        old, new = pop["jobId"], f"UNI_{pop['campusId']}"
        if old in destination_map and destination_map[old] != new: raise Stage4Error("AMBIGUOUS_STAGE4_DESTINATION")
        destination_map[old] = new
    if any(old not in points for old in destination_map) or len(set(destination_map.values())) != len(destination_map):
        raise Stage4Error("INVALID_STAGE4_DESTINATION_REPAIR")
    for old, new in destination_map.items(): points[old]["id"] = new
    pop_id_map = {}
    for index, pop in enumerate(sorted(stage4, key=lambda p: (str(p["campusId"]), str(p["residenceId"]), str(p["id"])))):
        old_id = pop["id"]; pop["jobId"] = destination_map[pop["jobId"]]
        new_id = f"{pop['jobId']}__UORIGIN_{index:08d}"
        if new_id in pop_id_map.values(): raise Stage4Error("STAGE4_DISPLAY_POP_COLLISION")
        pop["id"] = new_id; pop_id_map[old_id] = new_id
    for point in repaired["points"]:
        point["popIds"] = sorted(pop_id_map.get(pop_id, pop_id) for pop_id in point.get("popIds", []))
    repaired["points"] = sorted(repaired["points"], key=lambda p: p["id"])
    repaired["pops"] = sorted(repaired["pops"], key=lambda p: p["id"])
    validate_stage4_payload(repaired)
    return repaired


def run_stage4(*, profile_path: Path, source_root: Path, stage3_package: Path, output_directory: Path, endpoint: str, checkpoint: Path) -> dict:
    profile, campus_rows = load_stage4_config(profile_path); verify_receipts(campus_rows, source_root)
    source_demand = stage3_package / "data" / "demand_data.json.gz"
    stage3 = json.loads(gzip.decompress(source_demand.read_bytes()).decode())
    capacities = largest_remainder({c.campus_id: c.exact_demand() for c in campus_rows})
    if sum(capacities.values()) != profile["expected_stage4_flow"]: raise Stage4Error("STAGE4_CAPACITY_TOTAL_MISMATCH")
    allocations = allocate_origins(capacities, resident_weights(stage3)); records = [{"campus_id": c, "origin_id": o, "flow": n} for c, origins in allocations.items() for o, n in origins.items()]
    points = {p["id"]: p for p in stage3["points"]}; campuses = {c.campus_id: c for c in campus_rows}; done = _read_checkpoint(checkpoint); routed=[]
    for index, record in enumerate(records, 1):
        key = f"{record['campus_id']}|{record['origin_id']}"; saved = done.get(key)
        if saved is None:
            origin, campus = points[record["origin_id"]], campuses[record["campus_id"]]
            distance, seconds = _route(endpoint, *origin["location"], float(campus.longitude), float(campus.latitude))
            saved = {"key": key, "drivingDistance": distance, "drivingSeconds": seconds}; done[key]=saved
            if index % 100 == 0: _write_checkpoint(checkpoint, done)
        routed.append({**record, **saved, "routing_status": "SUCCESS"})
    _write_checkpoint(checkpoint, done)
    final = merge_university_layer(stage3, campuses, routed)
    stage2_flow = sum(p["size"] for p in stage3["pops"] if p.get("stage") not in {"TRANSPORT_HUB_SPECIAL_DEMAND", "UNIVERSITY_SPECIAL_DEMAND"})
    stage3_flow = sum(p["size"] for p in stage3["pops"] if p.get("stage") == "TRANSPORT_HUB_SPECIAL_DEMAND")
    stage4_flow = sum(p["size"] for p in final["pops"] if p.get("stage") == "UNIVERSITY_SPECIAL_DEMAND")
    final_flow = sum(p["size"] for p in final["pops"])
    if stage4_flow != profile["expected_stage4_flow"] or final_flow != stage2_flow + stage3_flow + stage4_flow:
        raise Stage4Error("ADDITIVE_CONSERVATION_FAILURE")
    parent=output_directory.parent; parent.mkdir(parents=True, exist_ok=True); staging=Path(tempfile.mkdtemp(prefix=".stage4-staging-",dir=parent))
    try:
        shutil.copytree(stage3_package, staging, dirs_exist_ok=True)
        raw=json.dumps(final,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode(); demand=staging/"data"/"demand_data.json.gz"; demand.write_bytes(gzip.compress(raw,mtime=0))
        manifest={"schema_version":"stage04-university-manifest/v1","profile_sha256":hashlib.sha256(profile_path.read_bytes()).hexdigest(),"stage3_demand_sha256":hashlib.sha256(source_demand.read_bytes()).hexdigest(),"capacities":capacities,"route_count":len(routed),"stage2_flow":stage2_flow,"stage3_flow":stage3_flow,"stage4_flow":stage4_flow,"final_flow":final_flow,"payload_sha256":payload_sha256(final)}
        (staging/"stage4_manifest.json").write_text(json.dumps(manifest,ensure_ascii=False,sort_keys=True,indent=2)+"\n",encoding="utf-8")
        if output_directory.exists(): raise Stage4Error("STAGE4_OUTPUT_ALREADY_EXISTS")
        os.replace(staging,output_directory)
    except Exception:
        shutil.rmtree(staging,ignore_errors=True); raise
    return {"manifest":manifest,"routed":routed,"allocations":allocations,"campuses":campus_rows,"output_directory":str(output_directory)}
