from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote

SHARED_SCRIPTS = (
    Path(__file__).resolve().parents[2]
    / "classified-link-knowledge-locator"
    / "scripts"
)
if str(SHARED_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SHARED_SCRIPTS))

import index_knowledge as shared  # noqa: E402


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

WIKI_VIDEO_LINK = re.compile(
    r"!?(?:\[\[)([^\]|#]+\.mp4)(?:#[^\]|]*)?(?:\|[^\]]*)?\]\]",
    re.IGNORECASE,
)
MARKDOWN_VIDEO_LINK = re.compile(
    r"\[[^\]]*\]\((<?[^)\n>]+\.mp4>?)(?:\s+[\"'][^)]*[\"'])?\)",
    re.IGNORECASE,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Index Markdown knowledge cards under the video library that resolve to local MP4 files."
    )
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--self-test", action="store_true")
    return parser.parse_args()


def extract_raw_video_targets(text: str) -> list[str]:
    targets = [match.strip() for match in WIKI_VIDEO_LINK.findall(text)]
    targets.extend(match.strip().strip("<>") for match in MARKDOWN_VIDEO_LINK.findall(text))
    seen: set[str] = set()
    out: list[str] = []
    for target in targets:
        target = unquote(target)
        if target and target not in seen:
            seen.add(target)
            out.append(target)
    return out


def resolve_video_target(root: Path, note: Path, raw: str) -> Path | None:
    if raw.lower().startswith(("http://", "https://")):
        return None

    candidate = Path(raw)
    if candidate.is_absolute():
        resolved = candidate.resolve()
        return resolved if resolved.is_file() else None

    local = (note.parent / candidate).resolve()
    if local.is_file():
        return local

    # Broken/legacy relative links are recoverable only by a unique exact filename
    # inside the video root. Never fuzzy-match a media source.
    name = candidate.name
    if not name:
        return None
    matches = [path.resolve() for path in root.rglob(name) if path.is_file()]
    unique = {str(path).casefold(): path for path in matches}
    return next(iter(unique.values())) if len(unique) == 1 else None


def linked_videos(root: Path, note: Path) -> list[tuple[str, Path]]:
    text = note.read_text(encoding="utf-8-sig", errors="replace")
    links: list[tuple[str, Path]] = []
    seen: set[str] = set()
    for raw in extract_raw_video_targets(text):
        resolved = resolve_video_target(root, note, raw)
        if resolved is None:
            continue
        key = str(resolved).casefold()
        if key in seen:
            continue
        seen.add(key)
        links.append((raw, resolved))
    return links


def ensure_video_table(conn) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS video_links (
            path TEXT NOT NULL,
            ordinal INTEGER NOT NULL,
            raw_target TEXT NOT NULL,
            resolved_path TEXT NOT NULL,
            video_name TEXT NOT NULL,
            PRIMARY KEY(path, ordinal)
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_video_links_path ON video_links(path)"
    )


def update_video_links(conn, rel_path: str, links: list[tuple[str, Path]]) -> None:
    conn.execute("DELETE FROM video_links WHERE path = ?", (rel_path,))
    for ordinal, (raw, resolved) in enumerate(links):
        conn.execute(
            """
            INSERT INTO video_links(path, ordinal, raw_target, resolved_path, video_name)
            VALUES(?,?,?,?,?)
            """,
            (rel_path, ordinal, raw, str(resolved), resolved.name),
        )


def index_video_knowledge(root: Path, db: Path) -> dict[str, object]:
    root = root.resolve()
    db = db.resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"video knowledge root not found: {root}")

    conn = shared.connect(db)
    ensure_video_table(conn)

    existing = {
        row[0]: {"mtime_ns": row[1], "size": row[2], "sha256": row[3]}
        for row in conn.execute(
            "SELECT path, mtime_ns, size, sha256 FROM documents"
        )
    }

    scanned: set[str] = set()
    added = changed = skipped = deleted = 0
    chunks_written = 0
    linked_doc_count = 0
    link_count = 0

    for path in sorted(root.rglob("*.md")):
        if shared.should_skip(path, root):
            continue
        if path.name.startswith("_pipeline_source_"):
            continue

        links = linked_videos(root, path)
        if not links:
            continue

        rel_path = path.relative_to(root).as_posix()
        scanned.add(rel_path)
        linked_doc_count += 1
        link_count += len(links)

        stat = path.stat()
        previous = existing.get(rel_path)
        needs_content_index = not (
            previous
            and previous["mtime_ns"] == stat.st_mtime_ns
            and previous["size"] == stat.st_size
        )

        if needs_content_index:
            digest = shared.file_digest(path)
            if previous and previous["sha256"] == digest:
                conn.execute(
                    "UPDATE documents SET mtime_ns = ?, size = ? WHERE path = ?",
                    (stat.st_mtime_ns, stat.st_size, rel_path),
                )
                skipped += 1
            else:
                chunks_written += shared.index_file(conn, root, path, digest)
                if previous:
                    changed += 1
                else:
                    added += 1
        else:
            skipped += 1

        # Refresh linkage even when the Markdown content index is unchanged, so
        # moved videos can be resolved on the next indexing pass.
        update_video_links(conn, rel_path, links)

    for rel_path in set(existing) - scanned:
        shared.delete_document(conn, rel_path)
        conn.execute("DELETE FROM video_links WHERE path = ?", (rel_path,))
        deleted += 1

    conn.commit()
    total_docs = conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
    total_chunks = conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
    total_links = conn.execute("SELECT COUNT(*) FROM video_links").fetchone()[0]
    conn.close()

    return {
        "root": str(root),
        "db": str(db),
        "linked_documents_seen": linked_doc_count,
        "linked_videos_seen": link_count,
        "added": added,
        "changed": changed,
        "skipped": skipped,
        "deleted": deleted,
        "chunks_written": chunks_written,
        "total_documents": total_docs,
        "total_chunks": total_chunks,
        "total_video_links": total_links,
        "indexed_at": datetime.now(timezone.utc).isoformat(),
    }


def self_test() -> None:
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder) / "视频"
        root.mkdir()
        lesson = root / "高数" / "第5讲"
        lesson.mkdir(parents=True)
        video = lesson / "28.常微分方程.mp4"
        video.touch()

        card = lesson / "【考研数学】资源：28.常微分方程.md"
        card.write_text(
            "## 主题\n"
            "- [28.常微分方程.mp4](28.常微分方程.mp4)\n\n"
            "## 概念\n"
            "### ==总结==\n"
            "一阶线性微分方程与伯努利方程。\n",
            encoding="utf-8",
        )
        unrelated = lesson / "说明.md"
        unrelated.write_text("没有视频来源。", encoding="utf-8")

        db = Path(folder) / "video.sqlite3"
        result = index_video_knowledge(root, db)
        assert result["total_documents"] == 1, result
        assert result["total_video_links"] == 1, result

        conn = shared.connect(db)
        rows = conn.execute(
            "SELECT path, resolved_path, video_name FROM video_links"
        ).fetchall()
        conn.close()
        assert len(rows) == 1, rows
        assert Path(rows[0][1]).resolve() == video.resolve(), rows


def main() -> int:
    args = parse_args()
    if args.self_test:
        self_test()
        print("self-test: ok")
        return 0

    result = index_video_knowledge(args.root, args.db)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(
            f"Indexed {result['total_documents']} video-linked Markdown files "
            f"with {result['total_video_links']} local video links."
        )
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
