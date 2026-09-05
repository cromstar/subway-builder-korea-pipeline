import tempfile,unittest
from pathlib import Path
from shapely.geometry import box
from pyproj import Transformer
from pipeline.stage01_base_map.manual_building_finalization import *

PROJECT=Transformer.from_crs(4326,5179,always_xy=True).transform

class ManualFinalizationTests(unittest.TestCase):
 def test_union_and_cancel_precedence(self):
  final,_,sets=resolve_removals(['a','b'],{'x.geojson':['b','c']},['a','c'])
  self.assertEqual(final,{'b'});self.assertEqual(sets['manual'],{'b','c'})
 def test_cancel_overrides_aggressive_and_manual(self):
  self.assertEqual(resolve_removals(['a'],{'x':['a']},['a'])[0],set())
 def test_provenance_filenames(self):
  _,p,_=resolve_removals([],{'b.geojson':['x'],'a.geojson':['x']},[])
  self.assertEqual(p['x'],{'a.geojson','b.geojson'})
 def test_stable_id(self):
  self.assertEqual(osm_stable_id('CITY_OSM','a42'),'osm:CITY_OSM:a42')
  with self.assertRaises(ValueError):osm_stable_id('CITY_OSM','x42')
 def test_exact_containment(self):
  p=(129,35);g=box(128.999,34.999,129.001,35.001)
  self.assertEqual(match_structure(p,[('a1',g,{'building':'yes'})],PROJECT)['status'],'EXACT_CONTAINMENT')
 def test_nearest_unambiguous(self):
  p=(129,35);g=box(129.00005,34.9999,129.0001,35.0001)
  self.assertEqual(match_structure(p,[('a1',g,{'building':'yes'})],PROJECT)['status'],'NEAREST_UNAMBIGUOUS')
 def test_ambiguous_containment_fails_closed(self):
  g=box(128.99,34.99,129.01,35.01);r=match_structure((129,35),[('a1',g,{'building':'yes'}),('a2',g,{'building:part':'yes'})],PROJECT)
  self.assertEqual(r['status'],'AMBIGUOUS');self.assertNotIn('candidate',r)
 def test_nearest_ambiguity_fails_closed(self):
  a=box(129.00005,34.9999,129.0001,35.0001);b=box(128.9999,34.9999,128.99995,35.0001)
  self.assertEqual(match_structure((129,35),[('a1',a,{'building':'yes'}),('a2',b,{'building':'yes'})],PROJECT)['status'],'AMBIGUOUS')
 def test_not_found_fails_closed(self):
  self.assertEqual(match_structure((129,35),[('a1',box(130,36,131,37),{'building':'yes'})],PROJECT)['status'],'NOT_FOUND')
 def test_nonpolygon_or_unsupported_not_found(self):
  self.assertEqual(match_structure((129,35),[('a1',box(128.99,34.99,129.01,35.01),{})],PROJECT)['status'],'NOT_FOUND')
 def test_height_override_only_requested_fields(self):
  p=building_override({'stable_id':'a','RAW_A16':20});self.assertEqual((p['height'],p['heightSource'],p['heightRule'],p['RAW_A16']),(10.,'MANUAL_OSM_OVERRIDE','MANUAL_FIXED_10M',20))
 def test_foundation_override(self):
  p=foundation_override({'stable_id':'a','foundationDepth':2});self.assertEqual((p['foundationDepth'],p['foundationPolicy']),(10.,'MANUAL_FIXED_10M'))
 def test_stream_delete_add_sorted(self):
  def f(s):return {'type':'Feature','geometry':{},'properties':{'stable_id':s}}
  out=list(merge_feature_stream(iter([f('b'),f('d')]),{'a':f('a'),'c':f('c')},{'b'},{}))
  self.assertEqual([x['properties']['stable_id'] for x in out],['a','c','d'])
 def test_existing_addition_collision_fails(self):
  f={'type':'Feature','geometry':{},'properties':{'stable_id':'a'}}
  with self.assertRaises(ValueError):list(merge_feature_stream(iter([f]),{'a':f},set(),{}))
 def test_existing_override_not_duplicate(self):
  f={'type':'Feature','geometry':{'type':'Polygon'},'properties':{'stable_id':'a','height':4}}
  out=list(merge_feature_stream(iter([f]),{},set(),{'a':building_override(f['properties'])}))
  self.assertEqual(len(out),1);self.assertEqual(out[0]['properties']['height'],10)
 def test_neutral_companion_invents_no_demand(self):
  p=neutral_allocation_properties('osm:X:a1','a1',100,(1,2),'PUBLIC_PRIMARY_OSM_SUPPLEMENT')
  d=p['strategy_data'];self.assertFalse(d['allocation_eligible']);self.assertTrue(d['excluded_structure']);self.assertFalse(d['residential_suitable']);self.assertFalse(d['workplace_suitable'])

if __name__=='__main__':unittest.main()
