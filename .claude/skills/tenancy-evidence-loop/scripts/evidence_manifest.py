#!/usr/bin/env python3
"""Create an integrity manifest for evidence files using Python stdlib only.

The script never modifies input files. It skips symlinks and, when the output
folder is inside the input folder, skips that output subtree to avoid hashing
its own products.

Exit codes:
  0: completed without read errors
  1: completed with skipped/read-error entries
  2: fatal input/output failure
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import sys
import tempfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from markdown_safety import assert_markdown_output_safe, markdown_inline, markdown_table_cell

CHUNK_SIZE = 1024 * 1024
CSV_FORMULA_PREFIXES = frozenset("=+-@")
CSV_CONTROL_PREFIXES = frozenset("\t\r\n")
CSV_IGNORABLE_PREFIXES = "\ufeff\u200b\u200c\u200d\u2060"


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def iso_mtime(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp, timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def is_relative_to(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


def is_hidden(relative: Path) -> bool:
    return any(part.startswith(".") for part in relative.parts)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(CHUNK_SIZE)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def classify_suffix(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix in {".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".ico"}:
        return "image"
    if suffix in {".mp4", ".mov", ".avi", ".mkv", ".webm"}:
        return "video"
    if suffix in {".pdf", ".doc", ".docx", ".txt", ".md", ".rtf"}:
        return "document"
    if suffix in {".csv", ".xls", ".xlsx", ".json", ".xml"}:
        return "structured-document"
    if suffix in {".eml", ".msg", ".mbox"}:
        return "message-export"
    if suffix in {".mp3", ".wav", ".m4a", ".aac", ".flac"}:
        return "audio"
    return "other"


def iter_candidates(input_root: Path, output_root: Path, include_hidden: bool) -> Iterable[Tuple[Path, Path]]:
    for current, dirs, files in os.walk(input_root, topdown=True, followlinks=False):
        current_path = Path(current)
        # Prune symlink directories, output subtree, and hidden directories.
        kept_dirs: List[str] = []
        for dirname in sorted(dirs):
            child = current_path / dirname
            try:
                resolved = child.resolve()
            except OSError:
                continue
            rel = child.relative_to(input_root)
            if child.is_symlink():
                continue
            if is_relative_to(resolved, output_root):
                continue
            if not include_hidden and is_hidden(rel):
                continue
            kept_dirs.append(dirname)
        dirs[:] = kept_dirs

        for filename in sorted(files):
            path = current_path / filename
            rel = path.relative_to(input_root)
            if not include_hidden and is_hidden(rel):
                continue
            try:
                resolved = path.resolve()
            except OSError:
                continue
            if is_relative_to(resolved, output_root):
                continue
            yield path, rel


def atomic_text_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", newline="", delete=False, dir=str(path.parent)) as temp:
        temp.write(content)
        temp_path = Path(temp.name)
    os.replace(temp_path, path)


def csv_safe_cell(value: Any) -> Any:
    """Return a spreadsheet-safe CSV cell without changing non-text values.

    Spreadsheet applications may interpret text beginning with ``=``, ``+``,
    ``-`` or ``@`` as a formula. Leading whitespace and common invisible prefix
    characters are ignored for the safety check. A single quote is prepended
    only in the CSV representation; JSON and Markdown manifests retain the
    original filename.
    """

    if not isinstance(value, str) or not value:
        return value

    probe = value
    if probe[0] in CSV_CONTROL_PREFIXES:
        return "'" + value

    probe = probe.lstrip()
    while probe and probe[0] in CSV_IGNORABLE_PREFIXES:
        probe = probe[1:].lstrip()

    if probe and probe[0] in CSV_FORMULA_PREFIXES:
        return "'" + value
    return value


def csv_safe_row(row: Dict[str, Any], fieldnames: Sequence[str]) -> Dict[str, Any]:
    """Apply CSV formula-prefix protection to every textual output cell."""

    return {field: csv_safe_cell(row.get(field, "")) for field in fieldnames}


def atomic_csv_write(path: Path, rows: List[Dict[str, Any]], fieldnames: List[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", newline="", delete=False, dir=str(path.parent)) as temp:
        writer = csv.DictWriter(temp, fieldnames=fieldnames, extrasaction="ignore")
        writer.writerow({field: csv_safe_cell(field) for field in fieldnames})
        writer.writerows(csv_safe_row(row, fieldnames) for row in rows)
        temp_path = Path(temp.name)
    os.replace(temp_path, path)


def make_markdown(payload: Dict[str, Any]) -> str:
    summary = payload["summary"]
    lines = [
        f"# Evidence Manifest — {markdown_inline(payload.get('case_id'), empty='case-unknown')}",
        "",
        f"- Collected at (UTC): {markdown_inline(payload.get('collected_at'), empty='unknown')}",
        f"- Input label: {markdown_inline(payload.get('input_root_label') or payload.get('input_root'), empty='unknown')}",
        f"- Input scope: {markdown_inline(payload.get('input_scope'), empty='unknown')}",
        f"- Files hashed: **{markdown_inline(summary.get('files_hashed'), empty='0')}**",
        f"- Bytes hashed: **{markdown_inline(summary.get('bytes_hashed'), empty='0')}**",
        f"- Duplicate groups: **{markdown_inline(summary.get('duplicate_groups'), empty='0')}**",
        f"- Skipped/error entries: **{markdown_inline(summary.get('skipped_or_error'), empty='0')}**",
        "",
        "> SHA-256 can detect byte changes. It does not prove authorship, capture time, truth, responsibility, or legal admissibility.",
        "",
        "| Relative path | Bytes | Modified UTC | SHA-256 | Type | Duplicate group |",
        "|---|---:|---|---|---|---|",
    ]
    for entry in payload["files"]:
        lines.append(
            "| {path} | {size} | {modified} | {sha} | {kind} | {duplicate} |".format(
                path=markdown_table_cell(entry.get("relative_path")),
                size=markdown_table_cell(entry.get("size_bytes")),
                modified=markdown_table_cell(entry.get("modified_utc")),
                sha=markdown_table_cell(entry.get("sha256")),
                kind=markdown_table_cell(entry.get("content_class")),
                duplicate=markdown_table_cell(entry.get("duplicate_group") or "—"),
            )
        )
    if payload["skipped"]:
        lines.extend(["", "## Skipped or unreadable", ""])
        for item in payload["skipped"]:
            lines.append(
                f"- {markdown_inline(item.get('relative_path'), empty='unknown')} — "
                f"{markdown_inline(item.get('reason'), empty='unknown reason')}"
            )
    lines.append("")
    output = "\n".join(lines)
    assert_markdown_output_safe(output)
    return output


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="为原始材料生成 SHA-256 完整性清单，不修改输入文件。")
    parser.add_argument("--input", required=True, help="原件目录或单个文件")
    parser.add_argument("--output-dir", required=True, help="清单输出目录")
    parser.add_argument("--case-id", default="case-unknown", help="案件 ID，用于清单元数据")
    parser.add_argument(
        "--root-label",
        help="写入清单的用户可读根标签；默认取输入文件或目录名，绝不保存机器绝对路径",
    )
    parser.add_argument("--include-hidden", action="store_true", help="包含隐藏文件/目录")
    parser.add_argument(
        "--max-file-mb",
        type=float,
        default=100.0,
        help="单文件最大哈希大小，默认 100 MB；设为 0 表示不限",
    )
    parser.add_argument(
        "--formats",
        default="json,csv,md",
        help="逗号分隔输出格式：json,csv,md（默认全部）",
    )
    parser.add_argument("--collected-at", help="覆盖采集时间（ISO 字符串），用于可复现示例")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    input_path = Path(args.input).expanduser()
    output_dir = Path(args.output_dir).expanduser()

    try:
        input_resolved = input_path.resolve(strict=True)
    except OSError as exc:
        print(json.dumps({"ok": False, "fatal": f"input: {exc}"}, ensure_ascii=False), file=sys.stderr)
        return 2

    if not input_resolved.is_file() and not input_resolved.is_dir():
        print(json.dumps({"ok": False, "fatal": "input must be a regular file or directory"}, ensure_ascii=False), file=sys.stderr)
        return 2

    try:
        output_dir.mkdir(parents=True, exist_ok=True)
        output_resolved = output_dir.resolve(strict=True)
    except OSError as exc:
        print(json.dumps({"ok": False, "fatal": f"output: {exc}"}, ensure_ascii=False), file=sys.stderr)
        return 2

    requested = {item.strip().lower() for item in args.formats.split(",") if item.strip()}
    unsupported = requested - {"json", "csv", "md"}
    if not requested or unsupported:
        print(json.dumps({"ok": False, "fatal": f"unsupported formats: {sorted(unsupported)}"}, ensure_ascii=False), file=sys.stderr)
        return 2
    if args.max_file_mb < 0:
        print(json.dumps({"ok": False, "fatal": "max-file-mb must be >= 0"}, ensure_ascii=False), file=sys.stderr)
        return 2

    default_label = input_resolved.name or "originals"
    root_label = str(args.root_label or default_label).replace("\r", " ").replace("\n", " ").strip()
    if not root_label:
        print(json.dumps({"ok": False, "fatal": "root-label must not be empty"}, ensure_ascii=False), file=sys.stderr)
        return 2

    input_root = input_resolved if input_resolved.is_dir() else input_resolved.parent
    max_bytes = int(args.max_file_mb * 1024 * 1024) if args.max_file_mb else 0
    candidates: Iterable[Tuple[Path, Path]]
    if input_resolved.is_file():
        candidates = [(input_resolved, Path(input_resolved.name))]
    else:
        candidates = iter_candidates(input_root, output_resolved, args.include_hidden)

    files: List[Dict[str, Any]] = []
    skipped: List[Dict[str, str]] = []

    for path, rel in candidates:
        rel_posix = rel.as_posix()
        if path.is_symlink():
            skipped.append({"relative_path": rel_posix, "reason": "symlink skipped"})
            continue
        try:
            stat = path.stat()
            if not path.is_file():
                skipped.append({"relative_path": rel_posix, "reason": "not a regular file"})
                continue
            if max_bytes and stat.st_size > max_bytes:
                skipped.append(
                    {
                        "relative_path": rel_posix,
                        "reason": f"size {stat.st_size} exceeds limit {max_bytes} bytes",
                    }
                )
                continue
            digest = sha256_file(path)
            files.append(
                {
                    "relative_path": rel_posix,
                    "size_bytes": stat.st_size,
                    "modified_utc": iso_mtime(stat.st_mtime),
                    "sha256": digest,
                    "suffix": path.suffix.lower(),
                    "content_class": classify_suffix(path),
                    "duplicate_group": "",
                }
            )
        except (OSError, PermissionError) as exc:
            skipped.append({"relative_path": rel_posix, "reason": str(exc)})

    files.sort(key=lambda item: item["relative_path"])
    counts = Counter(item["sha256"] for item in files)
    duplicate_hashes = sorted(value for value, count in counts.items() if count > 1)
    group_by_hash = {value: f"DUP-{index:03d}" for index, value in enumerate(duplicate_hashes, start=1)}
    for item in files:
        item["duplicate_group"] = group_by_hash.get(item["sha256"], "")

    collected_at = args.collected_at or utc_now()
    payload: Dict[str, Any] = {
        "schema_version": "1.1",
        "case_id": args.case_id,
        "collected_at": collected_at,
        # Keep the legacy key as a portable label for older consumers. Never
        # persist a machine path, home directory or temporary workspace here.
        "input_root": root_label,
        "input_root_label": root_label,
        "input_scope": "file" if input_resolved.is_file() else "directory",
        "algorithm": "SHA-256",
        "statement": "Hash equality indicates identical bytes; it does not establish truth, authorship, responsibility, or legal admissibility.",
        "summary": {
            "files_hashed": len(files),
            "bytes_hashed": sum(item["size_bytes"] for item in files),
            "duplicate_groups": len(duplicate_hashes),
            "skipped_or_error": len(skipped),
        },
        "files": files,
        "skipped": skipped,
    }

    try:
        if "json" in requested:
            atomic_text_write(output_dir / "manifest.json", json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
        if "csv" in requested:
            atomic_csv_write(
                output_dir / "manifest.csv",
                files,
                [
                    "relative_path",
                    "size_bytes",
                    "modified_utc",
                    "sha256",
                    "suffix",
                    "content_class",
                    "duplicate_group",
                ],
            )
        if "md" in requested:
            atomic_text_write(output_dir / "manifest.md", make_markdown(payload))
    except OSError as exc:
        print(json.dumps({"ok": False, "fatal": f"write: {exc}"}, ensure_ascii=False), file=sys.stderr)
        return 2

    result = {
        "ok": not skipped,
        "case_id": args.case_id,
        "output_dir": str(output_dir),
        "summary": payload["summary"],
        "outputs": sorted(str(output_dir / f"manifest.{ext}") for ext in requested),
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if not skipped else 1


if __name__ == "__main__":
    sys.exit(main())
