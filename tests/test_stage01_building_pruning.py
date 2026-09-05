import csv
from dataclasses import replace
from pathlib import Path
import sqlite3
import tempfile
import unittest

import fiona
from shapely.geometry import box, mapping, shape

from pipeline.stage01_base_map.building_pruning import (
    PruningPolicy, plan_pruning, removal_fields, write_removal_receipts, write_partitioned_review,
)


def plan(areas, roads=(), pairs=(), policy=PruningPolicy()):
    return plan_pruning(inventory=sorted(areas.items()), road_ids=roads,
                        overlap_pairs=pairs, area_lookup=areas.__getitem__, policy=policy)


class BuildingPruningTests(unittest.TestCase):
    def test_road_always_removed(self):
        self.assertEqual(plan({'a': 200}, ['a']).reasons['a'], ('ROAD_INTRUSION',))

    def test_less_than_ten_removed(self):
        self.assertEqual(plan({'a': 9.99999999}).reasons['a'], ('TINY_BUILDING',))

    def test_exact_ten_survives(self):
        self.assertEqual(plan({'a': 10}).reasons, {})

    def test_overlap_preexisting_road_removal(self):
        p = plan({'a': 20, 'b': 30}, ['a'], [('a', 'b')])
        self.assertEqual(set(p.reasons), {'a'}); self.assertEqual(p.raw_counts['BUILDING_OVERLAP'], 0)

    def test_overlap_preexisting_tiny_removal(self):
        self.assertEqual(set(plan({'a': 4, 'b': 30}, pairs=[('a', 'b')]).reasons), {'a'})

    def test_smaller_removed(self):
        p = plan({'a': 30, 'b': 20}, pairs=[('a', 'b')])
        self.assertEqual(p.reasons, {'b': ('BUILDING_OVERLAP',)})

    def test_equal_area_tie(self):
        self.assertEqual(set(plan({'a': 20, 'b': 20}, pairs=[('b', 'a')]).reasons), {'b'})

    def test_tolerance_not_applied_to_tiny_threshold(self):
        p = plan({'a': 20, 'b': 20 - 5e-7}, pairs=[('a', 'b')])
        self.assertEqual(set(p.reasons), {'b'})
        p = plan({'a': 20 - 5e-7, 'b': 20}, pairs=[('a', 'b')])
        self.assertEqual(set(p.reasons), {'b'})

    def test_graph_chain_postcondition(self):
        pairs=[('b', 'c'), ('a', 'b'), ('c', 'd'), ('a', 'c')]
        p = plan({'a': 20, 'b': 30, 'c': 40, 'd': 50}, pairs=pairs)
        self.assertTrue(all(a in p.reasons or b in p.reasons for a,b in pairs))
        self.assertEqual(p.reasons, plan({'a': 20, 'b': 30, 'c': 40, 'd': 50}, pairs=reversed(pairs)).reasons)

    def test_merge_road_tiny_reasons(self):
        p = plan({'a': 4, 'b': 30}, ['a'], [('a', 'b')])
        self.assertEqual(p.reasons['a'], ('ROAD_INTRUSION', 'TINY_BUILDING'))
        fields = removal_fields(p.reasons['a'], 4)
        self.assertEqual(fields['PRIMARY_REMOVE_REASON'], 'ROAD_INTRUSION')
        self.assertEqual(fields['REMOVE_OVERLAP'], 'NO')

    def test_count_accounting(self):
        p = plan({'a': 4, 'b': 20, 'c': 30}, ['a'], [('b', 'c')])
        self.assertEqual(len(p.reasons)+p.surviving_count, 3)
        self.assertEqual(p.raw_counts, {'ROAD_INTRUSION':1, 'TINY_BUILDING':1, 'BUILDING_OVERLAP':1})

    def test_no_surviving_small_road_or_pair(self):
        areas={'a':2, 'b':10, 'c':20, 'd':30, 'e':40};roads=['b'];pairs=[('c','d'),('d','e')]
        p=plan(areas,roads,pairs);remaining=set(areas)-set(p.reasons)
        self.assertTrue(all(areas[s]>=10 for s in remaining))
        self.assertFalse(remaining & set(roads))
        self.assertTrue(all(not {a,b}<=remaining for a,b in pairs))

    def test_receipts_unique_sorted(self):
        areas={'z':4,'a':2,'c':20};p=plan(areas,['a'])
        with tempfile.TemporaryDirectory() as tmp:
            ids=Path(tmp)/'ids.txt';receipt=Path(tmp)/'receipt.csv'
            write_removal_receipts(p,areas.__getitem__,ids,receipt)
            self.assertEqual(ids.read_text(),'a\nz\n')
            with receipt.open() as f: rows=list(csv.DictReader(f))
            self.assertEqual([r['STABLE_ID'] for r in rows],['a','z'])
            with self.assertRaises(ValueError):write_removal_receipts(p,areas.__getitem__,ids,receipt)

    def test_invalid_or_missing_ids_fail(self):
        with self.assertRaises(ValueError):plan({'a':20},['missing'])
        with self.assertRaises(KeyError):plan({'a':20},pairs=[('a','missing')])

    def test_invalid_area_fails(self):
        for area in (0,-1,float('nan'),float('inf')):
            with self.subTest(area=area),self.assertRaises(ValueError):plan({'a':area})

    def test_duplicate_pairs_fail(self):
        with self.assertRaises(ValueError):plan({'a':20,'b':30},pairs=[('a','b'),('b','a')])

    def test_duplicate_inventory_fails(self):
        with self.assertRaises(ValueError):plan_pruning(inventory=[('a',20),('a',20)],road_ids=[],overlap_pairs=[],area_lookup=lambda s:20)

    def test_policy_is_review_only_and_validated(self):
        self.assertEqual(PruningPolicy().receipt()['policy_scope'],'DERIVED_REVIEW_CANDIDATE_NOT_PRODUCTION')
        with self.assertRaises(ValueError):replace(PruningPolicy(),tiny_threshold_m2=float('nan'))
        with self.assertRaises(ValueError):replace(PruningPolicy(),area_crs='EPSG:4326')

    def test_empty_inventory(self):
        p=plan({});self.assertEqual((p.total,p.surviving_count,p.reasons),(0,0,{}))

    def test_partition_geopackage_counts_indexes_and_exact_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);src=root/'source.geojson';out=root/'pruned.gpkg'
            geoms={'a':box(128,35,128.001,35.001),'b':box(128.1,35,128.101,35.001),'c':box(128.2,35,128.201,35.001)}
            fields={'stable_id':'str','height':'float','heightSource':'str'}
            with fiona.open(src,'w',driver='GeoJSON',crs='EPSG:4326',schema={'geometry':'Polygon','properties':fields}) as f:
                for sid,g in geoms.items():f.write({'geometry':mapping(g),'properties':{'stable_id':sid,'height':12.,'heightSource':'PUBLIC_A16'}})
            original=src.read_bytes();areas={'a':4.,'b':20.,'c':30.};p=plan(areas,['b'])
            counts=write_partitioned_review(source=src,output=out,plan=p,area_lookup=areas.__getitem__,batch_size=1)
            self.assertEqual(counts,{'buildings_pruned':1,'buildings_removed':2})
            self.assertEqual(src.read_bytes(),original)
            seen=set()
            for layer,count in counts.items():
                with fiona.open(out,layer=layer) as f:
                    self.assertEqual(len(f),count);self.assertEqual(f.crs.to_epsg(),4326)
                    for record in f:
                        props=record['properties'];sid=props['stable_id'];self.assertNotIn(sid,seen);seen.add(sid)
                        self.assertEqual(props['stable_id'],sid);self.assertEqual(props['height'],12.)
                        self.assertEqual(props['heightSource'],'PUBLIC_A16');self.assertTrue(shape(record['geometry']).equals_exact(geoms[sid],0))
                with sqlite3.connect(out) as db:self.assertEqual(db.execute(f'SELECT COUNT(*) FROM rtree_{layer}_geom').fetchone()[0],count)
            self.assertEqual(seen,set(areas))


if __name__=='__main__':unittest.main()
