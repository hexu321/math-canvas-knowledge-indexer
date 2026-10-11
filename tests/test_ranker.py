from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


SCRIPT = Path(__file__).parents[1] / "scripts" / "rank_canvas_candidates.py"
SPEC = importlib.util.spec_from_file_location("math_canvas_ranker_unit", SCRIPT)
assert SPEC and SPEC.loader
RANKER = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = RANKER
SPEC.loader.exec_module(RANKER)


class RankerCoreTest(unittest.TestCase):
    def test_optional_colon_filter_preserves_generic_retrieval(self) -> None:
        paths = [
            Path("基础.canvas"),
            Path("【数学】联系：极限.canvas"),
            Path("【数学】联系：函数极限：单调有界.canvas"),
            Path("【数学】联系：函数：极限：单调有界.canvas"),
        ]
        self.assertEqual(RANKER.filter_canvas_by_filename(paths, 0), paths)
        self.assertEqual(RANKER.filter_canvas_by_filename(paths, 2), paths[2:])
        self.assertEqual(RANKER.filter_canvas_by_filename(paths, 3), paths[3:])
        with self.assertRaises(ValueError):
            RANKER.filter_canvas_by_filename(paths, -1)

    def test_rrf_ignores_zero_score_rows(self) -> None:
        ranks = RANKER.rank_map({"hit": 1.0, "zero_a": 0.0, "zero_b": 0.0})
        self.assertEqual(ranks, {"hit": 1})

    def test_group_membership_requires_full_rectangle_containment(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "geometry.canvas"
            path.write_text(
                json.dumps(
                    {
                        "nodes": [
                            {"id": "g", "type": "group", "label": "目标组", "x": 0, "y": 0, "width": 100, "height": 100},
                            {"id": "inside", "type": "text", "text": "inside", "x": 10, "y": 10, "width": 20, "height": 20},
                            {"id": "overlap", "type": "text", "text": "overlap", "x": 90, "y": 10, "width": 20, "height": 20},
                        ],
                        "edges": [],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            structure = RANKER.load_canvas_structure(path)
            assert structure is not None
            self.assertEqual(structure.node_to_group.get("inside"), "目标组")
            self.assertNotIn("overlap", structure.node_to_group)

    def test_00_index_is_router_role(self) -> None:
        self.assertTrue(RANKER.is_router_canvas(Path("资料库/A4/00_index/导航.canvas")))
        self.assertFalse(RANKER.is_router_canvas(Path("资料库/A4/10_by_prefix/知识.canvas")))

    def test_math_aliases_canonicalize_without_dropping_query_context(self) -> None:
        variants = RANKER.build_query_variants("多元微分学 解方程技巧")
        self.assertEqual(variants[0].source, "primary")
        self.assertEqual(variants[0].weight, 1.0)
        canonical = [item for item in variants if item.source == "math_canonical"]
        self.assertEqual(len(canonical), 1)
        self.assertIn("多元函数微分学", canonical[0].text)
        self.assertIn("方程求解", canonical[0].text)
        self.assertIn("解方程技巧", canonical[0].text)

    def test_semantic_core_strips_trailing_assistant_intent(self) -> None:
        self.assertEqual(
            RANKER.semantic_core_query("直线在平面上的投影 解题方法和思路"),
            "直线在平面上的投影",
        )
        variants = RANKER.build_query_variants("直线在平面上的投影 解题方法")
        self.assertEqual(variants[0].source, "primary_core")
        self.assertEqual(variants[0].text, "直线在平面上的投影")
        self.assertTrue(any(item.source == "raw_context" for item in variants))
        relation = [item for item in variants if item.source == "math_relation"]
        self.assertEqual(len(relation), 1)
        self.assertIn("投影方程", relation[0].text)
        self.assertIn("消元", relation[0].text)

        implicit = RANKER.build_query_variants("隐函数的二阶偏导数怎么计算")
        implicit_relation = [item for item in implicit if item.source == "math_relation"]
        self.assertEqual(len(implicit_relation), 1)
        self.assertIn("链式求导", implicit_relation[0].text)

    def test_nested_groups_keep_outer_to_inner_and_ignore_placeholder_labels(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "nested.canvas"
            path.write_text(
                json.dumps(
                    {
                        "nodes": [
                            {"id": "outer", "type": "group", "label": "空间解析几何", "x": 0, "y": 0, "width": 300, "height": 300},
                            {"id": "inner", "type": "group", "label": "求投影方程", "x": 50, "y": 50, "width": 180, "height": 180},
                            {"id": "placeholder", "type": "group", "label": "未命名组", "x": 80, "y": 80, "width": 100, "height": 100},
                            {"id": "n", "type": "text", "text": "消元", "x": 90, "y": 90, "width": 20, "height": 20},
                        ],
                        "edges": [],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            structure = RANKER.load_canvas_structure(path)
            assert structure is not None
            self.assertEqual(structure.node_to_groups["n"], ("空间解析几何", "求投影方程"))
            self.assertEqual(structure.node_to_group["n"], "求投影方程")

    def test_density_uses_all_physical_nodes_not_only_hits(self) -> None:
        broad = Path("broad.canvas")
        focused = Path("focused.canvas")
        units = [
            RANKER.EvidenceUnit(
                canvas=broad,
                group="目标",
                node_id="hit",
                fields={"group": "目标", "content": "目标", "locator": "", "edge": "", "canvas": "broad"},
            ),
            RANKER.EvidenceUnit(
                canvas=focused,
                group="目标",
                node_id="hit",
                fields={"group": "目标", "content": "目标", "locator": "", "edge": "", "canvas": "focused"},
            ),
        ]
        for i in range(9):
            units.append(
                RANKER.EvidenceUnit(
                    canvas=broad,
                    group="",
                    node_id=f"noise-{i}",
                    fields={"group": "", "content": f"无关内容{i}", "locator": "", "edge": "", "canvas": "broad"},
                )
            )
        fused = {
            units[0].key: 1.0,
            units[1].key: 1.0,
        }
        ranked = RANKER.aggregate_canvas("目标", units, fused)
        self.assertEqual(ranked[0].path, focused)
        lookup = {item.path: item for item in ranked}
        self.assertEqual(lookup[broad].unit_count, 10)
        self.assertEqual(lookup[focused].unit_count, 1)

    def test_deep_expansion_grows_for_crowded_cutoff(self) -> None:
        ranked = [
            RANKER.RankedCanvas(
                path=Path(f"{i}.canvas"),
                score=1.0 - i * 0.02,
                best_group="组",
                best_evidence="正文",
                evidence_count=2,
                unit_count=10,
            )
            for i in range(12)
        ]
        count, reason = RANKER.choose_deep_expand_count(ranked, 10, 100)
        self.assertEqual((count, reason), (50, "crowded_cutoff"))

    def test_adaptive_verification_uses_one_for_clear_lead_and_three_for_close_race(self) -> None:
        def item(score: float) -> object:
            return RANKER.RankedCanvas(
                path=Path(f"{score}.canvas"),
                score=score,
                best_group="组",
                best_evidence="正文",
                evidence_count=3,
                unit_count=10,
            )

        self.assertEqual(RANKER.choose_verification_count([item(1.0), item(0.7)], 3), (1, "clear_lead"))
        self.assertEqual(RANKER.choose_verification_count([item(1.0), item(0.98), item(0.97)], 3), (3, "close_race"))

    def test_obsidian_zero_membership_never_falls_back_to_python(self) -> None:
        exact = SimpleNamespace(stdout="", stderr="matched=0\n")
        with patch.object(RANKER, "run_checked", return_value=exact) as mocked:
            paths, count = RANKER.run_base_query(
                Path("."),
                Path("pool.base"),
                Path("vault"),
                "普通canvas",
                engine="obsidian",
            )
        self.assertEqual(paths, [])
        self.assertEqual(count, 0)
        self.assertEqual(mocked.call_count, 1)
        self.assertIn("--paths-only", mocked.call_args.args[0])

    def test_obsidian_paths_come_directly_from_native_engine(self) -> None:
        exact = SimpleNamespace(stdout="vault/A.canvas\n", stderr="matched=1\n")
        with patch.object(RANKER, "run_checked", return_value=exact) as mocked:
            paths, count = RANKER.run_base_query(
                Path("."),
                Path("pool.base"),
                Path("vault"),
                "普通canvas",
                engine="obsidian",
            )
        self.assertEqual(paths, ["vault/A.canvas"])
        self.assertEqual(count, 1)
        self.assertEqual(mocked.call_count, 1)


if __name__ == "__main__":
    unittest.main()
