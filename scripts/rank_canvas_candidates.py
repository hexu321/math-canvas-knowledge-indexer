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
    # Canvas title is scored once at parent aggregation. It must not make every
    # child node look relevant merely because the parent filename matches.
    "canvas": 0.0,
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
    "canvas": 0.0,
}

# Small domain aliases improve recall without requiring a heavyweight embedding backend.
# Keep groups narrow: an alias group should describe the same exam-math concept or operation.
MATH_ALIAS_GROUPS = (
    ("多元函数微分学", "多元微分学", "多元函数微分"),
    ("拉格朗日乘数法", "条件极值", "拉格朗日方程"),
    ("方程求解", "方程计算", "解方程", "方程组求解", "消元", "作差"),
    ("二阶偏导", "二阶偏导数", "二阶偏微分"),
    ("伴随矩阵", "A*", "adjugate"),
    ("正交相似对角化", "实对称矩阵对角化", "正交对角化"),
    ("收敛域", "收敛区间", "收敛半径"),
    ("二维正态分布", "二元正态分布"),
    ("边缘密度", "边缘概率密度", "边缘分布密度"),
    ("分部积分", "分布积分"),
)
# Known vocabulary variants that actually occur in this corpus. These are retrieval-only
# expansions and always keep the user's original context instead of becoming standalone terms.
MATH_CORPUS_ALIASES = {
    "分部积分": ("分布积分",),
}

# Natural-language requests often append intent wrappers that describe what the user wants
# from the assistant rather than the mathematical concept itself. Keep the raw wording as
# context, but score the semantic core more strongly so phrases such as “解题方法和思路”
# do not drag retrieval toward unrelated canvases named “解题方法”.
QUERY_INTENT_SUFFIXES = (
    "解题方法和思路",
    "解题方法与思路",
    "解题方法",
    "解题思路",
    "方法和思路",
    "方法与思路",
)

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
    field_counters: dict[str, Counter] = field(default_factory=dict)
    field_ngrams: dict[str, set[str]] = field(default_factory=dict)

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
    node_to_groups: dict[str, tuple[str, ...]]


@dataclass
class RankedCanvas:
    path: Path
    score: float
    best_group: str
    best_evidence: str
    evidence_count: int
    unit_count: int


@dataclass(frozen=True)
class QueryVariant:
    text: str
    weight: float
    source: str


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Hierarchical Base -> Canvas knowledge retriever.")
    parser.add_argument("--query", required=True, help="Knowledge point, feature text, or Obsidian wikilink.")
    parser.add_argument(
        "--expand",
        action="append",
        default=[],
        help="Optional high-value query expansion; may be repeated. Original query keeps the highest weight.",
    )
    parser.add_argument(
        "--base",
        default="资料库/A4专题研究/B12考研数学/00_index/【考研】复习：今日复习.base",
        help="Path to the Base knowledge pool.",
    )
    parser.add_argument("--view", default="普通canvas", help="Base view name. Default: 普通canvas")
    parser.add_argument("--vault", default="资料库", help="Obsidian vault root. Default: 资料库")
    parser.add_argument("--domain", choices=("math", "circuit"), default="math",
                        help="Control subject-specific query aliases; default preserves math behavior.")
    parser.add_argument(
        "--base-engine",
        choices=("python", "obsidian"),
        default="python",
        help=(
            "Base membership engine. python preserves the knowledge-indexer's existing offline behavior; "
            "obsidian requires exact live Obsidian Base membership and never falls back to Python membership."
        ),
    )
    parser.add_argument("--top", type=int, default=5, help="Number of ranked canvases to print.")
    parser.add_argument(
        "--min-canvas-colons",
        type=int,
        default=0,
        help="Minimum number of full-width Chinese colons (：) in a Canvas filename; 0 disables the filter.",
    )
    parser.add_argument(
        "--expand-canvases",
        type=int,
        default=10,
        help="How many coarse canvases receive direct referenced-block expansion.",
    )
    parser.add_argument(
        "--verify-final",
        type=int,
        default=3,
        help="Maximum final canvases eligible for adaptive full verification; 0 disables.",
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


def _tsv_rows(value: str) -> tuple[list[str], list[list[str]]]:
    rows = list(csv.reader(value.splitlines(), delimiter="\t"))
    if not rows:
        raise RuntimeError("query_base.py returned no table")
    return rows[0], rows[1:]


def _column_index(header: list[str], names: tuple[str, ...]) -> int | None:
    normalized = {value.strip().casefold(): index for index, value in enumerate(header)}
    for name in names:
        index = normalized.get(name.casefold())
        if index is not None:
            return index
    return None


def run_base_query(
    root: Path,
    base: Path,
    vault: Path,
    view: str,
    engine: str = "python",
) -> tuple[list[str], int]:
    """Establish Base membership before any Canvas ranking.

    With engine=obsidian, both membership and file paths come directly from
    Obsidian's live Base engine via native format=paths. No Python membership fallback is allowed.
    """
    script = root / ".windsurf/skills/base-content-matcher/scripts/query_base.py"
    if engine == "python":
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
        header, rows = _tsv_rows(result.stdout)
        path_index = _column_index(header, ("路径", "file.path", "path"))
        if path_index is None:
            raise RuntimeError("Python Base output lacks file.path")
        relative_paths = [
            row[path_index].strip()
            for row in rows
            if path_index < len(row) and row[path_index].strip()
        ]
        match = re.search(r"matched=(\d+)", result.stderr)
        count = int(match.group(1)) if match else len(relative_paths)
        return relative_paths, count

    exact = run_checked(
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
            "obsidian",
            "--paths-only",
        ],
        cwd=root,
        timeout=180,
    )
    paths = [line.strip() for line in exact.stdout.splitlines() if line.strip()]
    match = re.search(r"matched=(\d+)", exact.stderr)
    count = int(match.group(1)) if match else len(paths)
    if count != len(paths):
        raise RuntimeError(
            f"Obsidian paths count mismatch: matched={count}, emitted={len(paths)}"
        )
    return paths, count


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


def semantic_core_query(value: str) -> str:
    """Remove trailing assistant-intent wording without changing the math concept."""
    core = re.sub(r"\s+", " ", value).strip()
    changed = True
    while changed and core:
        changed = False
        for suffix in QUERY_INTENT_SUFFIXES:
            pattern = rf"(?:[，,。；;：:\s]+|^){re.escape(suffix)}$"
            trimmed = re.sub(pattern, "", core).strip(" ，,。；;：:")
            if trimmed != core:
                core = trimmed
                changed = True
                break
    return core or value.strip()


def build_query_variants(primary: str, explicit_expands: Iterable[str] = (), *, domain: str = "math") -> list[QueryVariant]:
    variants: list[QueryVariant] = []
    seen: set[str] = set()

    def add(text: str, weight: float, source: str) -> None:
        cleaned = re.sub(r"\s+", " ", text).strip()
        key = strip_markup(cleaned)
        if not key or key in seen:
            return
        seen.add(key)
        variants.append(QueryVariant(cleaned, weight, source))

    core = semantic_core_query(primary)
    if strip_markup(core) != strip_markup(primary):
        add(core, 1.0, "primary_core")
        add(primary, 0.58, "raw_context")
    else:
        add(primary, 1.0, "primary")
    for value in explicit_expands:
        add(value, 0.78, "explicit")

    # The circuit entrypoint supplies its own narrow domain vocabulary. Keep the
    # math-only aliases and mathematical relationship expansions out of that pool.
    if domain == "circuit":
        return variants

    core_compact = re.sub(r"\s+", "", strip_markup(core))
    if (
        "投影" in core_compact
        and ("直线" in core_compact or "曲线" in core_compact)
        and ("平面" in core_compact or "坐标面" in core_compact)
    ):
        add("空间曲线投影 坐标面投影 投影方程 消元", 0.72, "math_relation")
    if "隐函数" in core_compact and ("二阶偏导" in core_compact or "二阶偏导数" in core_compact):
        add("隐函数 二阶偏导数 链式求导 一阶偏导", 0.72, "math_relation")

    seeds = list(variants)
    for seed in seeds:
        compact = re.sub(r"\s+", "", strip_markup(seed.text))
        canonical_terms: list[str] = []
        for group in MATH_ALIAS_GROUPS:
            canonical = group[0]
            normalized_group = [re.sub(r"\s+", "", alias.casefold()) for alias in group]
            if not any(alias in compact for alias in normalized_group):
                continue
            if normalized_group[0] not in compact:
                canonical_terms.append(canonical)
        if canonical_terms:
            weight = 0.62 if seed.source in {"primary", "primary_core"} else 0.52
            add(f"{seed.text} {' '.join(canonical_terms)}", weight, "math_canonical")

        for canonical, aliases in MATH_CORPUS_ALIASES.items():
            canonical_key = re.sub(r"\s+", "", canonical.casefold())
            if canonical_key not in compact:
                continue
            for alias in aliases:
                alias_key = re.sub(r"\s+", "", alias.casefold())
                if alias_key not in compact:
                    add(f"{seed.text} {alias}", 0.45, "corpus_alias")
    return variants


def is_router_canvas(path: Path) -> bool:
    return any(part.casefold() == "00_index" for part in path.parts)


def router_query_hints(query: str, units: Iterable[EvidenceUnit], limit: int = 3) -> list[QueryVariant]:
    scored: list[tuple[float, str]] = []
    seen: set[str] = set()
    for unit in units:
        label = unit.fields.get("group", "").strip()
        if not label or label in seen:
            continue
        seen.add(label)
        score = 0.7 * coverage(query, label) + 0.3 * document_coverage(label, query)
        if score >= 0.3:
            scored.append((score, label))
    scored.sort(key=lambda item: (-item[0], len(item[1]), item[1]))
    return [QueryVariant(label, 0.34, "router") for _, label in scored[:limit]]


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
    node_to_groups: dict[str, tuple[str, ...]] = {}
    for node in ordinary:
        node_id = str(node.get("id", ""))
        try:
            nx = float(node.get("x", 0))
            ny = float(node.get("y", 0))
            nw = float(node.get("width", 0))
            nh = float(node.get("height", 0))
        except (TypeError, ValueError):
            continue
        node_left, node_top = nx, ny
        node_right, node_bottom = nx + nw, ny + nh
        enclosing: list[tuple[float, str, str]] = []
        for group in groups:
            try:
                gx, gy = float(group.get("x", 0)), float(group.get("y", 0))
                gw, gh = float(group.get("width", 0)), float(group.get("height", 0))
            except (TypeError, ValueError):
                continue
            group_right, group_bottom = gx + gw, gy + gh
            # Match canvas-reader semantics: a node belongs to a Group only when its full
            # rectangle is contained, not merely when the node centre happens to be inside.
            if gx <= node_left and gy <= node_top and node_right <= group_right and node_bottom <= group_bottom:
                label = str(group.get("label") or "").strip()
                group_id = str(group.get("id") or "")
                enclosing.append((max(1.0, gw * gh), label, group_id))
        if enclosing:
            # Largest enclosing rectangle is the outermost Group; smallest is innermost.
            enclosing.sort(key=lambda item: item[0], reverse=True)
            meaningful_labels = tuple(
                label
                for _, label, _ in enclosing
                if label and label.casefold() not in {"未命名组", "未命名group", "未命名 group", "未命名"}
            )
            if meaningful_labels:
                node_to_groups[node_id] = meaningful_labels
                # Preserve the old single-group contract with the innermost meaningful label.
                # An unlabeled inner frame must not erase a useful labeled parent.
                node_to_group[node_id] = meaningful_labels[-1]
    return CanvasStructure(
        path=path,
        groups=groups,
        nodes=ordinary,
        edges=edges,
        node_to_group=node_to_group,
        node_to_groups=node_to_groups,
    )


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


def router_structure_units(structure: CanvasStructure) -> list[EvidenceUnit]:
    """Expose only Router labels; never treat Router Canvas bodies as answer evidence."""
    units: list[EvidenceUnit] = []
    for group in structure.groups:
        label = str(group.get("label") or "").strip()
        if not label:
            continue
        units.append(
            EvidenceUnit(
                canvas=structure.path,
                group=label,
                node_id=f"router-group:{group.get('id', '')}",
                fields={"group": label, "content": "", "locator": "", "edge": "", "canvas": ""},
            )
        )
    return units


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
    for node in structure.nodes:
        # Child-Canvas file nodes are navigation, not knowledge evidence. Their surrounding
        # Group labels should route toward the child rather than make the umbrella parent win.
        if node.get("type") == "file":
            raw_file = str(node.get("file") or "")
            if PurePosixPath(raw_file).suffix.casefold() == ".canvas":
                continue
        node_id = str(node.get("id") or "")
        group_path = structure.node_to_groups.get(node_id, ())
        group = " > ".join(group_path) if group_path else structure.node_to_group.get(node_id, "")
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
        if not unit.field_tokens:
            unit.field_tokens = {name: tokenize(value) for name, value in unit.fields.items()}
        if not unit.field_counters:
            unit.field_counters = {name: Counter(tokens) for name, tokens in unit.field_tokens.items()}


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
        for field_name, tokens in unit.field_tokens.items():
            if FIELD_WEIGHTS.get(field_name, 0.0) <= 0:
                continue
            present.update(tokens)
        for term in qtf:
            if term in present:
                doc_presence[term] += 1

    n_docs = len(units)
    k1 = 1.2
    scores: dict[str, float] = {}
    for unit in units:
        score = 0.0
        counters = unit.field_counters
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
    query_grams = char_ngrams(query)
    scores: dict[str, float] = {}
    if not query_grams:
        return {unit.key: 0.0 for unit in units}
    for unit in units:
        best = 0.0
        for field_name, value in unit.fields.items():
            if not value:
                continue
            doc_grams = unit.field_ngrams.get(field_name)
            if doc_grams is None:
                doc_grams = char_ngrams(value)
                unit.field_ngrams[field_name] = doc_grams
            if not doc_grams:
                continue
            overlap = len(query_grams & doc_grams)
            weight = NGRAM_FIELD_WEIGHTS.get(field_name, 1.0)
            if weight <= 0:
                continue
            score = (overlap / len(query_grams)) * weight
            if field_name in {"group", "locator"}:
                score += 0.35 * (overlap / len(doc_grams)) * weight
            best = max(best, score)
        scores[unit.key] = best
    return scores


def variant_score_map(
    scorer,
    variants: Iterable[QueryVariant],
    units: list[EvidenceUnit],
) -> dict[str, float]:
    """Combine normalized per-variant scores while preserving primary-query priority."""
    combined: dict[str, float] = defaultdict(float)
    for variant in variants:
        raw = scorer(variant.text, units)
        positive = {key: score for key, score in raw.items() if score > 0}
        peak = max(positive.values(), default=0.0)
        if peak <= 0:
            continue
        for key, score in positive.items():
            combined[key] += variant.weight * (score / peak)
    return dict(combined)


def rank_map(scores: dict[str, float]) -> dict[str, int]:
    # Zero-score rows are not retrieval hits and must not gain RRF credit merely by
    # existing in the candidate pool.
    ordered = sorted(
        ((key, value) for key, value in scores.items() if value > 0),
        key=lambda item: (-item[1], item[0]),
    )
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
    precision = document_coverage(leaf, query)
    recall = coverage(query, leaf)
    if precision <= 0 or recall <= 0:
        return 0.0
    balanced = 2.0 * precision * recall / (precision + recall)
    return balanced * length_factor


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
        prior += 0.10
    if "what" in name.casefold():
        prior += 0.03
    if any(marker in name for marker in ("结构题目", "记录题目", "题目：", "真题", "题目:")):
        prior -= 0.12
    elif "结构" in name:
        prior -= 0.015
    return prior


def _physical_node_id(node_id: str) -> str:
    return node_id.removeprefix("deep:")


def aggregate_canvas(query: str, units: list[EvidenceUnit], fused: dict[str, float]) -> list[RankedCanvas]:
    if not units:
        return []
    by_canvas: dict[Path, list[tuple[EvidenceUnit, float]]] = defaultdict(list)
    total_nodes_by_canvas: dict[Path, set[str]] = defaultdict(set)
    for unit in units:
        total_nodes_by_canvas[unit.canvas].add(_physical_node_id(unit.node_id))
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
        threshold = max(0.35, top_scores[0] * 0.62)
        high_node_ids = {
            _physical_node_id(unit.node_id)
            for unit, score in entries
            if score >= threshold
        }
        high_count = len(high_node_ids)
        total_unit_count = max(1, len(total_nodes_by_canvas.get(canvas, set())))
        # Parent specificity: relevant evidence should occupy a meaningful fraction of the
        # whole knowledge map, not merely a large fraction of the already-matched rows.
        # Deep/local evidence for the same physical node is counted once.
        evidence_ratio = high_count / total_unit_count
        density = math.sqrt(evidence_ratio)
        group_specificity = max((document_coverage(unit.group, query) for unit, _ in entries if unit.group), default=0.0)
        evidence_query_coverage = max(
            (
                coverage(
                    query,
                    " ".join(
                        value
                        for field_name, value in unit.fields.items()
                        if field_name != "canvas" and value
                    ),
                )
                for unit, _ in entries
            ),
            default=0.0,
        )
        canvas_title_match = document_coverage(canvas.stem, query)
        leaf_specificity = leaf_title_specificity(query, canvas.stem)
        scope_penalty = 0.03 * math.log1p(total_unit_count)
        role_prior = knowledge_role_prior(query, canvas.stem)
        # A matching Canvas title is useful for recall, but it must not overpower the
        # actual method/knowledge node inside the Canvas. When Group evidence barely
        # matches the query, sharply damp the leaf-title bonus.
        if leaf_specificity >= 0.55:
            leaf_support = 1.0
        else:
            leaf_support = 0.22 + 0.78 * min(1.0, group_specificity)
        score = (
            relevance
            + 0.16 * density
            + 0.16 * group_specificity
            + 0.16 * evidence_query_coverage
            + 0.03 * canvas_title_match
            + 0.38 * leaf_specificity * leaf_support
            + role_prior
            - scope_penalty
        )
        best_unit = entries[0][0]
        ranked.append(
            RankedCanvas(
                path=canvas,
                score=score,
                best_group=best_unit.group,
                best_evidence=best_snippet(best_unit, query),
                evidence_count=high_count,
                unit_count=total_unit_count,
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
            group_path = structure.node_to_groups.get(node_id, ())
            group = " > ".join(group_path) if group_path else structure.node_to_group.get(node_id, "")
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


def choose_deep_expand_count(
    ranked: list[RankedCanvas],
    requested: int,
    candidate_count: int,
) -> tuple[int, str]:
    """Protect recall when the coarse cutoff is still crowded with plausible canvases."""
    requested = min(max(1, requested), candidate_count)
    if candidate_count <= requested or not ranked:
        return requested, "requested"

    first_score = max(abs(ranked[0].score), 1e-9)
    cutoff_index = min(requested, len(ranked)) - 1
    cutoff_ratio = ranked[cutoff_index].score / first_score
    second_ratio = ranked[1].score / first_score if len(ranked) > 1 else 0.0

    if cutoff_ratio >= 0.55:
        return min(candidate_count, max(requested, 50)), "crowded_cutoff"
    if second_ratio >= 0.93:
        return min(candidate_count, max(requested, 30)), "close_top"
    return requested, "requested"


def choose_verification_count(ranked: list[RankedCanvas], max_count: int) -> tuple[int, str]:
    max_count = min(max(0, max_count), len(ranked))
    if max_count <= 0:
        return 0, "disabled"
    if len(ranked) == 1:
        return 1, "single_candidate"

    first, second = ranked[0], ranked[1]
    lead = (first.score - second.score) / max(abs(first.score), 1e-9)
    strong_evidence = bool(first.best_group and first.best_evidence and first.evidence_count >= 2)
    if strong_evidence and lead >= 0.12:
        return 1, "clear_lead"
    if lead >= 0.05:
        return min(2, max_count), "moderate_lead"
    return min(3, max_count), "close_race"


def verify_final_canvases(
    root: Path,
    vault: Path,
    structures: dict[Path, CanvasStructure],
    ranked: list[RankedCanvas],
    count: int,
    query: str,
    max_evidence_nodes: int = 8,
) -> dict[str, dict[str, Any]]:
    """Bounded final verification of the strongest local evidence.

    Full-canvas recursive extraction can be extremely expensive on large visual maps. Retrieval
    therefore verifies the actual Canvas JSON plus only the strongest directly referenced Markdown
    blocks. The caller still performs the final full/source read required by the Skill after the
    candidate set has been narrowed.
    """
    reader = load_canvas_reader_module(root)
    verification: dict[str, dict[str, Any]] = {}
    for item in ranked[: max(0, count)]:
        structure = structures.get(item.path) or load_canvas_structure(item.path)
        if structure is None:
            verification[str(item.path)] = {"mode": "bounded", "canvas": "missing"}
            continue

        units = structure_units(structure)
        fused = rrf_fuse([bm25f_scores(query, units), ngram_scores(query, units)])
        ordered_keys = [key for key, _ in sorted(fused.items(), key=lambda pair: (-pair[1], pair[0]))]
        unit_by_key = {unit.key: unit for unit in units}
        node_by_id = {str(node.get("id") or ""): node for node in structure.nodes}
        counts: Counter[str] = Counter()
        checked = 0

        for key in ordered_keys:
            if checked >= max_evidence_nodes:
                break
            unit = unit_by_key.get(key)
            if unit is None:
                continue
            node = node_by_id.get(unit.node_id)
            if node is None:
                continue
            node_type = str(node.get("type") or "")
            if node_type == "text" and str(node.get("text") or "").strip():
                counts["local_text_ok"] += 1
                checked += 1
                continue
            if node_type != "file":
                continue

            raw_file = str(node.get("file") or "")
            if not raw_file or PurePosixPath(raw_file).suffix.casefold() == ".canvas":
                continue
            direct = vault.joinpath(*PurePosixPath(raw_file).parts)
            if not direct.is_file():
                counts["source_missing"] += 1
                checked += 1
                continue
            if direct.suffix.casefold() != ".md":
                counts["source_exists"] += 1
                checked += 1
                continue
            subpath = str(node.get("subpath")) if node.get("subpath") is not None else None
            try:
                extracted = reader.extract_from_file(direct, subpath)
            except (OSError, UnicodeDecodeError):
                extracted = None
            counts["markdown_ok" if extracted is not None else "markdown_target_missing"] += 1
            checked += 1

        verification[str(item.path)] = {
            "mode": "bounded",
            "canvas": "ok",
            "checked_evidence_nodes": checked,
            **dict(counts),
        }
    return verification


def filter_canvas_by_filename(paths: list[Path], min_colons: int) -> list[Path]:
    if min_colons < 0:
        raise ValueError("--min-canvas-colons must be >= 0")
    return [path for path in paths if path.name.count("：") >= min_colons]


def render_json(
    base_count: int,
    candidate_paths: list[Path],
    base_engine: str,
    query: str,
    query_target: dict[str, Any] | None,
    variants: list[QueryVariant],
    router_hints: list[QueryVariant],
    ranked: list[RankedCanvas],
    verification: dict[str, dict[str, Any]],
    verification_policy: dict[str, Any],
    top: int,
    min_canvas_colons: int,
) -> str:
    payload = {
        "base_engine": base_engine,
        "base_match_count": base_count,
        "resolved_canvas_count": len(candidate_paths),
        "min_canvas_colons": min_canvas_colons,
        "expanded_query": query,
        "query_target": query_target,
        "query_variants": [
            {"text": variant.text, "weight": variant.weight, "source": variant.source}
            for variant in variants
        ],
        "router_hints": [variant.text for variant in router_hints],
        "verification_policy": verification_policy,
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
    if args.min_canvas_colons < 0:
        raise ValueError("--min-canvas-colons must be >= 0")
    root = Path.cwd().resolve()
    base = (root / args.base).resolve() if not Path(args.base).is_absolute() else Path(args.base).resolve()
    vault = (root / args.vault).resolve() if not Path(args.vault).is_absolute() else Path(args.vault).resolve()

    # Contract: Base query happens before target expansion or any Canvas content ranking.
    base_relative_paths, base_count = run_base_query(
        root, base, vault, args.view, engine=args.base_engine
    )
    candidate_paths = resolve_canvas_paths(vault, base_relative_paths)
    if base_count == 0:
        raise RuntimeError(
            f"Base engine {args.base_engine!r} returned 0 members for view {args.view!r}; "
            "stop instead of falling back to another membership engine"
        )
    if not candidate_paths:
        raise RuntimeError("Base returned candidates, but no matching Canvas files were resolved")
    candidate_paths = filter_canvas_by_filename(candidate_paths, args.min_canvas_colons)
    if not candidate_paths:
        raise RuntimeError(
            f"No Canvas candidates have at least {args.min_canvas_colons} full-width Chinese colons (：) in the filename"
        )

    expanded_query, target_payload = expand_query_after_base(root, args.query)

    structures: dict[Path, CanvasStructure] = {}
    coarse_units: list[EvidenceUnit] = []
    routing_units: list[EvidenceUnit] = []
    for path in candidate_paths:
        structure = load_canvas_structure(path)
        if structure is None:
            continue
        structures[path] = structure
        if is_router_canvas(path):
            routing_units.extend(router_structure_units(structure))
        else:
            coarse_units.extend(structure_units(structure))

    variants = build_query_variants(expanded_query, args.expand, domain=args.domain)
    router_hints = router_query_hints(semantic_core_query(expanded_query), routing_units)
    scoring_variants = [*variants, *router_hints]
    # Specificity boosts must stay anchored to the user's mathematical concept. Explicit
    # expansions help recall, but should not redefine what makes a parent Canvas specific.
    specificity_query = semantic_core_query(expanded_query)

    coarse_fused = rrf_fuse([
        variant_score_map(bm25f_scores, scoring_variants, coarse_units),
        variant_score_map(ngram_scores, scoring_variants, coarse_units),
    ])
    coarse_ranked = aggregate_canvas(specificity_query, coarse_units, coarse_fused)

    expand_count, expand_reason = choose_deep_expand_count(
        coarse_ranked,
        args.expand_canvases,
        len(candidate_paths),
    )
    expand_paths = [item.path for item in coarse_ranked[:expand_count]]
    deep_units = direct_expand_units(root, vault, structures, expand_paths)
    deep_fused = rrf_fuse([
        variant_score_map(bm25f_scores, scoring_variants, deep_units),
        variant_score_map(ngram_scores, scoring_variants, deep_units),
    ])
    deep_ranked = aggregate_canvas(specificity_query, deep_units, deep_fused)
    ranked = merge_parent_rankings(coarse_ranked, deep_ranked)

    verify_count, verify_reason = choose_verification_count(ranked, min(args.verify_final, args.top))
    verification = (
        verify_final_canvases(root, vault, structures, ranked, verify_count, specificity_query)
        if verify_count
        else {}
    )
    verification_policy = {
        "max_requested": min(args.verify_final, args.top),
        "selected": verify_count,
        "reason": verify_reason,
        "deep_expand_requested": args.expand_canvases,
        "deep_expand_selected": expand_count,
        "deep_expand_reason": expand_reason,
    }

    if args.json:
        print(render_json(
            base_count,
            candidate_paths,
            args.base_engine,
            expanded_query,
            target_payload,
            variants,
            router_hints,
            ranked,
            verification,
            verification_policy,
            args.top,
            args.min_canvas_colons,
        ))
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
