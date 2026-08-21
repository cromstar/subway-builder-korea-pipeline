import json, unittest
from pathlib import Path
from pipeline.stage01_base_map.overrides import apply_feature_exclusions
from pipeline.stage01_base_map.strategies import BuildingStrategy, parse_building_strategy
from pipeline.stage01_base_map.validate import validate_map_config, validate_pmtiles_metadata
ROOT=Path(__file__).parents[1]
def config(city): return json.loads((ROOT/'cities'/city/'map.json').read_text())
def metadata(): return {"maxzoom":"15","vector_layers":[{"id":x,"fields":{"name":"String","kind":"String","height":"Number"}} for x in ["buildings","water","landuse","city_labels","suburb_labels","neighborhood_labels"]],"tilestats":{"layers":[{"layer":x,"count":1} for x in ["buildings","water","landuse","city_labels","suburb_labels","neighborhood_labels"]]}}
class Stage1Tests(unittest.TestCase):
 def test_configs_pass(self): self.assertEqual(validate_map_config(config('SEL'))['status'],'PASS'); self.assertEqual(validate_map_config(config('TAE'))['status'],'PASS')
 def test_explicit_strategies_pass(self):
  self.assertEqual(config('SEL')['production_build']['building_strategy'],BuildingStrategy.OSM_PRIMARY.value)
  self.assertEqual(config('TAE')['production_build']['building_strategy'],BuildingStrategy.PUBLIC_PRIMARY_OSM_SUPPLEMENT.value)
  self.assertEqual(parse_building_strategy('OSM_PRIMARY'),BuildingStrategy.OSM_PRIMARY)
 def test_template_is_non_executable(self):
  result=validate_map_config(config('TEMPLATE')); self.assertEqual((result['status'],result['executable']),('TEMPLATE',False))
 def test_unknown_or_missing_strategy_fails(self):
  data=config('SEL'); data['production_build']['building_strategy']='UNKNOWN'; self.assertEqual(validate_map_config(data)['status'],'FAIL')
  data=config('SEL'); data['production_build']['building_strategy']=None; self.assertEqual(validate_map_config(data)['status'],'FAIL')
 def test_source_contract_by_strategy(self):
  data=config('SEL'); del data['production_build']['building_sources']['osm']; self.assertEqual(validate_map_config(data)['status'],'FAIL')
  data=config('SEL'); self.assertEqual(validate_map_config(data)['status'],'PASS')
  data=config('TAE'); del data['production_build']['building_sources']['public_buildings']; self.assertEqual(validate_map_config(data)['status'],'FAIL')
  data=config('TAE'); del data['production_build']['building_sources']['osm']; self.assertEqual(validate_map_config(data)['status'],'FAIL')
 def test_portable_source_and_manual_override_contracts(self):
  data=config('SEL'); data['production_build']['building_sources']['osm']['path_template']='${SUBWAY_BUILDER_DATA}/osm/sel.osm.pbf'; self.assertEqual(validate_map_config(data)['status'],'PASS')
  data=config('SEL'); data['production_build']['building_sources']['osm']['path_template']='/home/example/sel.pbf'; self.assertEqual(validate_map_config(data)['status'],'FAIL')
  data=config('TAE'); data['production_build']['manual_overrides']['surface_station_buildings']['reference']='bad.json'; self.assertEqual(validate_map_config(data)['status'],'FAIL')
 def test_metadata_passes(self): self.assertEqual(validate_pmtiles_metadata(config('SEL'),metadata())['status'],'PASS')
 def test_missing_label_fails(self):
  data=metadata(); data['vector_layers']=[x for x in data['vector_layers'] if x['id']!='city_labels']; self.assertEqual(validate_pmtiles_metadata(config('SEL'),data)['status'],'FAIL')
 def test_absolute_path_fails(self):
  data=config('SEL'); data['overrides']['surface_station_exclusion']='/home/example/x'; self.assertEqual(validate_map_config(data)['status'],'FAIL')
 def test_exclusion_is_data_driven(self):
  kept,audit=apply_feature_exclusions([{'properties':{'stable_id':'a'}},{'properties':{'stable_id':'b'}}],{'a'}); self.assertEqual((len(kept),audit['excluded_count']),(1,1))
 def test_unknown_exclusion_fails(self):
  with self.assertRaises(ValueError): apply_feature_exclusions([{'properties':{'stable_id':'a'}}],{'x'})
