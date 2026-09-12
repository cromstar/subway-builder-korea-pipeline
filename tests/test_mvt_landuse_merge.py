"""Synthetic standard-library tests for the generic MVT Layer merger."""
from __future__ import annotations

import hashlib
import struct
import unittest

from pipeline import mvt_landuse_merge as m


MAX_U64 = (1 << 64) - 1
LOGICAL_CASE_COUNT = 32
STATS = {
    "base_raw_mismatch": 0, "geometry_mismatch": 0, "type_mismatch": 0,
    "property_mismatch": 0, "invalid_tags": 0,
}


def ld(field, payload):
    return m._field(field, payload)


def vi(field, value):
    return m._enc((field << 3) | 0) + m._enc(value)


def fixed32(field, payload):
    return m._enc((field << 3) | 5) + payload


def fixed64(field, payload):
    return m._enc((field << 3) | 1) + payload


def value(kind, data):
    if kind == "string":
        return ld(1, data.encode())
    if kind == "float":
        return fixed32(2, struct.pack("<f", data))
    if kind == "double":
        return fixed64(3, struct.pack("<d", data))
    return vi({"int": 4, "uint": 5, "sint": 6, "bool": 7}[kind], data)


def feature(tags=(), ident=None, geom=b"\x09\x00\x00", ftype=3, unknown=b""):
    data = b"" if ident is None else vi(1, ident)
    if tags:
        data += ld(2, b"".join(m._enc(i) for i in tags))
    data += vi(3, ftype) + ld(4, geom) + unknown
    return data


def layer(features=(), keys=(b"kind",), values=(value("string", "park"),),
          name=b"landuse", extent=4096, version=2, unknown=b""):
    return (ld(1, name) + b"".join(ld(2, x) for x in features) +
            b"".join(ld(3, x) for x in keys) +
            b"".join(ld(4, x) for x in values) + vi(5, extent) +
            vi(15, version) + unknown)


def parsed(data):
    return m._parse_layer(data)


def properties(parts, feature_body):
    tags = m._tags(feature_body)
    if len(tags) % 2:
        raise AssertionError("odd output tag count")
    result = []
    for key_index, value_index in zip(tags[::2], tags[1::2]):
        if key_index >= len(parts["keys"]) or value_index >= len(parts["values"]):
            STATS["invalid_tags"] += 1
            raise AssertionError("invalid output tag index")
        result.append((parts["keys"][key_index], m._value_identity(parts["values"][value_index])))
    return result


def geometry_field(feature_body):
    return [raw for n, _, raw in m._parts(feature_body) if n == 4]


def type_field(feature_body):
    return [raw for n, _, raw in m._parts(feature_body) if n == 3]


def nontrivial_case():
    unknown_feature = vi(99, 7)
    unknown_layer = fixed32(98, b"ABCD")
    base = layer(
        [feature((0, 0), 5, b"base"), feature((), None, b"base-idless")],
        keys=(b"kind",), values=(value("string", "park"),), unknown=unknown_layer)
    overlay = layer(
        [feature((0, 0, 1, 1), 5, b"collision", unknown=unknown_feature),
         feature((1, 2), 9, b"new"), feature((0, 0), None, b"idless")],
        keys=(b"kind", b"sort_rank"),
        values=(value("string", "park"), value("int", 1), value("bool", 1)),
        unknown=vi(97, 3))
    return base, overlay


class MvtLayerMergerTests(unittest.TestCase):
    def assert_base_prefix(self, base, result):
        bp, rp = parsed(base), parsed(result)
        if rp["features"][:len(bp["features"])] != bp["features"]:
            STATS["base_raw_mismatch"] += 1
        self.assertEqual(rp["features"][:len(bp["features"])], bp["features"])
        self.assertEqual(rp["keys"][:len(bp["keys"])], bp["keys"])
        self.assertEqual(rp["values"][:len(bp["values"])], bp["values"])

    def assert_overlay_preserved(self, overlay, result, base_count):
        op, rp = parsed(overlay), parsed(result)
        output = rp["features"][base_count:]
        self.assertEqual(len(output), len(op["features"]))
        for source, merged in zip(op["features"], output):
            if geometry_field(source) != geometry_field(merged):
                STATS["geometry_mismatch"] += 1
            if type_field(source) != type_field(merged):
                STATS["type_mismatch"] += 1
            self.assertEqual(geometry_field(source), geometry_field(merged))
            self.assertEqual(type_field(source), type_field(merged))
            if properties(op, source) != properties(rp, merged):
                STATS["property_mismatch"] += 1
            self.assertEqual(properties(op, source), properties(rp, merged))

    def test_basic_key_value_and_tag_cases(self):
        # 1 base-only; 2 empty-base; 3 shared-key; 4 new-key; 5 shared-string;
        # 6 new-string; 7 lexical/type distinction; 8 int/uint/sint; 9 float/double;
        # 10 bool; 11 multiple tag remap.
        with self.subTest("base_only"):
            base = layer([feature((0, 0), 1)])
            result = m.merge_mvt_layers(base, layer(features=(), keys=(), values=()))
            self.assert_base_prefix(base, result)
        with self.subTest("empty_base"):
            empty = layer(features=(), keys=(), values=())
            overlay = layer([feature((0, 0), 1)])
            result = m.merge_mvt_layers(empty, overlay)
            self.assert_overlay_preserved(overlay, result, 0)
        with self.subTest("tables_and_types"):
            base = layer([feature((0, 0), 1)], keys=(b"kind",), values=(
                value("string", "1"), value("int", 1), value("uint", 1),
                value("sint", 1), value("float", 1.0), value("double", 1.0),
                value("bool", 1)))
            overlay = layer([feature((1, 2, 0, 6), 2)],
                keys=(b"kind", b"sort_rank"), values=(
                    value("string", "1"), value("int", 1), value("uint", 1),
                    value("sint", 1), value("float", 1.0), value("double", 1.0),
                    value("bool", 1), value("string", "new")))
            result = m.merge_mvt_layers(base, overlay)
            rp = parsed(result)
            self.assertEqual(rp["keys"], [b"kind", b"sort_rank"])
            self.assertEqual(len(rp["values"]), 8)
            self.assert_base_prefix(base, result)
            self.assert_overlay_preserved(overlay, result, 1)

    def test_fail_closed_cases(self):
        # 12 odd tags; 13 invalid key; 14 invalid value; 28 extent; 29 version;
        # 30 name; 31 malformed Value.
        base = layer([feature((0, 0), 1)])
        bad_layers = [
            layer([feature((0,), 2)]),
            layer([feature((2, 0), 2)]),
            layer([feature((0, 2), 2)]),
            layer([feature((0, 0), 2)], extent=1),
            layer([feature((0, 0), 2)], version=3),
            layer([feature((0, 0), 2)], name=b"other"),
            layer([feature((0, 0), 2)], values=(b"\x0a\x81",)),
        ]
        for candidate in bad_layers:
            with self.subTest(candidate=candidate):
                with self.assertRaises(ValueError):
                    m.merge_mvt_layers(base, candidate)

    def test_id_policy_and_boundaries(self):
        # 15 base-idless; 16 overlay-idless; 17 noncollision; 18 single collision;
        # 19 multiple collisions; 20 collision with replacement; 21 uint64 overflow.
        base = layer([feature((0, 0), 5), feature((0, 0), 7), feature((), None)])
        overlay = layer([feature((0, 0), 5), feature((0, 0), 8),
                         feature((0, 0), 5), feature((), None)])
        result = parsed(m.merge_mvt_layers(base, overlay))
        self.assertEqual([m._feature_id(f) for f in result["features"]],
                         [5, 7, None, 8, 9, 10, None])
        self.assertEqual(parsed(base)["features"], result["features"][:3])
        with self.subTest("overflow"):
            maximum = layer([feature((0, 0), MAX_U64)])
            collide = layer([feature((0, 0), MAX_U64)])
            with self.assertRaises(ValueError):
                m.merge_mvt_layers(maximum, collide)

    def test_raw_feature_geometry_and_unknown_preservation(self):
        # 22 polygon; 23 polygon hole; 24 complex; 25 overlay unknown; 26 base unknown;
        # 27 layer unknown.
        polygon = b"\x09\x00\x00\x1a\x14\x00\x00\x00\x00\x0f"
        holes = b"\x09\x00\x00\x1a\x10\x00\x00\x0f\x09\x02\x02\x1a\x08\x00\x00\x0f"
        complex_geom = polygon + holes + b"\x09\x06\x06\x1a\x08\x00\x00\x0f"
        base_unknown = fixed64(91, b"12345678")
        overlay_unknown = fixed32(92, b"ABCD")
        base_layer_unknown = vi(90, 4)
        layer_unknown = vi(93, 3)
        base = layer([feature((0, 0), 1, polygon, unknown=base_unknown)],
                     unknown=base_layer_unknown)
        overlay = layer([feature((0, 0), 2, holes, unknown=overlay_unknown),
                         feature((0, 0), 3, complex_geom)], unknown=layer_unknown)
        result = m.merge_mvt_layers(base, overlay)
        rp = parsed(result)
        self.assert_base_prefix(base, result)
        self.assertIn(base_unknown, rp["features"][0])
        self.assertIn(overlay_unknown, rp["features"][1])
        self.assertIn(base_layer_unknown, rp["unknown"])
        self.assertIn(layer_unknown, rp["unknown"])
        self.assert_overlay_preserved(overlay, result, 1)

    def test_deterministic_nontrivial_case(self):
        # 32 deterministic repeat with shared/new tables, IDs, ID-less and unknowns.
        base, overlay = nontrivial_case()
        outputs = [m.merge_mvt_layers(base, overlay) for _ in range(3)]
        self.assertEqual(outputs[0], outputs[1])
        self.assertEqual(outputs[1], outputs[2])
        self.assert_base_prefix(base, outputs[0])
        self.assert_overlay_preserved(overlay, outputs[0], len(parsed(base)["features"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
