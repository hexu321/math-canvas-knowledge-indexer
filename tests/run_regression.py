#!/usr/bin/env python3
from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path


def load_ranker(root: Path):
    path = root / ".windsurf/skills/math-canvas-knowledge-indexer/scripts/rank_canvas_candidates.py"
    spec = importlib.util.spec_from_file_location("math_canvas_ranker_test", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load ranker: {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Regression test for hierarchical Canvas retrieval.")
    parser.add_argument("--cases", default=".windsurf/skills/math-canvas-knowledge-indexer/tests/regression_cases.json")
    parser.add_argument("--expand", type=int, default=10)
    parser.add_argument("--verify", action="store_true", help="Run full canvas-reader verification on the top result of every case.")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    root = Path.cwd().resolve()
    ranker = load_ranker(root)
    cases = json.loads((root / args.cases).read_text(encoding="utf-8"))

    base = root / "资料库/A4专题研究/B12考研数学/00_index/【考研】复习：今日复习.base"
    vault = root / "资料库"

    # Same production contract: Base query is always first and defines exact Canvas paths.
    base_relative_paths, base_count = ranker.run_base_query(root, base, vault, "普通canvas")
    candidate_paths = ranker.resolve_canvas_paths(vault, base_relative_paths)

    structures = {}
    coarse_units = []
    for path in candidate_paths:
        structure = ranker.load_canvas_structure(path)
        if structure is None:
            continue
        structures[path] = structure
        coarse_units.extend(ranker.structure_units(structure))

    passed = 0
    reciprocal_rank_sum = 0.0
    rows = []

    for case in cases:
        query, _ = ranker.expand_query_after_base(root, case["query"])
        coarse_fused = ranker.rrf_fuse([
            ranker.bm25f_scores(query, coarse_units),
            ranker.ngram_scores(query, coarse_units),
        ])
        coarse_ranked = ranker.aggregate_canvas(query, coarse_units, coarse_fused)
        expand_paths = [item.path for item in coarse_ranked[: max(1, args.expand)]]
        deep_units = ranker.direct_expand_units(root, vault, structures, expand_paths)
        deep_fused = ranker.rrf_fuse([
            ranker.bm25f_scores(query, deep_units),
            ranker.ngram_scores(query, deep_units),
        ])
        deep_ranked = ranker.aggregate_canvas(query, deep_units, deep_fused)
        ranked = ranker.merge_parent_rankings(coarse_ranked, deep_ranked)

        expected = set(case["expected"])
        hit_rank = None
        for index, item in enumerate(ranked, start=1):
            if item.path.stem in expected:
                hit_rank = index
                break
        ok = hit_rank is not None and hit_rank <= int(case["max_rank"])
        if ok:
            passed += 1
        if hit_rank:
            reciprocal_rank_sum += 1.0 / hit_rank

        verification = None
        if args.verify and ranked:
            verification = ranker.verify_final_canvases(root, vault, ranked, 1).get(str(ranked[0].path))

        top3 = [item.path.stem for item in ranked[:3]]
        rows.append({
            "name": case["name"],
            "ok": ok,
            "expected_rank": hit_rank,
            "max_rank": case["max_rank"],
            "top3": top3,
            "verification": verification,
        })

    total = len(cases)
    summary = {
        "base_match_count": base_count,
        "resolved_canvas_count": len(candidate_paths),
        "passed": passed,
        "total": total,
        "pass_rate": round(passed / total, 4) if total else 0.0,
        "mrr": round(reciprocal_rank_sum / total, 4) if total else 0.0,
        "cases": rows,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
