from __future__ import annotations

import argparse
import json
import sqlite3
import subprocess
import sys
from pathlib import Path


def find_workspace_root() -> Path:
    import os

    env = os.environ.get("FLIX_WINDOWS_ROOT") or os.environ.get("WORKSPACE_ROOT")
    if env:
        return Path(env)
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / ".windsurf" / "skills").is_dir():
            return parent
    return Path.cwd()


WORKSPACE_ROOT = find_workspace_root()
DEFAULT_ROOT = WORKSPACE_ROOT / "资料库" / "视频"
DEFAULT_DB = WORKSPACE_ROOT / "_knowledge_search" / "math-video-knowledge.sqlite3"
SHARED_SEARCH = (
    Path(__file__).resolve().parents[2]
    / "classified-link-knowledge-locator"
    / "scripts"
    / "search_knowledge.py"
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Search video-linked Markdown knowledge cards and return their local MP4 mappings."
    )
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--query", required=True)
    parser.add_argument("--expand", action="append", default=[])
    parser.add_argument("--top", type=int, default=12)
    return parser.parse_args()


def run_shared_search(
    db: Path, query: str, expansions: list[str], top: int
) -> dict[str, object]:
    command = [
        sys.executable,
        str(SHARED_SEARCH),
        "--db",
        str(db),
        "--query",
        query,
        "--top",
        str(top),
    ]
    for expansion in expansions:
        command.extend(["--expand", expansion])

    completed = subprocess.run(
        command,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return json.loads(completed.stdout)


def video_links_for(conn: sqlite3.Connection, rel_path: str) -> list[dict[str, str]]:
    rows = conn.execute(
        """
        SELECT ordinal, raw_target, resolved_path, video_name
        FROM video_links
        WHERE path = ?
        ORDER BY ordinal
        """,
        (rel_path,),
    ).fetchall()
    return [
        {
            "ordinal": str(row[0]),
            "raw_target": row[1],
            "path": row[2],
            "name": row[3],
        }
        for row in rows
    ]


def main() -> int:
    args = parse_args()
    root = args.root.resolve()
    db = args.db.resolve()

    if not root.is_dir():
        raise SystemExit(f"video knowledge root not found: {root}")
    if not db.is_file():
        raise SystemExit(
            f"video knowledge index not found: {db}; run index_video_knowledge.py first"
        )

    search = run_shared_search(db, args.query, args.expand, args.top)
    conn = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)

    enriched: list[dict[str, object]] = []
    for result in search.get("results", []):
        rel_path = str(result["path"])
        card_path = (root / Path(rel_path)).resolve()
        item = dict(result)
        item["knowledge_card_path"] = str(card_path)
        item["videos"] = video_links_for(conn, rel_path)
        enriched.append(item)

    conn.close()

    output = {
        "query": search.get("query", args.query),
        "expanded_queries": search.get("expanded_queries", args.expand),
        "semantic": search.get("semantic", {}),
        "result_count": len(enriched),
        "results": enriched,
    }
    print(json.dumps(output, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
