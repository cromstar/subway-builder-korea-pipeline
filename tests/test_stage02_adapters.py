import unittest

from pipeline.stage02_commute.adapters import (assemble_commute_payload, assign_zones, canonicalize_source_rows, expand_data_template, frozen_mapping_json, node_weights, validate_commute_payload)
from pipeline.stage02_commute.core import disaggregate_pair, integerize_supported, ipf_balance
from pipeline.stage02_commute.orchestrate import STAGE2_SEQUENCE, prepare_pre_od


class Stage02AdapterIntegrationTests(unittest.TestCase):
    def test_portable_source_root_fails_clearly_when_missing(self):
        with self.assertRaises(FileNotFoundError): expand_data_template("${SUBWAY_BUILDER_DATA}/approved/source.json", {})

    def test_source_to_commute_only_payload(self):
        rows = [{"zone":"a","resident":2,"job":2,"grid":"g1"},{"zone":"b","resident":2,"job":2,"grid":"g2"}]
        buildings = [
            {"stable_id":"a1","longitude":127.0,"latitude":37.0,"zone_id":"a","grid_id":"g1","resident_weight":1,"job_weight":1},
            {"stable_id":"b1","longitude":127.1,"latitude":37.1,"zone_id":"b","grid_id":"g2","resident_weight":1,"job_weight":1},
        ]
        prepared = prepare_pre_od(rows, {"zone_id":"zone","resident":"resident","job":"job","location_id":"grid"}, {"dataset_id":"fixture","version":"v1"}, buildings, 2)
        self.assertEqual(prepared["marginals"]["residents"], {"A":2,"B":2})
        self.assertEqual(sum(node["residents"] for node in prepared["nodes"]), 4)
        mapped = assign_zones(prepared["nodes"], {node["id"]:[node["zone"]] for node in prepared["nodes"]})
        self.assertEqual(frozen_mapping_json(mapped), frozen_mapping_json(list(reversed(mapped))))
        seed = {("A","A"):1,("A","B"):1,("B","A"):1,("B","B"):1}
        balanced = ipf_balance(seed, prepared["marginals"]["residents"], prepared["marginals"]["jobs"])
        integerized = integerize_supported(balanced, prepared["marginals"]["residents"], prepared["marginals"]["jobs"])
        node_by_zone = {"A": [node for node in mapped if node["zone"] == "A"], "B": [node for node in mapped if node["zone"] == "B"]}
        routed = []
        for (origin, destination), size in sorted(integerized.items()):
            pairs = disaggregate_pair(size, node_weights(node_by_zone[origin], origin, "origin"), node_weights(node_by_zone[destination], destination, "destination"))
            routed.extend({"origin_id":o,"destination_id":d,"size":n,"drivingDistance":100.0,"drivingSeconds":20.0} for (o,d),n in pairs.items())
        payload = assemble_commute_payload(mapped, routed)
        self.assertEqual(sum(row["size"] for row in payload["populations"]), 4)
        self.assertEqual(validate_commute_payload(payload), [])

    def test_source_schema_and_zone_tie_validation(self):
        records = canonicalize_source_rows([{"z":" a ","r":1,"j":1}], {"zone_id":"z","resident":"r","job":"j"}, {"dataset_id":"fixture","version":"v1"})
        self.assertEqual(records[0]["zone_id"], "A")
        assigned = assign_zones([{"id":"n"}], {"n":["b","a"]})
        self.assertEqual((assigned[0]["zone"], assigned[0]["boundary_tie_count"]), ("A",2))
        with self.assertRaises(ValueError): canonicalize_source_rows([{"z":"a","r":1,"j":1}], {"zone_id":"z","resident":"r","job":"j"}, {"dataset_id":"fixture"})

    def test_sequence_is_complete(self):
        self.assertEqual(STAGE2_SEQUENCE[-2:], ("base_demand_assembly", "validation"))
        self.assertEqual(len(STAGE2_SEQUENCE), 12)
