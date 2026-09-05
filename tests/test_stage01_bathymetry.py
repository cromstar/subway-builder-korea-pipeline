import gzip, hashlib, json, tempfile, unittest
from pathlib import Path

from pipeline.stage01_base_map.bathymetry import (
    BathymetryPolicy, BathymetrySample, BathymetrySourceReceipt, build_bathymetry,
    load_samples, validate_bathymetry_outputs, write_bathymetry_outputs,
)


def sha(path): return hashlib.sha256(path.read_bytes()).hexdigest()
def mask(): return {"type":"Polygon","coordinates":[[[0,0],[.02,0],[.02,.02],[0,.02],[0,0]]]}
def samples(): return (BathymetrySample(.001,.001,2), BathymetrySample(.019,.001,8), BathymetrySample(.001,.019,30), BathymetrySample(.019,.019,220))
def policy(): return BathymetryPolicy((5,10,20,30,50,75,100,150,200),support_edge_m=4000,cell_size_degrees=.01)
class BathymetryTests(unittest.TestCase):
 def test_policy_rejects_unsorted_bands(self):
  with self.assertRaises(ValueError): BathymetryPolicy((10,5)).validate()
 def test_policy_rejects_nonpositive_support(self):
  with self.assertRaises(ValueError): BathymetryPolicy((5,),support_edge_m=0).validate()
 def test_policy_rejects_positive_fallback(self):
  with self.assertRaises(ValueError): BathymetryPolicy((5,),fallback_depth_m=5).validate()
 def test_policy_rejects_unknown_interpolation(self):
  with self.assertRaises(ValueError): BathymetryPolicy((5,),interpolation='CUBIC').validate()
 def test_renderer_depth_mins(self): self.assertEqual(policy().renderer_depth_mins[:3],(-5,-10,-20))
 def test_positive_becomes_negative_and_bands_ordered(self):
  r=build_bathymetry(samples=samples(),policy=policy(),bbox=(0,0,.02,.02),water_mask=mask()); self.assertTrue(r.foundations); self.assertTrue(all(f['properties']['depth_min']<0 for f in r.foundations)); self.assertEqual(sorted({f['properties']['depth_min'] for f in r.foundations},reverse=True),list(dict.fromkeys(f['properties']['depth_min'] for f in r.foundations)))
 def test_negative_is_preserved_but_excluded(self):
  r=build_bathymetry(samples=(*samples(),BathymetrySample(.01,.01,-.2)),policy=policy(),bbox=(0,0,.02,.02),water_mask=mask()); self.assertEqual((r.counters['NEGATIVE_SOURCE_POINT_COUNT'],r.counters['SOURCE_POINTS_USED']),(1,4))
 def test_duplicate_collapse_and_conflict_fail_closed(self):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d)/'x.csv'; p.write_text('longitude,latitude,source_depth\n0,0,1\n0,0,1\n1,1,2\n',encoding='utf8'); receipt=BathymetrySourceReceipt('x','x',p,sha(p)); self.assertEqual(len(load_samples(receipt)),2)
   p.write_text('longitude,latitude,source_depth\n0,0,1\n0,0,2\n',encoding='utf8'); receipt=BathymetrySourceReceipt('x','x',p,sha(p));
   with self.assertRaisesRegex(ValueError,'CONFLICTING'): load_samples(receipt)
 def test_bad_receipt_hash_fails(self):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d)/'x.csv'; p.write_text('longitude,latitude,source_depth\n0,0,1\n',encoding='utf8')
   with self.assertRaisesRegex(ValueError,'RECEIPT'): load_samples(BathymetrySourceReceipt('x','x',p,'0'*64))
 def test_bad_sample_fails(self):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d)/'x.csv'; p.write_text('longitude,latitude,source_depth\nbad,0,1\n',encoding='utf8')
   with self.assertRaisesRegex(ValueError,'INVALID'): load_samples(BathymetrySourceReceipt('x','x',p,sha(p)))
 def test_no_extrapolation_or_long_edge_bridge(self):
  sparse=(BathymetrySample(0,0,5),BathymetrySample(.1,0,5),BathymetrySample(0,.1,5)); r=build_bathymetry(samples=sparse,policy=BathymetryPolicy((5,),support_edge_m=200),bbox=(0,0,.1,.1),water_mask={"type":"Polygon","coordinates":[[[0,0],[.1,0],[.1,.1],[0,.1],[0,0]]]}); self.assertEqual(len(r.foundations),0); self.assertGreater(r.counters['REJECTED_UNSUPPORTED_TRIANGLE_COUNT'],0)
 def test_water_clip_and_hole_retention(self):
  water={"type":"Polygon","coordinates":[[[0,0],[.02,0],[.02,.02],[0,.02],[0,0]],[[.008,.008],[.012,.008],[.012,.012],[.008,.012],[.008,.008]]]}; r=build_bathymetry(samples=samples(),policy=policy(),bbox=(0,0,.02,.02),water_mask=water); self.assertFalse(any(__import__('shapely').geometry.shape(f['geometry']).contains(__import__('shapely').geometry.Point(.01,.01)) for f in r.foundations))
 def test_index_schema_deterministic_and_paired_outputs(self):
  r=build_bathymetry(samples=samples(),policy=policy(),bbox=(0,0,.02,.02),water_mask=mask()); validate_bathymetry_outputs(r.depth_index,r.foundations)
  with tempfile.TemporaryDirectory() as d:
   a=Path(d)/'a.gz'; b=Path(d)/'b.json'; write_bathymetry_outputs(r,index_path=a,foundations_path=b); first=a.read_bytes(); write_bathymetry_outputs(r,index_path=a,foundations_path=b); self.assertEqual(first,a.read_bytes()); self.assertEqual(json.load(gzip.open(a,'rt'))['schema_version'],'ocean-depth-index/v1')
 def test_index_cell_mapping_is_bbox_driven(self):
  r=build_bathymetry(samples=samples(),policy=policy(),bbox=(0,0,.02,.02),water_mask=mask()); self.assertEqual(r.depth_index['bbox'],[0,0,.02,.02]); self.assertTrue(all(cell[0] < r.depth_index['grid'][0] and cell[1] < r.depth_index['grid'][1] for cell in r.depth_index['cells']))
 def test_deepest_open_band_uses_minus_200(self):
  r=build_bathymetry(samples=samples(),policy=policy(),bbox=(0,0,.02,.02),water_mask=mask()); self.assertIn(-200,{f['properties']['depth_min'] for f in r.foundations})
 def test_foundation_properties_are_renderer_contract(self):
  r=build_bathymetry(samples=samples(),policy=policy(),bbox=(0,0,.02,.02),water_mask=mask()); self.assertTrue(all(f['properties']['kind']=='ocean_foundation' for f in r.foundations))
 def test_empty_water_emits_no_foundations(self):
  r=build_bathymetry(samples=samples(),policy=policy(),bbox=(0,0,.02,.02),water_mask={"type":"Polygon","coordinates":[]}); self.assertEqual(len(r.foundations),0)
 def test_index_depths_match_foundations(self):
  r=build_bathymetry(samples=samples(),policy=policy(),bbox=(0,0,.02,.02),water_mask=mask()); self.assertTrue({x['d'] for x in r.depth_index['depths']} <= {f['properties']['depth_min'] for f in r.foundations})
 def test_stats_are_consistent(self):
  r=build_bathymetry(samples=samples(),policy=policy(),bbox=(0,0,.02,.02),water_mask=mask()); self.assertEqual(r.depth_index['stats']['count'],len(r.depth_index['depths']))
 def test_malformed_and_overlap_fail(self):
  r=build_bathymetry(samples=samples(),policy=policy(),bbox=(0,0,.02,.02),water_mask=mask()); bad=dict(r.depth_index); bad['cells']=[[999,0,0]]
  with self.assertRaises(ValueError): validate_bathymetry_outputs(bad,r.foundations)
  overlapping=(r.foundations[0],r.foundations[0])
  with self.assertRaises(ValueError): validate_bathymetry_outputs(r.depth_index,overlapping)
