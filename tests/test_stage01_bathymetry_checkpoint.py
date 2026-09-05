import json
import tempfile
import unittest
from pathlib import Path

from pipeline.stage01_base_map.bathymetry import _json_hash, iter_merged_cell_groups, validate_cell_checkpoint_receipt, validate_sorted_cell_checkpoint, validate_streamed_foundations, write_streamed_foundations, write_temp_depth_and_cell_streams, write_streamed_depth_index

def record(x,y,d,p):
    geometry={"b":[0,0,1,1],"d":d,"p":[p]}
    return {"cell_key":[x,y],"depth_min":d,"geometry":geometry,"geometry_hash":_json_hash(geometry)}
def write(path, rows): path.write_text(''.join(json.dumps(r,sort_keys=True,separators=(',',':'))+'\n' for r in rows)); return path

class BathymetryCheckpointTests(unittest.TestCase):
 def test_validator_and_receipt(self):
  with tempfile.TemporaryDirectory() as d:
   p=write(Path(d)/'a.ndjson',[record(0,0,-5,[[0,0],[1,0],[1,1],[0,0]])]); r=validate_sorted_cell_checkpoint(p); self.assertEqual(r['record_count'],1)
   validate_cell_checkpoint_receipt({"schema_version":r['schema_version'],"source_foundation_checkpoint":"x","source_foundation_sha256":"0"*64,"bathymetry_policy_hash":"1"*64,"cell_record_schema":"geometry-bearing-cell-record/v1","record_count":1,"sha256":r['sha256'],"sort_order":r['sort_order']})
 def test_unsorted_and_hash_mismatch_fail(self):
  with tempfile.TemporaryDirectory() as d:
   p=write(Path(d)/'a.ndjson',[record(1,0,-5,[[0,0],[1,0],[1,1],[0,0]]),record(0,0,-5,[[0,0],[1,0],[1,1],[0,0]])])
   with self.assertRaises(ValueError): validate_sorted_cell_checkpoint(p)
   with self.assertRaises(ValueError): validate_sorted_cell_checkpoint(p,expected_sha256='0'*64)
 def test_three_stream_merge_preserves_geometry(self):
  with tempfile.TemporaryDirectory() as d:
   a=record(0,0,-5,[[0,0],[1,0],[1,1],[0,0]]); b=record(0,0,-5,[[0,0],[.5,0],[.5,.5],[0,0]]); c=record(0,0,-10,[[.5,.5],[1,.5],[1,1],[.5,.5]])
   paths=[write(Path(d)/'1',[a]),write(Path(d)/'2',[a,b]),write(Path(d)/'3',[c,record(1,0,-5,[[0,0],[1,0],[1,1],[0,0]])])]; stats={}; groups=list(iter_merged_cell_groups(list(reversed(paths)),counters=stats)); self.assertEqual([len(g[1]) for g in groups],[3,1]); self.assertEqual(stats['EXACT_DUPLICATE_COUNT'],1); self.assertEqual(stats['MULTI_DEPTH_CELL_COUNT'],1)
 def test_zero_based_refs_and_streams(self):
  with tempfile.TemporaryDirectory() as d:
   a=record(0,0,-5,[[0,0],[1,0],[1,1],[0,0]]); b=record(0,0,-10,[[0,0],[.5,0],[.5,.5],[0,0]]); c=record(1,0,-5,[[0,0],[1,0],[1,1],[0,0]])
   result=write_temp_depth_and_cell_streams(iter([((0,0),(a,b)),((1,0),(c,))]),depth_path=Path(d)/'depths.ndjson',cell_path=Path(d)/'cells.ndjson',policy_hash='0'*64)
   self.assertEqual((result['FINAL_DEPTH_ENTRY_COUNT'],result['FINAL_CELL_COUNT'],result['MULTI_DEPTH_CELL_COUNT']),(3,2,1)); self.assertEqual((Path(d)/'cells.ndjson').read_text().splitlines()[0],'[0,0,0,1]')
 def test_streamed_index_roundtrip(self):
  with tempfile.TemporaryDirectory() as d:
   a=record(0,0,-5,[[0,0],[1,0],[1,1],[0,0]]); r=write_temp_depth_and_cell_streams(iter([((0,0),(a,))]),depth_path=Path(d)/'d',cell_path=Path(d)/'c',policy_hash='0'*64)
   output=Path(d)/'i.gz'; index=write_streamed_depth_index(cell_path=Path(d)/'c',depth_path=Path(d)/'d',cell_receipt=r['cell_receipt'],depth_receipt=r['depth_receipt'],bbox=(0,0,1,1),cell_size=.1,output=output); self.assertEqual((index['cell_count'],index['depth_count']),(1,1)); self.assertEqual(index['path'],str(output))
 def test_streamed_foundation_writer_and_validator(self):
  with tempfile.TemporaryDirectory() as d:
   source=Path(d)/'checkpoint.geojson'; source.write_text(json.dumps({'type':'FeatureCollection','features':[{'type':'Feature','properties':{'kind':'ocean_foundation','depth_min':-5},'geometry':{'type':'Polygon','coordinates':[[[0,0],[1,0],[1,1],[0,0]]]}}]}))
   output=Path(d)/'foundations.geojson'; receipt=write_streamed_foundations([source],output)
   self.assertEqual(receipt['feature_count'],1); self.assertTrue(validate_streamed_foundations(output,expected_feature_count=1)['valid'])
