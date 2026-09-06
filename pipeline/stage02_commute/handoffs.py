"""Thin P0-B6C callable boundaries around the completed Stage 2 cores."""
from __future__ import annotations
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
from typing import Mapping
from .sources import Stage2NormalizedSources, Stage2SourceRuntime, build_normalized_sources, build_normalized_sources_from_runtime
from .balancing import Stage2BalancedZoneDemand, balance_zone_demand
from .nodes import Stage2DemandNodes, build_demand_nodes
from .routing import Stage2RoutedNodeOD, decompose_node_od, route_node_od
from .contracts import Stage1OutputReference
from .b3_handoff import write_b3_integer_od_handoff

def _sig(value): return sha256(json.dumps(value,default=str,sort_keys=True,separators=(',',':')).encode()).hexdigest()
def _routed_sig(value):
    """Signature for routed semantics, excluding run-local checkpoint location."""
    return _sig({
        "node_od_records": value.node_od_records,
        "routing_results": value.routing_results,
        "node_set_signature": value.node_set_signature,
        "od_signature": value.od_signature,
        "routing_config_signature": value.routing_config_signature,
        "routing_metrics": value.routing_metrics,
        "provenance": value.provenance,
    })
@dataclass(frozen=True)
class Stage2Composition:
    normalized: Stage2NormalizedSources; balanced: Stage2BalancedZoneDemand; nodes: Stage2DemandNodes; routed: Stage2RoutedNodeOD
    normalized_sources_signature:str; balanced_zone_signature:str; node_signature:str; routed_od_signature:str
    source_provenance:Mapping[str,object]; stage1_provenance:Mapping[str,object]; routing_mode:str
    b3_integer_od_handoff: object | None = None

def run_b2(*, runtime: Stage2SourceRuntime | None = None, **kwargs)->Stage2NormalizedSources:
    """Expose production raw B2 separately from its post-reconciliation core."""
    if runtime is not None:
        if kwargs: raise ValueError("MIXED_STAGE2_B2_RUNTIME_AND_CONSTRUCTOR_INPUTS")
        return build_normalized_sources_from_runtime(runtime)
    return build_normalized_sources(**kwargs)
def run_b3(normalized:Stage2NormalizedSources,profile:Mapping)->Stage2BalancedZoneDemand: return balance_zone_demand(normalized,profile)
def run_b4(balanced:Stage2BalancedZoneDemand,stage1:Stage1OutputReference,profile:Mapping)->Stage2DemandNodes: return build_demand_nodes(balanced,stage1,profile)
def run_b5(nodes:Stage2DemandNodes,balanced:Stage2BalancedZoneDemand,config,checkpoint:Path,transport=None)->Stage2RoutedNodeOD:
    return route_node_od(decompose_node_od(nodes,balanced.integer_od),nodes.nodes,config,checkpoint,transport)
def compose_stage2(*,profile,stage1,config,checkpoint,transport=None,routing_mode="LIVE_OSRM",b2_runtime=None,b2_kwargs=None):
    if (b2_runtime is None) == (b2_kwargs is None): raise ValueError("EXACTLY_ONE_STAGE2_B2_INPUT_BOUNDARY_REQUIRED")
    normalized=run_b2(runtime=b2_runtime) if b2_runtime is not None else run_b2(**b2_kwargs)
    balanced=run_b3(normalized,profile)
    # A completed B3 is independently resumable: later B5 work must never
    # need to recreate B2/B3 merely to regain the exact integer zone matrix.
    b3_handoff=write_b3_integer_od_handoff(balanced, checkpoint.parent / "b3_integer_od.json")
    nodes=run_b4(balanced,stage1,profile); routed=run_b5(nodes,balanced,config,checkpoint,transport)
    return Stage2Composition(normalized,balanced,nodes,routed,_sig(normalized),_sig(balanced),_sig(nodes),_routed_sig(routed),normalized.source_provenance,{"manifest":str(stage1.manifest_path),"building":str(stage1.building_path)},routing_mode,b3_handoff)
