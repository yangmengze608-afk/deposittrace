#!/usr/bin/env python3
"""Compare two versions of a rental evidence case.

The output is deterministic and highlights changes that require human review,
such as removed sources, changed original-file metadata, urgency downgrades,
expanded sharing consent, and resolved issues without closure evidence.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import validate_case
from markdown_safety import assert_markdown_output_safe, markdown_inline, markdown_table_cell

TOP_LEVEL_FIELDS = ("workflow_track", "mode", "goal", "last_updated_at", "jurisdiction", "property", "timeline", "privacy")
SOURCE_FIELDS = ("kind", "path", "layer", "provenance", "captured_or_received_at", "sha256", "derived_from", "notes")
ISSUE_FIELDS = (
    "area",
    "category",
    "observation",
    "fact_type",
    "source_refs",
    "urgency",
    "confidence",
    "status",
    "requested_resolution",
    "evidence_gaps",
    "next_actions",
    "contract_refs",
    "evidence_coverage",
    "closure_evidence_refs",
    "follow_up_on",
    "closed_at",
)
COMMUNICATION_FIELDS = ("date", "channel", "direction", "summary", "source_ref")
URGENCY_RANK = {"emergency": 0, "urgent": 1, "routine": 2, "cosmetic": 3, "unknown": 4}


def load_json(path: Path) -> Dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise ValueError(f"{path} root must be an object")
    return data


def atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as handle:
        handle.write(text)
        temp_name = handle.name
    os.replace(temp_name, path)


def canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def display(value: Any, limit: int = 140) -> str:
    if value in (None, ""):
        return "—"
    if isinstance(value, list):
        text = "；".join(str(item) for item in value) if value else "—"
    elif isinstance(value, dict):
        text = json.dumps(value, ensure_ascii=False, sort_keys=True)
    else:
        text = str(value)
    text = text.replace("\n", " ")
    return text if len(text) <= limit else text[: limit - 1] + "…"


def md_text(value: Any, empty: str = "") -> str:
    return markdown_inline(value, empty=empty)


def md_cell(value: Any) -> str:
    return markdown_table_cell(display(value))


def index_records(records: Any, id_key: str = "id") -> Dict[str, Dict[str, Any]]:
    result: Dict[str, Dict[str, Any]] = {}
    if not isinstance(records, list):
        return result
    for item in records:
        if isinstance(item, dict) and isinstance(item.get(id_key), str):
            result[item[id_key]] = item
    return result


def field_changes(before: Dict[str, Any], after: Dict[str, Any], fields: Iterable[str]) -> List[Dict[str, Any]]:
    changes: List[Dict[str, Any]] = []
    for field in fields:
        old = before.get(field)
        new = after.get(field)
        if canonical(old) != canonical(new):
            changes.append({"field": field, "before": old, "after": new})
    return changes


def diff_collection(before: Any, after: Any, fields: Iterable[str]) -> Dict[str, Any]:
    old_index = index_records(before)
    new_index = index_records(after)
    old_ids = set(old_index)
    new_ids = set(new_index)
    added = [new_index[item] for item in sorted(new_ids - old_ids)]
    removed = [old_index[item] for item in sorted(old_ids - new_ids)]
    changed: List[Dict[str, Any]] = []
    for item_id in sorted(old_ids & new_ids):
        changes = field_changes(old_index[item_id], new_index[item_id], fields)
        if changes:
            changed.append({"id": item_id, "changes": changes})
    return {"added": added, "removed": removed, "changed": changed}


def add_review(reviews: List[Dict[str, str]], level: str, code: str, message: str) -> None:
    reviews.append({"level": level, "code": code, "message": message})


def change_lookup(changed: List[Dict[str, Any]], item_id: str, field: str) -> Optional[Dict[str, Any]]:
    for item in changed:
        if item.get("id") != item_id:
            continue
        for change in item.get("changes", []):
            if change.get("field") == field:
                return change
    return None


def build_diff(before: Dict[str, Any], after: Dict[str, Any]) -> Dict[str, Any]:
    reviews: List[Dict[str, str]] = []
    errors: List[str] = []

    before_case_id = before.get("case_id")
    after_case_id = after.get("case_id")
    if before_case_id != after_case_id:
        errors.append("两个版本的 case_id 不一致。")

    top_changes: List[Dict[str, Any]] = []
    for field in TOP_LEVEL_FIELDS:
        if canonical(before.get(field)) != canonical(after.get(field)):
            top_changes.append({"field": field, "before": before.get(field), "after": after.get(field)})

    source_diff = diff_collection(before.get("sources"), after.get("sources"), SOURCE_FIELDS)
    issue_diff = diff_collection(before.get("issues"), after.get("issues"), ISSUE_FIELDS)
    communication_diff = diff_collection(before.get("communications"), after.get("communications"), COMMUNICATION_FIELDS)

    for item in source_diff["removed"]:
        add_review(reviews, "warning", "source.removed", f"来源 {item.get('id')} 被移除；确认旧版、原件和移除原因仍可追溯。")

    before_sources = index_records(before.get("sources"))
    after_sources = index_records(after.get("sources"))
    for item_id in sorted(set(before_sources) & set(after_sources)):
        old = before_sources[item_id]
        new = after_sources[item_id]
        if old.get("layer") == "original":
            changed_fields = [item["field"] for item in field_changes(old, new, ("path", "sha256", "captured_or_received_at", "provenance"))]
            if changed_fields:
                add_review(
                    reviews,
                    "warning",
                    "source.original_changed",
                    f"原件来源 {item_id} 的 {', '.join(changed_fields)} 发生变化；确认是否应新增来源而非改写旧记录。",
                )

    before_issues = index_records(before.get("issues"))
    after_issues = index_records(after.get("issues"))
    for item_id in sorted(set(before_issues) & set(after_issues)):
        old = before_issues[item_id]
        new = after_issues[item_id]
        old_urgency = str(old.get("urgency") or "unknown")
        new_urgency = str(new.get("urgency") or "unknown")
        if URGENCY_RANK.get(new_urgency, 99) > URGENCY_RANK.get(old_urgency, 99):
            add_review(reviews, "warning", "issue.urgency_downgraded", f"问题 {item_id} 的紧急度从 {old_urgency} 降为 {new_urgency}；确认依据充分。")
        if old.get("status") != "resolved" and new.get("status") == "resolved":
            closure_refs = new.get("closure_evidence_refs", [])
            gaps = new.get("evidence_gaps", [])
            if not isinstance(closure_refs, list) or not closure_refs:
                add_review(reviews, "warning", "issue.resolved_without_evidence", f"问题 {item_id} 新标记为 resolved，但没有关闭依据。")
            if isinstance(gaps, list) and gaps:
                add_review(reviews, "warning", "issue.resolved_with_gaps", f"问题 {item_id} 新标记为 resolved，但仍保留证据缺口。")
        if old.get("status") == "resolved" and new.get("status") != "resolved":
            add_review(reviews, "info", "issue.reopened", f"问题 {item_id} 从已解决状态重新打开；保留重新打开的原因和新材料。")

    before_privacy = before.get("privacy") if isinstance(before.get("privacy"), dict) else {}
    after_privacy = after.get("privacy") if isinstance(after.get("privacy"), dict) else {}
    if before_privacy.get("consent_to_send") is False and after_privacy.get("consent_to_send") is True:
        add_review(reviews, "warning", "privacy.consent_expanded", "发送同意从 false 变为 true；确认它只覆盖当前展示的目标、正文和附件。")
    before_property = before.get("property") if isinstance(before.get("property"), dict) else {}
    after_property = after.get("property") if isinstance(after.get("property"), dict) else {}
    if before_property.get("exact_address_in_share_copy") is False and after_property.get("exact_address_in_share_copy") is True:
        add_review(reviews, "warning", "privacy.address_expanded", "新版允许在分享版包含精确地址；确认收件方确有必要。")

    before_findings = validate_case.validate_case(before)
    after_findings = validate_case.validate_case(after)
    before_counts = validate_case.summarize(before_findings)
    after_counts = validate_case.summarize(after_findings)
    if after_counts["errors"] > before_counts["errors"]:
        add_review(reviews, "warning", "validation.more_errors", "新版校验错误数量增加。")
    if after_counts["warnings"] > before_counts["warnings"]:
        add_review(reviews, "info", "validation.more_warnings", "新版校验警告数量增加，请逐项查看。")

    summary = {
        "top_level_changed": len(top_changes),
        "sources_added": len(source_diff["added"]),
        "sources_removed": len(source_diff["removed"]),
        "sources_changed": len(source_diff["changed"]),
        "issues_added": len(issue_diff["added"]),
        "issues_removed": len(issue_diff["removed"]),
        "issues_changed": len(issue_diff["changed"]),
        "communications_added": len(communication_diff["added"]),
        "communications_removed": len(communication_diff["removed"]),
        "communications_changed": len(communication_diff["changed"]),
        "review_items": len(reviews),
        "errors": len(errors),
    }

    return {
        "ok": not errors and after_counts["errors"] == 0,
        "case_id": after_case_id,
        "summary": summary,
        "top_level": top_changes,
        "sources": source_diff,
        "issues": issue_diff,
        "communications": communication_diff,
        "reviews": reviews,
        "errors": errors,
        "validation": {
            "before": {"summary": before_counts, "findings": before_findings},
            "after": {"summary": after_counts, "findings": after_findings},
        },
    }


def render_collection(title: str, payload: Dict[str, Any], fields: Iterable[str]) -> List[str]:
    lines = [f"## {md_text(title)}", "", "| 变化 | ID | 字段 | 旧值 | 新值 |", "|---|---|---|---|---|"]
    rows = 0
    for item in payload.get("added", []):
        item_id = item.get("id", "—")
        lines.append(f"| 新增 | {md_cell(item_id)} | — | — | {md_cell(item)} |")
        rows += 1
    for item in payload.get("removed", []):
        item_id = item.get("id", "—")
        lines.append(f"| 移除 | {md_cell(item_id)} | — | {md_cell(item)} | — |")
        rows += 1
    for item in payload.get("changed", []):
        item_id = item.get("id", "—")
        for change in item.get("changes", []):
            lines.append(
                f"| 修改 | {md_cell(item_id)} | {md_cell(change.get('field'))} | {md_cell(change.get('before'))} | {md_cell(change.get('after'))} |"
            )
            rows += 1
    if rows == 0:
        lines.append("| — | — | — | 无变化 | 无变化 |")
    lines.append("")
    return lines


def render_markdown(payload: Dict[str, Any], before_path: Path, after_path: Path) -> str:
    summary = payload["summary"]
    lines: List[str] = [
        f"# {md_text(payload.get('case_id') or '案件')} 版本差异报告",
        "",
        f"> 旧版本：{md_text(before_path.name)}  ",
        f"> 新版本：{md_text(after_path.name)}  ",
        "> 本报告只描述结构化差异，不自动判断责任、真实性或法律效力。",
        "",
        "## 先看这一页",
        "",
        f"- 顶层字段变化：{md_text(summary.get('top_level_changed'), empty='0')}",
        f"- 来源：新增 {md_text(summary.get('sources_added'), empty='0')}，移除 {md_text(summary.get('sources_removed'), empty='0')}，修改 {md_text(summary.get('sources_changed'), empty='0')}",
        f"- 问题：新增 {md_text(summary.get('issues_added'), empty='0')}，移除 {md_text(summary.get('issues_removed'), empty='0')}，修改 {md_text(summary.get('issues_changed'), empty='0')}",
        f"- 沟通：新增 {md_text(summary.get('communications_added'), empty='0')}，移除 {md_text(summary.get('communications_removed'), empty='0')}，修改 {md_text(summary.get('communications_changed'), empty='0')}",
        f"- 高风险复核项：{md_text(summary.get('review_items'), empty='0')}",
        f"- 新版校验：错误 {md_text(payload['validation']['after']['summary'].get('errors'), empty='0')}，警告 {md_text(payload['validation']['after']['summary'].get('warnings'), empty='0')}",
        "",
        "## 顶层字段变化",
        "",
        "| 字段 | 旧值 | 新值 |",
        "|---|---|---|",
    ]
    if payload.get("top_level"):
        for change in payload["top_level"]:
            lines.append(f"| {md_cell(change.get('field'))} | {md_cell(change.get('before'))} | {md_cell(change.get('after'))} |")
    else:
        lines.append("| — | 无变化 | 无变化 |")
    lines.append("")

    lines.extend(render_collection("来源变化", payload["sources"], SOURCE_FIELDS))
    lines.extend(render_collection("问题变化", payload["issues"], ISSUE_FIELDS))
    lines.extend(render_collection("沟通变化", payload["communications"], COMMUNICATION_FIELDS))

    lines.extend(["## 复核提醒", ""])
    if payload.get("errors"):
        for item in payload["errors"]:
            lines.append(f"- **错误：** {md_text(item)}")
    if payload.get("reviews"):
        for item in payload["reviews"]:
            label = {"warning": "警告", "info": "提示"}.get(item.get("level"), "提示")
            lines.append(f"- **{label} {md_text(item.get('code'))}：** {md_text(item.get('message'))}")
    if not payload.get("errors") and not payload.get("reviews"):
        lines.append("- 未发现需要额外人工复核的高风险变化；仍应核对新增材料原件和最终报告。")
    lines.append("")

    lines.extend(["## 校验变化", "", "| 版本 | 错误 | 警告 | 总计 |", "|---|---:|---:|---:|"])
    for label, key in (("旧版", "before"), ("新版", "after")):
        counts = payload["validation"][key]["summary"]
        lines.append(f"| {label} | {md_cell(counts.get('errors'))} | {md_cell(counts.get('warnings'))} | {md_cell(counts.get('total'))} |")
    lines.extend(
        [
            "",
            "---",
            "",
            "更新原则：保留旧版；新材料使用新来源 ID；只更新受影响条目；关闭问题需要依据；分享权限变化需重新确认。",
            "",
        ]
    )
    output = "\n".join(lines)
    assert_markdown_output_safe(output)
    return output


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="比较两个案件版本并生成确定性差异报告。")
    parser.add_argument("--before", required=True, help="旧版案件 JSON")
    parser.add_argument("--after", required=True, help="新版案件 JSON")
    parser.add_argument("--output", required=True, help="输出路径")
    parser.add_argument("--format", choices=("markdown", "json"), default="markdown")
    parser.add_argument("--strict", action="store_true", help="存在复核提醒时也返回失败")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    before_path = Path(args.before)
    after_path = Path(args.after)
    output_path = Path(args.output)
    try:
        before = load_json(before_path)
        after = load_json(after_path)
        payload = build_diff(before, after)
        if args.format == "json":
            text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        else:
            text = render_markdown(payload, before_path, after_path)
        atomic_write(output_path, text)
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        print(json.dumps({"ok": False, "fatal": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2

    print(
        json.dumps(
            {
                "ok": payload["ok"],
                "output": str(output_path),
                "summary": payload["summary"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    failed = not payload["ok"] or (args.strict and bool(payload["reviews"]))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
