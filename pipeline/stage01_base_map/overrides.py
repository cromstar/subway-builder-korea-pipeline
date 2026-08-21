"""Creator-authored, deterministic Stage 1 override consumption."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path


def apply_feature_exclusions(features: list[dict], excluded_ids: set[str]) -> tuple[list[dict], dict]:
    """Return features minus selected stable IDs; never infer an exclusion."""
    seen = {str(item.get("properties", {}).get("stable_id")) for item in features}
    unknown = sorted(excluded_ids - seen)
    if unknown:
        raise ValueError("override references stable IDs absent from the input")
    kept = [item for item in features if str(item.get("properties", {}).get("stable_id")) not in excluded_ids]
    return kept, {"input_count": len(features), "excluded_count": len(excluded_ids), "output_count": len(kept)}


def load_creator_exclusion(path: Path) -> tuple[set[str], dict]:
    """Read a creator selection; never derive targets or use historical counts."""
    raw = path.read_bytes(); data = json.loads(raw)
    ids = data.get("stable_ids")
    if not isinstance(ids, list) or not ids:
        raise ValueError("USER_CREATOR_OVERRIDE_REQUIRED")
    normalized = [str(value) for value in ids]
    if len(set(normalized)) != len(normalized):
        raise ValueError("creator exclusion contains duplicate stable IDs")
    return set(normalized), {"reference": str(path), "sha256": hashlib.sha256(raw).hexdigest(), "record_count": len(normalized), "application_order": "stable_id_lexical"}
