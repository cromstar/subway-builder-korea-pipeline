"""Validation boundary for approved, external enrollment receipts."""
from __future__ import annotations

def validate_enrollment_record(record:dict)->None:
    required=("campus_id","source_id","enrollment_period","value","unit","verification_status","source_class")
    if any(key not in record for key in required): raise ValueError("incomplete enrollment receipt")
    if not all(isinstance(record[key],str) and record[key] for key in ("campus_id","source_id","enrollment_period","unit","verification_status","source_class")): raise ValueError("invalid enrollment provenance")
    if not isinstance(record["value"],int) or record["value"]<0: raise ValueError("enrollment value must be non-negative integer")
