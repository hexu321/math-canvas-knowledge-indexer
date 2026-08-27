#!/usr/bin/env python3
"""Rank Obsidian Canvas knowledge maps from a Base view without using tags.

Pipeline:
1. query_base.py defines the candidate pool.
2. Lightweight hierarchical retrieval scores Canvas -> Group -> Node evidence.
3. Top canvases are expanded through directly referenced Markdown blocks.
4. Lexical BM25F-style ranking and character n-gram ranking are fused with RRF.
5. Child evidence is aggregated back to parent Canvas with a specificity penalty.
6. Final 1-2 canvases can be verified with read_canvas_original_text.py.

The implementation intentionally uses only the Python standard library so it works in the
current Windows environment without downloading embedding models. The semantic branch can
later be replaced by BGE-M3 without changing the hierarchy or parent aggregation contract.
"""

from __future__ import annotations

import argparse
import csv
import importlib.util
import json
import math
import re
import subprocess
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Iterable


FIELD_WEIGHTS = {
    "group": 5.0,
    "content": 3.0,
    "locator": 3.5,
    "edge": 1.5,
    "canvas": 1.0,
}
FIELD_B = {
    "group": 0.2,
    "content": 0.75,
    "locator": 0.35,
    "edge": 0.4,
    "canvas": 0.2,
}
NGRAM_FIELD_WEIGHTS = {
    "group": 1.55,
    "content": 1.0,
    "locator": 1.25,
    "edge": 0.75,
    "canvas": 0.65,
}

WIKILINK_RE = re.compile(r"!?(?:\[\[)(.+?)(?:\]\])")
CJK_RE = re.compile(r"[\u4e00-\u9fff]+")
ASCII_RE = re.compile(r"[A-Za-z][A-Za-z0-9_+-]{1,}")
MIXED_RE = re.compile(r"[A-Za-z0-9]+[\u4e00-\u9fff]+|[\u4e00-\u9fff]+[A-Za-z0-9]+")
LATEX_COMMAND_RE = re.compile(r"\\[A-Za-z]+\*?")
BLOCK_ID_RE = re.compile(r"\^[A-Za-z0-9_-]+")


@dataclass
class EvidenceUnit:
    canvas: Path
    group: str
    node_id: str
    fields: dict[str, str]
    field_tokens: dict[str, list[str]] = field(default_factory=dict)

    @property
    def key(self) -> str:
        return f"{self.canvas.as_posix()}::{self.node_id}::{self.group}"


@dataclass
class CanvasStructure:
    path: Path
    groups: list[dict[str, Any]]
    nodes: list[dict[str, Any]]
    edges: list[dict[str, Any]]
    node_to_group: dict[str, str]


@dataclass
class RankedCanvas:
    path: Path
    score: float
    best_group: str
    best_evidence: str
    evidence_count: int
    unit_count: int


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Hierarchical Base -> Canvas knowledge retriever.")
    parser.add_argument("--query", required=True, help="Knowledge point, feature text, or Obsidian wikilink.")
    parser.add_argument(
        "--base",
        default="资料库/A4专题研究/B12考研数学/00_index/【考研】复习：今日复习.base",
        help="Path to the Base knowledge pool.",
    )
    parser.add_argument("--view", default="普通canvas", help="Base view name. Default: 普通canvas")
    parser.add_argument("--vault", default="资料库", help="Obsidian vault root. Default: 资料库")
    parser.add_argument("--top", type=int, default=5, help="Number of ranked canvases to print.")
    parser.add_argument(
        "--expand",
        type=int,
        default=10,
        help="How many coarse canvases receive direct referenced-block expansion.",
    )
    parser.add_argument(
        "--verify-final",
        type=int,
        default=2,
        help="Run full canvas-reader extraction for this many final canvases; 0 disables.",
    )
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")
    return parser.parse_args()


def run_checked(command: list[str], cwd: Path, timeout: int = 180) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        command,
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=timeout,
    )
    if result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip() or f"exit={result.returncode}"
        raise RuntimeError(f"command failed: {detail}")
    return result


def run_base_query(root: Path, base: Path, vault: Path, view: str) -> tuple[list[str], int]:
    """Must be the first retrieval action: establish exact candidate paths through query_base.py."""
    script = root / ".windsurf/skills/base-content-matcher/scripts/query_base.py"
    result = run_checked(
        [
            sys.executable,
            "-X",
            "utf8",
            str(script),
            "--base",
            str(base),
            "--vault",
            str(vault),
            "--view",
            view,
            "--engine",
            "python",
            "--include-path",
        ],
        cwd=root,
        timeout=180,
    )
    rows = list(csv.reader(result.stdout.splitlines(), delimiter="\t"))
    if not rows:
        raise RuntimeError("query_base.py returned no table")
    relative_paths = [row[0].strip() for row in rows[1:] if row and row[0].strip()]
    match = re.search(r"matched=(\d+)", result.stderr)
    count = int(match.group(1)) if match else len(relative_paths)
    return relative_paths, count


def resolve_canvas_paths(vault: Path, base_relative_paths: Iterable[str]) -> list[Path]:
    resolved: list[Path] = []
    seen: set[Path] = set()
    for raw in base_relative_paths:
        path = vault.joinpath(*PurePosixPath(raw).parts).resolve()
        if path.suffix.casefold() != ".canvas" or not path.is_file() or path in seen:
            continue
        seen.add(path)
        resolved.append(path)
    return resolved


def wikilink_alias(value: str) -> str:
    match = WIKILINK_RE.search(value)
    if not match:
        return value
    inner = match.group(1)
    if "|" in inner:
        return inner.rsplit("|", 1)[1].strip()
    target = inner.split("#", 1)[-1]
    return target.lstrip("^").strip() or inner.split("#", 1)[0].strip()


def expand_query_after_base(root: Path, raw_query: str) -> tuple[str, dict[str, Any] | None]:
    alias = wikilink_alias(raw_query)
    if "[[" not in raw_query or "]]" not in raw_query:
        return raw_query, None
    locator = root / ".windsurf/skills/obsidian-markdown/scripts/locate_obsidian_target.py"
    try:
        result = run_checked([sys.executable, "-X", "utf8", str(locator), raw_query], cwd=root, timeout=90)
        payload = json.loads(result.stdout)
    except (RuntimeError, json.JSONDecodeError):
        return alias, None
    if not payload.get("Found"):
        return alias, payload
    content = str(payload.get("TargetContent") or "")
    # Deliberately do not inject note tags/frontmatter: the retriever is content-structure based.
    expanded = "\n".join(part for part in (alias, content) if part.strip())
    return expanded, payload


def strip_markup(text: str) -> str:
    text = WIKILINK_RE.sub(lambda m: m.group(1).rsplit("|", 1)[-1], text)
    text = LATEX_COMMAND_RE.sub(" ", text)
    text = BLOCK_ID_RE.sub(" ", text)
    text = re.sub(r"[`*_#={}\[\]()<>&|$^~]+", " ", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip().casefold()


def tokenize(text: str) -> list[str]:
    value = strip_markup(text)
    tokens: list[str] = []
    for seq in CJK_RE.findall(value):
        if len(seq) == 1:
            tokens.append(seq)
            continue
        tokens.extend(seq[i : i + 2] for i in range(len(seq) - 1))
        if len(seq) >= 3:
            tokens.extend(seq[i : i + 3] for i in range(len(seq) - 2))
        if len(seq) <= 10:
            tokens.append(seq)
    tokens.extend(token.casefold() for token in MIXED_RE.findall(value))
    tokens.extend(token.casefold() for token in ASCII_RE.findall(value))
    return tokens


def compact_chars(text: str) -> str:
    value = strip_markup(text)
    return "".join(ch for ch in value if ch.isalnum() or "\u4e00" <= ch <= "\u9fff")


def char_ngrams(text: str, sizes: tuple[int, ...] = (2, 3)) -> set[str]:
    compact = compact_chars(text)
    grams: set[str] = set()
    for n in sizes:
        if len(compact) < n:
            continue
        grams.update(compact[i : i + n] for i in range(len(compact) - n + 1))
    return grams


def coverage(query: str, document: str) -> float:
    q = char_ngrams(query)
    d = char_ngrams(document)
    if not q or not d:
        return 0.0
    return len(q & d) / len(q)


def document_coverage(document: str, query: str) -> float:
    """How much of a short label/group is represented in the query."""
    d = char_ngrams(document)
    q = char_ngrams(query)
    if not d or not q:
        return 0.0
    return len(d & q) / len(d)


def load_canvas_structure(path: Path) -> CanvasStructure | None:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return None
    nodes = payload.get("nodes", [])
    edges = payload.get("edges", [])
    if not isinstance(nodes, list):
        return None
    if not isinstance(edges, list):
        edges = []
    groups = [node for node in nodes if isinstance(node, dict) and node.get("type") == "group"]
    ordinary = [node for node in nodes if isinstance(node, dict) and node.get("type") != "group"]
    node_to_group: dict[str, str] = {}
    for node in ordinary:
        node_id = str(node.get("id", ""))
        try:
            cx = float(node.get("x", 0)) + float(node.get("width", 0)) / 2
            cy = float(node.get("y", 0)) + float(node.get("height", 0)) / 2
        except (TypeError, ValueError):
            continue
        enclosing: list[tuple[float, str]] = []
        for group in groups:
            try:
                gx, gy = float(group.get("x", 0)), float(group.get("y", 0))
                gw, gh = float(group.get("width", 0)), float(group.get("height", 0))
            except (TypeError, ValueError):
                continue
            if gx <= cx <= gx + gw and gy <= cy <= gy + gh:
                label = str(group.get("label") or "").strip()
                enclosing.append((max(1.0, gw * gh), label))
        if enclosing:
            enclosing.sort(key=lambda item: item[0])
            node_to_group[node_id] = enclosing[0][1]
    return CanvasStructure(path=path, groups=groups, nodes=ordinary, edges=edges, node_to_group=node_to_group)


def file_locator_text(node: dict[str, Any]) -> str:
    raw = str(node.get("file") or "")
    if not raw:
        return ""
    path = PurePosixPath(raw)
    # A parent Canvas referencing a child Canvas is navigation, not evidence ownership.
    # Let the child Canvas compete on its own content instead of lending its full title to the parent.
    if path.suffix.casefold() == ".canvas":
        return ""
    stem = path.stem
    subpath = str(node.get("subpath") or "")
    return " ".join(part for part in (stem, subpath) if part)


def structure_units(structure: CanvasStructure) -> list[EvidenceUnit]:
    edge_labels: dict[str, list[str]] = defaultdict(list)
    for edge in structure.edges:
        if not isinstance(edge, dict):
            continue
        label = str(edge.get("label") or "").strip()
        if not label:
            continue
        for key in ("fromNode", "toNode"):
            node_id = str(edge.get(key) or "")
            if node_id:
                edge_labels[node_id].append(label)

    units: list[EvidenceUnit] = []
    for group in structure.groups:
        label = str(group.get("label") or "").strip()
        if label:
            units.append(
                EvidenceUnit(
                    canvas=structure.path,
                    group=label,
                    node_id=f"group:{group.get('id', '')}",
                    fields={"group": label, "content": "", "locator": "", "edge": "", "canvas": structure.path.stem},
                )
            )
    for node in structure.nodes:
        node_id = str(node.get("id") or "")
        group = structure.node_to_group.get(node_id, "")
        content = str(node.get("text") or node.get("label") or "")
        locator = file_locator_text(node)
        edge = " ".join(edge_labels.get(node_id, []))
        if not any((group, content, locator, edge)):
            continue
        units.append(
            EvidenceUnit(
                canvas=structure.path,
                group=group,
                node_id=node_id,
                fields={"group": group, "content": content, "locator": locator, "edge": edge, "canvas": structure.path.stem},
            )
        )
    return units


def prepare_tokens(units: list[EvidenceUnit]) -> None:
    for unit in units:
        unit.field_tokens = {name: tokenize(value) for name, value in unit.fields.items()}


def bm25f_scores(query: str, units: list[EvidenceUnit]) -> dict[str, float]:
    if not units:
        return {}
    prepare_tokens(units)
    query_terms = tokenize(query)
    if not query_terms:
        return {unit.key: 0.0 for unit in units}
    qtf = Counter(query_terms)
    avg_len: dict[str, float] = {}
    for field_name in FIELD_WEIGHTS:
        avg_len[field_name] = sum(len(unit.field_tokens.get(field_name, [])) for unit in units) / max(1, len(units))
        if avg_len[field_name] <= 0:
            avg_len[field_name] = 1.0

    doc_presence: dict[str, int] = defaultdict(int)
    for unit in units:
        present: set[str] = set()
        for tokens in unit.field_tokens.values():
            present.update(tokens)
        for term in qtf:
            if term in present:
                doc_presence[term] += 1

    n_docs = len(units)
    k1 = 1.2
    scores: dict[str, float] = {}
    for unit in units:
        score = 0.0
        counters = {name: Counter(tokens) for name, tokens in unit.field_tokens.items()}
        for term, query_count in qtf.items():
            df = doc_presence.get(term, 0)
            idf = math.log(1.0 + (n_docs - df + 0.5) / (df + 0.5))
            weighted_tf = 0.0
            for field_name, weight in FIELD_WEIGHTS.items():
                tf = counters.get(field_name, Counter()).get(term, 0)
                if not tf:
                    continue
                length = len(unit.field_tokens.get(field_name, []))
                b = FIELD_B[field_name]
                norm = (1.0 - b) + b * (length / avg_len[field_name])
                weighted_tf += weight * tf / max(norm, 0.2)
            if weighted_tf > 0:
                score += idf * ((k1 + 1.0) * weighted_tf / (k1 + weighted_tf)) * (1.0 + math.log1p(query_count) * 0.1)
        scores[unit.key] = score
    return scores


def ngram_scores(query: str, units: list[EvidenceUnit]) -> dict[str, float]:
    scores: dict[str, float] = {}
    for unit in units:
        best = 0.0
        for field_name, value in unit.fields.items():
            if not value:
                continue
            score = coverage(query, value) * NGRAM_FIELD_WEIGHTS.get(field_name, 1.0)
            if field_name in {"group", "locator"}:
                score += 0.35 * document_coverage(value, query) * NGRAM_FIELD_WEIGHTS.get(field_name, 1.0)
            best = max(best, score)
        scores[unit.key] = best
    return scores


def rank_map(scores: dict[str, float]) -> dict[str, int]:
    ordered = sorted(scores.items(), key=lambda item: (-item[1], item[0]))
    return {key: index + 1 for index, (key, _) in enumerate(ordered)}


def rrf_fuse(score_maps: list[dict[str, float]], k: int = 60) -> dict[str, float]:
    ranks = [rank_map(scores) for scores in score_maps]
    keys = set().union(*(rank.keys() for rank in ranks))
    fused: dict[str, float] = {}
    for key in keys:
        fused[key] = sum(1.0 / (k + rank[key]) for rank in ranks if key in rank)
    return fused


def best_snippet(unit: EvidenceUnit, query: str, max_chars: int = 220) -> str:
    choices = [unit.fields.get("group", ""), unit.fields.get("content", ""), unit.fields.get("locator", ""), unit.fields.get("edge", "")]
    choices = [choice.strip() for choice in choices if choice and choice.strip()]
    if not choices:
        return ""
    choices.sort(key=lambda value: (coverage(query, value) + 0.5 * document_coverage(value, query), -len(value)), reverse=True)
    value = re.sub(r"\s+", " ", choices[0]).strip()
    return value[:max_chars] + ("…" if len(value) > max_chars else "")


def leaf_title_specificity(query: str, canvas_name: str) -> float:
    parts = [part.strip() for part in re.split(r"[：:]", canvas_name) if part.strip()]
    leaf = parts[-1] if parts else canvas_name
    leaf = re.sub(r"_v\d+$", "", leaf, flags=re.IGNORECASE).strip("。 .")
    compact = compact_chars(leaf)
    if not compact:
        return 0.0
    length_factor = min(1.0, len(compact) / 10.0)
    return document_coverage(leaf, query) * length_factor


def knowledge_role_prior(query: str, canvas_name: str) -> float:
    """Small corpus-structure prior for a knowledge-point lookup, never a hard filter.

    The vault convention uses “联系” for reusable knowledge maps and “题目/真题/结构题目”
    for exercise collections. When the user explicitly asks for a problem collection, the prior
    is disabled. This uses naming roles, not tags or any individual Canvas whitelist.
    """
    q = strip_markup(query)
    if any(marker in q for marker in ("找题", "题目集合", "真题", "练习题")):
        return 0.0
    name = canvas_name
    prior = 0.0
    if "联系" in name:
        prior += 0.07
    if "what" in name.casefold():
        prior += 0.03
    if any(marker in name for marker in ("结构题目", "记录题目", "题目：", "真题", "题目:")):
        prior -= 0.07
    elif "结构" in name:
        prior -= 0.015
    return prior


def aggregate_canvas(query: str, units: list[EvidenceUnit], fused: dict[str, float]) -> list[RankedCanvas]:
    if not units:
        return []
    by_canvas: dict[Path, list[tuple[EvidenceUnit, float]]] = defaultdict(list)
    unit_lookup = {unit.key: unit for unit in units}
    max_fused = max(fused.values(), default=1.0) or 1.0
    for key, raw_score in fused.items():
        unit = unit_lookup.get(key)
        if unit is None:
            continue
        by_canvas[unit.canvas].append((unit, raw_score / max_fused))

    ranked: list[RankedCanvas] = []
    for canvas, entries in by_canvas.items():
        entries.sort(key=lambda pair: pair[1], reverse=True)
        top_scores = [score for _, score in entries[:3]]
        while len(top_scores) < 3:
            top_scores.append(0.0)
        relevance = 0.65 * top_scores[0] + 0.22 * top_scores[1] + 0.13 * top_scores[2]
        high_count = sum(1 for _, score in entries if score >= max(0.35, top_scores[0] * 0.62))
        # Parent specificity: when the same child note is reused by several canvases, prefer the
        # parent where relevant evidence occupies a larger fraction of the knowledge map. This is
        # generic and avoids broad umbrella canvases winning merely because they contain everything.
        evidence_ratio = high_count / max(1, len(entries))
        density = math.sqrt(evidence_ratio)
        group_specificity = max((document_coverage(unit.group, query) for unit, _ in entries if unit.group), default=0.0)
        canvas_title_match = document_coverage(canvas.stem, query)
        leaf_specificity = leaf_title_specificity(query, canvas.stem)
        scope_penalty = 0.03 * math.log1p(len(entries))
        role_prior = knowledge_role_prior(query, canvas.stem)
        score = relevance + 0.16 * density + 0.14 * group_specificity + 0.03 * canvas_title_match + 0.10 * leaf_specificity + role_prior - scope_penalty
        best_unit = entries[0][0]
        ranked.append(
            RankedCanvas(
                path=canvas,
                score=score,
                best_group=best_unit.group,
                best_evidence=best_snippet(best_unit, query),
                evidence_count=high_count,
                unit_count=len(entries),
            )
        )
    ranked.sort(key=lambda item: (-item.score, item.path.as_posix()))
    return ranked


def load_canvas_reader_module(root: Path):
    script = root / ".windsurf/skills/canvas-reader/scripts/read_canvas_original_text.py"
    spec = importlib.util.spec_from_file_location("canvas_reader_runtime", script)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load canvas reader: {script}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def direct_expand_units(root: Path, vault: Path, structures: dict[Path, CanvasStructure], paths: list[Path]) -> list[EvidenceUnit]:
    """Cheap rerank expansion: direct-path source blocks only; final verification still uses the full reader script."""
    reader = load_canvas_reader_module(root)
    units: list[EvidenceUnit] = []
    for path in paths:
        structure = structures.get(path)
        if structure is None:
            continue
        # Preserve raw text/group evidence during reranking.
        units.extend(structure_units(structure))
        for node in structure.nodes:
            if node.get("type") != "file":
                continue
            raw_file = str(node.get("file") or "")
            if not raw_file:
                continue
            direct = vault.joinpath(*PurePosixPath(raw_file).parts)
            if not direct.is_file() or direct.suffix.casefold() != ".md":
                continue
            subpath = str(node.get("subpath")) if node.get("subpath") is not None else None
            try:
                extracted = reader.extract_from_file(direct, subpath)
            except (OSError, UnicodeDecodeError):
                extracted = None
            if extracted is None:
                continue
            extracted_text, _ = extracted
            node_id = str(node.get("id") or "")
            group = structure.node_to_group.get(node_id, "")
            units.append(
                EvidenceUnit(
                    canvas=path,
                    group=group,
                    node_id=f"deep:{node_id}",
                    fields={
                        "group": group,
                        "content": extracted_text,
                        "locator": file_locator_text(node),
                        "edge": "",
                        "canvas": path.stem,
                    },
                )
            )
    return units


def merge_parent_rankings(coarse: list[RankedCanvas], deep: list[RankedCanvas]) -> list[RankedCanvas]:
    coarse_rank = {item.path: index + 1 for index, item in enumerate(coarse)}
    deep_rank = {item.path: index + 1 for index, item in enumerate(deep)}
    coarse_lookup = {item.path: item for item in coarse}
    deep_lookup = {item.path: item for item in deep}
    all_paths = set(coarse_rank) | set(deep_rank)
    coarse_max = max((item.score for item in coarse), default=1.0) or 1.0
    deep_max = max((item.score for item in deep), default=1.0) or 1.0
    max_rank_fusion = (0.8 + 1.4) / 21.0
    merged: list[RankedCanvas] = []
    for path in all_paths:
        rank_fusion = 0.0
        if path in coarse_rank:
            rank_fusion += 0.8 / (20 + coarse_rank[path])
        if path in deep_rank:
            rank_fusion += 1.4 / (20 + deep_rank[path])
        coarse_strength = coarse_lookup[path].score / coarse_max if path in coarse_lookup else 0.0
        deep_strength = deep_lookup[path].score / deep_max if path in deep_lookup else 0.0
        # Keep RRF's scale robustness, but preserve score magnitude from the deep evidence pass.
        # Pure rank-only fusion can overvalue a broad canvas that barely beats a specific one.
        score = 0.25 * coarse_strength + 0.65 * deep_strength + 0.10 * (rank_fusion / max_rank_fusion)
        source = deep_lookup.get(path) or coarse_lookup[path]
        merged.append(
            RankedCanvas(
                path=path,
                score=score,
                best_group=source.best_group,
                best_evidence=source.best_evidence,
                evidence_count=source.evidence_count,
                unit_count=source.unit_count,
            )
        )
    merged.sort(key=lambda item: (-item.score, item.path.as_posix()))
    return merged


def verify_final_canvases(root: Path, vault: Path, ranked: list[RankedCanvas], count: int) -> dict[str, dict[str, int]]:
    script = root / ".windsurf/skills/canvas-reader/scripts/read_canvas_original_text.py"
    verification: dict[str, dict[str, int]] = {}
    for item in ranked[: max(0, count)]:
        result = run_checked(
            [
                sys.executable,
                "-X",
                "utf8",
                str(script),
                "--workspace-root",
                str(vault),
                "--canvas",
                str(item.path),
                "--indent",
                "0",
            ],
            cwd=root,
            timeout=240,
        )
        try:
            payload = json.loads(result.stdout)
        except json.JSONDecodeError:
            payload = []
        counts = Counter(str(row.get("status", "unknown")) for row in payload if isinstance(row, dict))
        verification[str(item.path)] = dict(counts)
    return verification


def render_json(
    base_count: int,
    candidate_paths: list[Path],
    query: str,
    query_target: dict[str, Any] | None,
    ranked: list[RankedCanvas],
    verification: dict[str, dict[str, int]],
    top: int,
) -> str:
    payload = {
        "base_match_count": base_count,
        "resolved_canvas_count": len(candidate_paths),
        "expanded_query": query,
        "query_target": query_target,
        "results": [
            {
                "rank": index + 1,
                "canvas": item.path.stem,
                "path": str(item.path),
                "score": round(item.score, 8),
                "best_group": item.best_group,
                "best_evidence": item.best_evidence,
                "high_evidence_count": item.evidence_count,
                "unit_count": item.unit_count,
                "verification": verification.get(str(item.path)),
            }
            for index, item in enumerate(ranked[:top])
        ],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)


def main() -> int:
    args = parse_args()
    root = Path.cwd().resolve()
    base = (root / args.base).resolve() if not Path(args.base).is_absolute() else Path(args.base).resolve()
    vault = (root / args.vault).resolve() if not Path(args.vault).is_absolute() else Path(args.vault).resolve()

    # Contract: Base query happens before target expansion or any Canvas content ranking.
    base_relative_paths, base_count = run_base_query(root, base, vault, args.view)
    candidate_paths = resolve_canvas_paths(vault, base_relative_paths)
    if not candidate_paths:
        raise RuntimeError("Base returned candidates, but no matching Canvas files were resolved")

    expanded_query, target_payload = expand_query_after_base(root, args.query)

    structures: dict[Path, CanvasStructure] = {}
    coarse_units: list[EvidenceUnit] = []
    for path in candidate_paths:
        structure = load_canvas_structure(path)
        if structure is None:
            continue
        structures[path] = structure
        coarse_units.extend(structure_units(structure))

    coarse_fused = rrf_fuse([bm25f_scores(expanded_query, coarse_units), ngram_scores(expanded_query, coarse_units)])
    coarse_ranked = aggregate_canvas(expanded_query, coarse_units, coarse_fused)

    expand_paths = [item.path for item in coarse_ranked[: max(1, args.expand)]]
    deep_units = direct_expand_units(root, vault, structures, expand_paths)
    deep_fused = rrf_fuse([bm25f_scores(expanded_query, deep_units), ngram_scores(expanded_query, deep_units)])
    deep_ranked = aggregate_canvas(expanded_query, deep_units, deep_fused)
    ranked = merge_parent_rankings(coarse_ranked, deep_ranked)

    verification = verify_final_canvases(root, vault, ranked, min(args.verify_final, args.top)) if args.verify_final else {}

    if args.json:
        print(render_json(base_count, candidate_paths, expanded_query, target_payload, ranked, verification, args.top))
    else:
        print(f"base_matched={base_count}\tresolved_canvas={len(candidate_paths)}")
        for index, item in enumerate(ranked[: args.top], start=1):
            print(
                f"{index}. {item.path.stem}\n"
                f"   group={item.best_group or '-'}\n"
                f"   evidence={item.best_evidence or '-'}\n"
                f"   score={item.score:.8f}\n"
                f"   path={item.path}"
            )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(2)
