"""Future Stage 2 entrypoint interface; no source parsing or routing occurs here."""
from __future__ import annotations
from pathlib import Path
from dataclasses import dataclass
import gzip
import hashlib
import json
import os
import shutil
import tempfile
from typing import Mapping
from .contracts import OSRMRuntimeConfig, Stage1OutputReference, Stage2Output, Stage2SourceType, preflight_required_receipts, validate_osrm_runtime, validate_profile_contract
from .handoffs import compose_stage2
from .sources import Stage2SourceRuntime, required_runtime_source_types
from .final_output import write_demand_data, validate_demand_data
from .manifest import load_stage2_manifest, write_stage2_manifest

@dataclass(frozen=True)
class Stage2FinalOutput:
    output_directory: Path; demand_data_path: Path; manifest_path: Path
    demand_data_sha256: str; manifest_sha256: str; composition: object


def run_stage2(*, profile: Mapping, stage1_output: Stage1OutputReference, source_root: Path, work_root: Path, output_root: Path, runtime_config: OSRMRuntimeConfig, source_runtime: Stage2SourceRuntime | None = None, b2_kwargs=None, routing_transport=None, routing_mode="LIVE_OSRM"):
    """Compose typed B2→B5 handoffs; final output remains P0-B6D/E."""
    result = validate_profile_contract(profile)
    if result["status"] != "PASS": raise ValueError("INVALID_STAGE2_PROFILE")
    if source_runtime is None and b2_kwargs is None: raise ValueError("MISSING_STAGE2_B2_RUNTIME_CONTEXT")
    if source_runtime is not None and b2_kwargs is not None: raise ValueError("EXACTLY_ONE_STAGE2_B2_INPUT_BOUNDARY_REQUIRED")
    if source_runtime is not None and source_runtime.data_root != source_root: raise ValueError("STAGE2_SOURCE_ROOT_CONTEXT_MISMATCH")
    missing = preflight_required_receipts(profile, runtime_receipts=source_runtime.receipts, source_types=required_runtime_source_types(source_runtime.receipts)) if source_runtime is not None else preflight_required_receipts(profile)
    if missing: raise ValueError(missing[0])
    validate_osrm_runtime(runtime_config)
    return compose_stage2(b2_runtime=source_runtime,b2_kwargs=b2_kwargs,profile=profile,stage1=stage1_output,config=runtime_config,checkpoint=work_root / "routing_checkpoint.json",transport=routing_transport,routing_mode=routing_mode)

def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()

def run_stage2_to_final(*, final_output_directory: Path, _failure_at: str | None = None, **kwargs) -> Stage2FinalOutput:
    """Compute/validate in same-filesystem staging, then coherently promote."""
    final = final_output_directory.resolve()
    parent = final.parent
    if final == parent or (final.exists() and not final.is_dir()):
        raise ValueError("UNSAFE_STAGE2_FINAL_DESTINATION")
    parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=".stage2-staging-", dir=parent))
    backup = parent / f".stage2-previous-{stage.name.rsplit('-', 1)[-1]}"
    try:
        if _failure_at == "computation": raise RuntimeError("INJECTED_STAGE2_COMPUTATION_FAILURE")
        composition = run_stage2(**kwargs)
        demand = stage / "demand_data.json.gz"; manifest = stage / "stage2_manifest.json"
        if _failure_at == "serializer": raise RuntimeError("INJECTED_STAGE2_SERIALIZER_FAILURE")
        demand_sha, payload = write_demand_data(composition.nodes, composition.routed, demand)
        # Re-read the staged gzip so publication validates the actual bytes, not
        # merely the serializer's in-memory payload.
        staged_payload = json.loads(gzip.decompress(demand.read_bytes()).decode("utf-8"))
        if _failure_at == "artifact_validation":
            staged_payload["points"] = []
        validate_demand_data(staged_payload, composition.nodes, composition.routed)
        if _failure_at == "manifest_writer": raise RuntimeError("INJECTED_STAGE2_MANIFEST_WRITER_FAILURE")
        output = write_stage2_manifest(source_runtime=kwargs["source_runtime"], stage1_output=kwargs["stage1_output"], profile=kwargs["profile"], runtime_config=kwargs["runtime_config"], composition=composition, demand_data_path=demand, output_path=manifest)
        if _failure_at == "manifest_validation": manifest.write_text('{"schema":"bad"}', encoding="utf-8")
        parsed = load_stage2_manifest(manifest)
        if _failure_at == "hash_mismatch": demand.write_bytes(demand.read_bytes() + b"x")
        artifact = parsed["artifact"]
        if artifact["sha256"] != _sha256(demand) or artifact["byte_size"] != demand.stat().st_size: raise ValueError("STAGE2_ARTIFACT_MANIFEST_MISMATCH")
        if _failure_at == "before_promote": raise RuntimeError("INJECTED_STAGE2_PRE_PROMOTION_FAILURE")
        if final.exists():
            os.replace(final, backup)
        try:
            os.replace(stage, final)
        except Exception:
            if backup.exists():
                os.replace(backup, final)
            raise
        if backup.exists(): shutil.rmtree(backup)
        return Stage2FinalOutput(final, final / demand.name, final / manifest.name, demand_sha, output.sha256, composition)
    except Exception:
        if stage.exists(): shutil.rmtree(stage)
        if backup.exists() and not final.exists():
            os.replace(backup, final)
        raise
