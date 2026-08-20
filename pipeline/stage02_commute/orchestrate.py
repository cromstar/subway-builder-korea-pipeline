"""Thin Stage 2 sequence contract; external data is supplied by adapters."""
from __future__ import annotations
from .adapters import allocate_buildings, canonicalize_buildings, canonicalize_source_rows, marginals_from_records, nodes_from_allocated_buildings

STAGE2_SEQUENCE = ("source_adapters", "marginals", "building_allocation", "node_generation", "zone_mapping", "od_preparation", "ipf_ras", "integerization", "node_disaggregation", "routing_interface", "base_demand_assembly", "validation")

def prepare_pre_od(source_rows, source_fields, provenance, building_rows, point_budget):
    """Execute only 2A–2C with caller-supplied data; later stages remain explicit."""
    records = canonicalize_source_rows(source_rows, source_fields, provenance)
    residents, jobs = marginals_from_records(records)
    allocated = allocate_buildings(canonicalize_buildings(building_rows), residents, jobs)
    return {"marginals": {"residents": residents, "jobs": jobs}, "allocated_buildings": allocated, "nodes": nodes_from_allocated_buildings(allocated, point_budget)}
