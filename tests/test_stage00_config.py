import copy
import json
from pathlib import Path
import unittest

from pipeline.stage00_config.validate import validate_city, validate_city_config

ROOT = Path(__file__).parents[1]


def _city(city: str) -> dict:
    return json.loads((ROOT / "cities" / city / "city.json").read_text(encoding="utf-8"))


def _sources(city: str) -> dict:
    return json.loads((ROOT / "cities" / city / "sources.json").read_text(encoding="utf-8"))


def _manifest(city: str) -> dict:
    return json.loads((ROOT / "reference" / city / "final_manifest.json").read_text(encoding="utf-8"))


class Stage00ConfigTests(unittest.TestCase):
    def test_valid_sel_config_passes(self):
        self.assertEqual(validate_city(ROOT, "SEL")["status"], "PASS")

    def test_valid_tae_config_passes(self):
        self.assertEqual(validate_city(ROOT, "TAE")["status"], "PASS")

    def test_malformed_bbox_fails(self):
        data = _city("SEL")
        data["spatial"]["bbox"] = [127, 37, 126, 38]
        self.assertEqual(validate_city_config(data, _sources("SEL"), _manifest("SEL"))["status"], "FAIL")

    def test_missing_required_field_fails(self):
        data = _city("SEL")
        del data["identity"]["name"]
        self.assertEqual(validate_city_config(data, _sources("SEL"), _manifest("SEL"))["status"], "FAIL")

    def test_invalid_population_and_group_max_fail(self):
        data = _city("TAE")
        data["demand"]["population_target"] = 0
        data["demand"]["population_group_max_observed_final"] = 0
        self.assertEqual(validate_city_config(data, _sources("TAE"), _manifest("TAE"))["status"], "FAIL")

    def test_machine_local_absolute_path_fails(self):
        data = _city("SEL")
        data["sources"]["canonical_package_template"] = "/home/example/SEL.zip"
        self.assertEqual(validate_city_config(data, _sources("SEL"), _manifest("SEL"))["status"], "FAIL")

    def test_secret_like_field_fails(self):
        data = _city("SEL")
        data["api_key"] = "not-a-secret-value"
        result = validate_city_config(data, _sources("SEL"), _manifest("SEL"))
        self.assertEqual(result["status"], "FAIL")
        self.assertTrue(any(error["field"] == "api_key" for error in result["errors"]))

    def test_unsupported_field_fails(self):
        data = copy.deepcopy(_city("TAE"))
        data["map"]["maxzoom"] = 14
        self.assertEqual(validate_city_config(data, _sources("TAE"), _manifest("TAE"))["status"], "FAIL")
