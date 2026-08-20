import json, unittest
from pathlib import Path
from pipeline.stage01_base_map.overrides import apply_feature_exclusions
from pipeline.stage01_base_map.validate import validate_map_config, validate_pmtiles_metadata
ROOT=Path(__file__).parents[1]
def config(city): return json.loads((ROOT/'cities'/city/'map.json').read_text())
def metadata(): return {"maxzoom":"15","vector_layers":[{"id":x,"fields":{"name":"String","kind":"String","height":"Number"}} for x in ["buildings","water","landuse","city_labels","suburb_labels","neighborhood_labels"]],"tilestats":{"layers":[{"layer":x,"count":1} for x in ["buildings","water","landuse","city_labels","suburb_labels","neighborhood_labels"]]}}
class Stage1Tests(unittest.TestCase):
 def test_configs_pass(self): self.assertEqual(validate_map_config(config('SEL'))['status'],'PASS'); self.assertEqual(validate_map_config(config('TAE'))['status'],'PASS')
 def test_metadata_passes(self): self.assertEqual(validate_pmtiles_metadata(config('SEL'),metadata())['status'],'PASS')
 def test_missing_label_fails(self):
  data=metadata(); data['vector_layers']=[x for x in data['vector_layers'] if x['id']!='city_labels']; self.assertEqual(validate_pmtiles_metadata(config('SEL'),data)['status'],'FAIL')
 def test_absolute_path_fails(self):
  data=config('SEL'); data['overrides']['surface_station_exclusion']='/home/example/x'; self.assertEqual(validate_map_config(data)['status'],'FAIL')
 def test_exclusion_is_data_driven(self):
  kept,audit=apply_feature_exclusions([{'properties':{'stable_id':'a'}},{'properties':{'stable_id':'b'}}],{'a'}); self.assertEqual((len(kept),audit['excluded_count']),(1,1))
 def test_unknown_exclusion_fails(self):
  with self.assertRaises(ValueError): apply_feature_exclusions([{'properties':{'stable_id':'a'}}],{'x'})
