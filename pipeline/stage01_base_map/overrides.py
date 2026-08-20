"""Reusable, data-driven feature exclusion primitive for Stage 1 inputs."""
from __future__ import annotations


def apply_feature_exclusions(features: list[dict], excluded_ids: set[str]) -> tuple[list[dict], dict]:
    """Return features minus selected stable IDs; never infer an exclusion."""
    seen = {str(item.get("properties", {}).get("stable_id")) for item in features}
    unknown = sorted(excluded_ids - seen)
    if unknown:
        raise ValueError("override references stable IDs absent from the input")
    kept = [item for item in features if str(item.get("properties", {}).get("stable_id")) not in excluded_ids]
    return kept, {"input_count": len(features), "excluded_count": len(excluded_ids), "output_count": len(kept)}
