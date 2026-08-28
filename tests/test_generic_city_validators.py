import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from pipeline.stage00_config import validate as stage00
from pipeline.stage01_base_map import validate as stage01
from pipeline.stage02_commute import validate as stage02

ROOT = Path(__file__).parents[1]


class GenericCityValidatorCliTests(unittest.TestCase):
    def test_stage00_cli_accepts_schema_valid_mpk_and_rejects_missing_city(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary); city_dir = root / "cities" / "MPK"; ref = root / "reference" / "MPK"; city_dir.mkdir(parents=True); ref.mkdir(parents=True)
            city = json.loads((ROOT / "cities/SEL/city.json").read_text()); city["identity"].update({"code":"MPK", "name":"Mokpo", "canonical_version":"0.0.0"}); city["sources"]["canonical_package_template"] = "${SUBWAY_BUILDER_DATA}/canonical/MPK/0.0.0/MPK-v0.0.0.zip"
            sources = json.loads((ROOT / "cities/SEL/sources.json").read_text()); sources["city_code"] = "MPK"
            manifest = json.loads((ROOT / "reference/SEL/final_manifest.json").read_text()); manifest.update({"city":"MPK", "canonical_version":"0.0.0", "canonical_zip":city["sources"]["canonical_package_template"]})
            for path, value in ((city_dir / "city.json", city), (city_dir / "sources.json", sources), (ref / "final_manifest.json", manifest)): path.write_text(json.dumps(value))
            self.assertEqual(stage00.main(["--city", "MPK", "--repo-root", str(root)]), 0)
            self.assertEqual(stage00.main(["--city", "MISSING", "--repo-root", str(root)]), 1)

    def test_stage01_and_stage02_clis_accept_mpk_by_config_not_allowlist(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary); city_dir = root / "cities" / "MPK"; city_dir.mkdir(parents=True)
            map_config = json.loads((ROOT / "cities/SEL/map.json").read_text()); map_config["city_code"] = "MPK"; (city_dir / "map.json").write_text(json.dumps(map_config))
            commute = json.loads((ROOT / "cities/SEL/commute.json").read_text()); commute["city_code"] = "MPK"; (city_dir / "commute.json").write_text(json.dumps(commute))
            metadata = {"vector_layers": [{"id": name, "fields": {"name": "String"}} for name in map_config["layers"]["required"] + map_config["layers"]["required_labels"]], "tilestats": {"layers": [{"layer": name, "count": 1} for name in map_config["layers"]["required"] + map_config["layers"]["required_labels"]]}, "maxzoom": 15}
            next(item for item in metadata["vector_layers"] if item["id"] == "landuse")["fields"]["kind"] = "String"
            with patch("pipeline.stage01_base_map.validate.read_metadata", return_value=metadata):
                self.assertEqual(stage01.main(["--city", "MPK", "--pmtiles", str(root / "x.pmtiles"), "--repo-root", str(root)]), 0)
            self.assertEqual(stage02.main(["--city", "MPK", "--repo-root", str(root)]), 0)
            commute["nodes"]["base_point_budget"] = 0; (city_dir / "commute.json").write_text(json.dumps(commute))
            self.assertEqual(stage02.main(["--city", "MPK", "--repo-root", str(root)]), 1)
            self.assertEqual(stage01.main(["--city", "MISSING", "--pmtiles", str(root / "x.pmtiles"), "--repo-root", str(root)]), 1)
            self.assertEqual(stage02.main(["--city", "MISSING", "--repo-root", str(root)]), 1)
