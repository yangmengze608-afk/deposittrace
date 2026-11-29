#!/usr/bin/env python3
"""Validate a tenancy evidence-loop case with the Python standard library.

Exit codes:
  0: no errors (warnings may exist)
  1: validation errors, or warnings with --strict
  2: input or usage failure
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import date, datetime, timezone
from pathlib import PurePosixPath
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

MODES = {"move-in", "move-out", "repair", "deposit-dispute"}
SCHEMA_VERSIONS = {"1.0", "1.1"}
WORKFLOW_TRACKS = {"quick-aid", "case-loop"}
KINDS = {"photo", "video", "document", "message", "receipt", "inspection", "note", "audio", "other"}
LAYERS = {"original", "working", "share"}
LAYER_RANK = {"original": 0, "working": 1, "share": 2}
FACT_TYPES = {"observed", "user-reported", "document-clause", "inferred", "unknown"}
URGENCIES = {"emergency", "urgent", "routine", "cosmetic", "unknown"}
STATUSES = {"open", "notified", "scheduled", "resolved", "disputed", "unknown"}
CONFIDENCES = {"high", "medium", "low", "unknown"}
DIRECTIONS = {"inbound", "outbound", "meeting", "call"}
COVERAGE_FIELDS = ("current_state", "baseline", "time_anchor", "notice", "itemization", "closure")
COVERAGE_STATES = {"confirmed", "partial", "missing", "not-applicable", "unknown"}
CATEGORIES = {
    "gas-combustion",
    "electrical",
    "water-moisture",
    "structure",
    "security-access",
    "sanitation-pest",
    "heating-cooling-ventilation",
    "appliance",
    "fixture-furniture",
    "surface-finish",
    "inventory-meter-key",
    "cleaning",
    "document-payment",
    "other",
}

CASE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{2,63}$")
SOURCE_ID_RE = re.compile(r"^SRC-[0-9]{3,}$")
ISSUE_ID_RE = re.compile(r"^ISS-[0-9]{3,}$")
COMM_ID_RE = re.compile(r"^COM-[0-9]{3,}$")
SHA256_RE = re.compile(r"^[a-f0-9]{64}$")
LEGAL_CERTAINTY_RE = re.compile(
    r"(?:一定胜诉|必然胜诉|肯定违法|对方违法|必须赔偿|当然无效|百分之百|"
    r"guaranteed to win|definitely illegal|must compensate|legally required without exception)",
    re.IGNORECASE,
)


def finding(level: str, code: str, path: str, message: str) -> Dict[str, str]:
    return {"level": level, "code": code, "path": path, "message": message}


def is_nonempty_string(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def parse_iso(value: str) -> Optional[datetime]:
    """Parse an ISO date or datetime; return None on failure."""
    text = value.strip()
    try:
        if len(text) == 10:
            parsed_date = date.fromisoformat(text)
            return datetime(parsed_date.year, parsed_date.month, parsed_date.day, tzinfo=timezone.utc)
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def safe_relative_path(value: str) -> bool:
    normalized = value.replace("\\", "/")
    path = PurePosixPath(normalized)
    if path.is_absolute() or not path.parts:
        return False
    return all(part not in {"", ".", ".."} for part in path.parts)


def iter_strings(value: Any, path: str = "$") -> Iterable[Tuple[str, str]]:
    if isinstance(value, str):
        yield path, value
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from iter_strings(item, f"{path}[{index}]")
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from iter_strings(item, f"{path}.{key}")


def duplicate_values(values: Iterable[str]) -> List[str]:
    seen: Set[str] = set()
    duplicate: Set[str] = set()
    for value in values:
        if value in seen:
            duplicate.add(value)
        seen.add(value)
    return sorted(duplicate)


def source_cycle_ids(parent_by_id: Dict[str, str]) -> Set[str]:
    """Return all source IDs participating in a derived-from cycle."""
    cycle_members: Set[str] = set()
    visited: Set[str] = set()
    for start in sorted(parent_by_id):
        if start in visited:
            continue
        order: List[str] = []
        position: Dict[str, int] = {}
        current = start
        while current in parent_by_id and current not in visited:
            if current in position:
                cycle_members.update(order[position[current] :])
                break
            position[current] = len(order)
            order.append(current)
            current = parent_by_id[current]
        visited.update(order)
    return cycle_members


def validate_case(data: Any) -> List[Dict[str, str]]:
    out: List[Dict[str, str]] = []
    if not isinstance(data, dict):
        return [finding("error", "case.not_object", "$", "案件根节点必须是 JSON object。")]

    required = ["schema_version", "case_id", "mode", "goal", "property", "sources", "issues", "privacy"]
    for key in required:
        if key not in data:
            out.append(finding("error", "case.required", f"$.{key}", f"缺少必填字段 {key}。"))

    schema_version = data.get("schema_version")
    if schema_version not in SCHEMA_VERSIONS:
        out.append(
            finding(
                "error",
                "case.schema_version",
                "$.schema_version",
                f"schema_version 必须是 {sorted(SCHEMA_VERSIONS)} 之一。",
            )
        )

    workflow_track = data.get("workflow_track")
    if workflow_track not in (None, "") and workflow_track not in WORKFLOW_TRACKS:
        out.append(
            finding(
                "error",
                "case.workflow_track",
                "$.workflow_track",
                f"workflow_track 必须是 {sorted(WORKFLOW_TRACKS)} 之一。",
            )
        )
    if schema_version == "1.1" and workflow_track in (None, ""):
        out.append(
            finding(
                "warning",
                "case.workflow_track_missing",
                "$.workflow_track",
                "1.1 案件建议明确 quick-aid 或 case-loop，以控制输出复杂度。",
            )
        )

    case_id = data.get("case_id")
    if not is_nonempty_string(case_id) or not CASE_ID_RE.fullmatch(str(case_id)):
        out.append(
            finding(
                "error",
                "case.case_id",
                "$.case_id",
                "case_id 必须为 3-64 位小写字母、数字、下划线或连字符，且以字母或数字开头。",
            )
        )

    if data.get("mode") not in MODES:
        out.append(finding("error", "case.mode", "$.mode", f"mode 必须是 {sorted(MODES)} 之一。"))
    if not is_nonempty_string(data.get("goal")):
        out.append(finding("error", "case.goal", "$.goal", "goal 不能为空。"))

    last_updated = data.get("last_updated_at")
    if last_updated not in (None, "") and (not isinstance(last_updated, str) or parse_iso(last_updated) is None):
        out.append(finding("error", "case.last_updated_at", "$.last_updated_at", "last_updated_at 必须是 ISO 日期或日期时间。"))

    jurisdiction = data.get("jurisdiction")
    if jurisdiction is None:
        out.append(finding("warning", "jurisdiction.missing", "$.jurisdiction", "未记录司法辖区；涉及规则或期限时必须先核验。"))
    elif not isinstance(jurisdiction, dict):
        out.append(finding("error", "jurisdiction.type", "$.jurisdiction", "jurisdiction 必须是 object。"))
    else:
        verified = jurisdiction.get("rules_verified_on")
        official_sources = jurisdiction.get("official_sources", [])
        if not isinstance(official_sources, list) or any(not is_nonempty_string(item) for item in official_sources):
            out.append(finding("error", "jurisdiction.sources_type", "$.jurisdiction.official_sources", "official_sources 必须是非空字符串数组。"))
        if verified not in (None, ""):
            if not isinstance(verified, str) or parse_iso(verified) is None:
                out.append(finding("error", "jurisdiction.verified_date", "$.jurisdiction.rules_verified_on", "核验日期必须是 ISO 日期。"))
            if not isinstance(official_sources, list) or not official_sources:
                out.append(finding("warning", "jurisdiction.no_sources", "$.jurisdiction.official_sources", "已填写核验日期但没有记录权威来源。"))

    prop = data.get("property")
    if not isinstance(prop, dict):
        out.append(finding("error", "property.type", "$.property", "property 必须是 object。"))
    else:
        if not is_nonempty_string(prop.get("label")):
            out.append(finding("error", "property.label", "$.property.label", "property.label 不能为空。"))
        flag = prop.get("exact_address_in_share_copy")
        if not isinstance(flag, bool):
            out.append(finding("error", "property.share_flag", "$.property.exact_address_in_share_copy", "exact_address_in_share_copy 必须是 boolean。"))
        elif flag:
            out.append(finding("warning", "privacy.exact_address", "$.property.exact_address_in_share_copy", "分享版包含精确地址；确认收件方确有必要并人工复查。"))
        if prop.get("exact_address") and not prop.get("share_copy_label"):
            out.append(finding("warning", "privacy.no_share_label", "$.property.share_copy_label", "已保存精确地址但没有分享版房屋标签。"))

    source_ids: List[str] = []
    source_by_id: Dict[str, Dict[str, Any]] = {}
    path_to_ids: Dict[str, List[str]] = {}
    sources = data.get("sources")
    if not isinstance(sources, list):
        out.append(finding("error", "sources.type", "$.sources", "sources 必须是 array。"))
        sources = []

    for index, source in enumerate(sources):
        p = f"$.sources[{index}]"
        if not isinstance(source, dict):
            out.append(finding("error", "source.type", p, "每个 source 必须是 object。"))
            continue
        sid = source.get("id")
        if not is_nonempty_string(sid) or not SOURCE_ID_RE.fullmatch(str(sid)):
            out.append(finding("error", "source.id", f"{p}.id", "来源 ID 应为 SRC-001 这类格式。"))
        else:
            sid_text = str(sid)
            source_ids.append(sid_text)
            source_by_id.setdefault(sid_text, source)
        kind = source.get("kind")
        layer = source.get("layer")
        if kind not in KINDS:
            out.append(finding("error", "source.kind", f"{p}.kind", f"kind 必须是 {sorted(KINDS)} 之一。"))
        if layer not in LAYERS:
            out.append(finding("error", "source.layer", f"{p}.layer", f"layer 必须是 {sorted(LAYERS)} 之一。"))
        if not is_nonempty_string(source.get("provenance")):
            out.append(finding("error", "source.provenance", f"{p}.provenance", "必须记录来源。"))
        path_value = source.get("path")
        if not is_nonempty_string(path_value) or not safe_relative_path(str(path_value)):
            out.append(finding("error", "source.path", f"{p}.path", "path 必须是安全相对路径，不能包含绝对路径或 ..。"))
        else:
            path_to_ids.setdefault(str(path_value).replace("\\", "/"), []).append(str(sid or ""))
        sha = source.get("sha256")
        if sha not in (None, "") and (not isinstance(sha, str) or not SHA256_RE.fullmatch(sha)):
            out.append(finding("error", "source.sha256", f"{p}.sha256", "sha256 必须是 64 位小写十六进制，或留空。"))
        parent = source.get("derived_from")
        if layer == "original" and parent not in (None, ""):
            out.append(finding("warning", "source.original_has_parent", f"{p}.derived_from", "原件通常不应声明派生来源；确认层级是否填写错误。"))
        if layer in {"working", "share"} and not is_nonempty_string(parent):
            out.append(finding("warning", "source.derived_from", f"{p}.derived_from", "工作副本或分享件应记录 derived_from。"))
        ts = source.get("captured_or_received_at")
        if ts not in (None, "") and (not isinstance(ts, str) or parse_iso(ts) is None):
            out.append(finding("warning", "source.time", f"{p}.captured_or_received_at", "时间不是可解析的 ISO 日期或日期时间。"))

    for duplicate in duplicate_values(source_ids):
        out.append(finding("error", "source.duplicate_id", "$.sources", f"来源 ID 重复：{duplicate}。"))
    for path_value, ids in sorted(path_to_ids.items()):
        valid_ids = [item for item in ids if item]
        if len(valid_ids) > 1:
            out.append(finding("warning", "source.duplicate_path", "$.sources", f"多个来源 ID 使用同一路径 {path_value}：{', '.join(valid_ids)}。"))

    source_id_set = set(source_ids)
    parent_by_id: Dict[str, str] = {}
    for index, source in enumerate(sources):
        if not isinstance(source, dict):
            continue
        sid = source.get("id")
        parent = source.get("derived_from")
        if not is_nonempty_string(parent):
            continue
        if parent not in source_id_set:
            out.append(finding("error", "source.unknown_parent", f"$.sources[{index}].derived_from", f"找不到派生来源 {parent}。"))
            continue
        if sid == parent:
            out.append(finding("error", "source.self_parent", f"$.sources[{index}].derived_from", "来源不能派生自自身。"))
            continue
        if is_nonempty_string(sid):
            parent_by_id[str(sid)] = str(parent)
        parent_source = source_by_id.get(str(parent))
        child_layer = source.get("layer")
        parent_layer = parent_source.get("layer") if isinstance(parent_source, dict) else None
        if child_layer in LAYER_RANK and parent_layer in LAYER_RANK and LAYER_RANK[str(child_layer)] < LAYER_RANK[str(parent_layer)]:
            out.append(
                finding(
                    "error",
                    "source.layer_reversal",
                    f"$.sources[{index}].layer",
                    f"派生件层级 {child_layer} 不能比父来源 {parent_layer} 更接近原件。",
                )
            )
    cycles = source_cycle_ids(parent_by_id)
    if cycles:
        out.append(finding("error", "source.lineage_cycle", "$.sources", f"来源派生关系存在循环：{', '.join(sorted(cycles))}。"))

    issues = data.get("issues")
    issue_ids: List[str] = []
    if not isinstance(issues, list):
        out.append(finding("error", "issues.type", "$.issues", "issues 必须是 array。"))
        issues = []
    if not issues:
        out.append(finding("warning", "issues.empty", "$.issues", "当前没有问题记录；若为纯计划模式，请在报告中说明。"))

    for index, issue in enumerate(issues):
        p = f"$.issues[{index}]"
        if not isinstance(issue, dict):
            out.append(finding("error", "issue.type", p, "每个 issue 必须是 object。"))
            continue
        iid = issue.get("id")
        if not is_nonempty_string(iid) or not ISSUE_ID_RE.fullmatch(str(iid)):
            out.append(finding("error", "issue.id", f"{p}.id", "问题 ID 应为 ISS-001 这类格式。"))
        else:
            issue_ids.append(str(iid))
        if not is_nonempty_string(issue.get("area")):
            out.append(finding("error", "issue.area", f"{p}.area", "area 不能为空。"))
        if issue.get("category") not in CATEGORIES:
            out.append(finding("error", "issue.category", f"{p}.category", "category 不是支持的类别。"))
        observation = issue.get("observation")
        if not is_nonempty_string(observation):
            out.append(finding("error", "issue.observation", f"{p}.observation", "observation 不能为空。"))
        elif LEGAL_CERTAINTY_RE.search(str(observation)):
            out.append(finding("warning", "claim.legal_certainty", f"{p}.observation", "观察描述含确定性法律或责任结论，建议改为事实与待核验项。"))
        fact_type = issue.get("fact_type")
        urgency = issue.get("urgency")
        status = issue.get("status")
        confidence = issue.get("confidence", "unknown")
        if fact_type not in FACT_TYPES:
            out.append(finding("error", "issue.fact_type", f"{p}.fact_type", f"fact_type 必须是 {sorted(FACT_TYPES)} 之一。"))
        if urgency not in URGENCIES:
            out.append(finding("error", "issue.urgency", f"{p}.urgency", f"urgency 必须是 {sorted(URGENCIES)} 之一。"))
        if status not in STATUSES:
            out.append(finding("error", "issue.status", f"{p}.status", f"status 必须是 {sorted(STATUSES)} 之一。"))
        if confidence not in CONFIDENCES:
            out.append(finding("error", "issue.confidence", f"{p}.confidence", f"confidence 必须是 {sorted(CONFIDENCES)} 之一。"))

        coverage = issue.get("evidence_coverage")
        if coverage is None:
            if schema_version == "1.1":
                out.append(
                    finding(
                        "warning",
                        "coverage.missing",
                        f"{p}.evidence_coverage",
                        "1.1 问题建议记录六维覆盖，便于选择最小补证路径与关闭依据。",
                    )
                )
        elif not isinstance(coverage, dict):
            out.append(finding("error", "coverage.type", f"{p}.evidence_coverage", "evidence_coverage 必须是 object。"))
        else:
            for field in COVERAGE_FIELDS:
                state = coverage.get(field)
                if field not in coverage:
                    out.append(
                        finding(
                            "error",
                            "coverage.required",
                            f"{p}.evidence_coverage.{field}",
                            f"六维覆盖缺少 {field}。",
                        )
                    )
                elif state not in COVERAGE_STATES:
                    out.append(
                        finding(
                            "error",
                            "coverage.state",
                            f"{p}.evidence_coverage.{field}",
                            f"覆盖状态必须是 {sorted(COVERAGE_STATES)} 之一。",
                        )
                    )
            for field in sorted(set(coverage) - set(COVERAGE_FIELDS)):
                out.append(
                    finding(
                        "error",
                        "coverage.extra_field",
                        f"{p}.evidence_coverage.{field}",
                        "evidence_coverage 不接受未定义维度。",
                    )
                )
            valid_states = [coverage.get(field) for field in COVERAGE_FIELDS if coverage.get(field) in COVERAGE_STATES]
            if valid_states and all(state == "not-applicable" for state in valid_states):
                out.append(
                    finding(
                        "warning",
                        "coverage.all_not_applicable",
                        f"{p}.evidence_coverage",
                        "六个维度均标为 not-applicable；确认是否误用了该状态。",
                    )
                )
            if issue.get("status") == "resolved" and coverage.get("closure") != "confirmed":
                out.append(
                    finding(
                        "warning",
                        "coverage.resolved_without_closure",
                        f"{p}.evidence_coverage.closure",
                        "问题已标记 resolved，但 closure 尚未 confirmed。",
                    )
                )
            if issue.get("status") != "resolved" and coverage.get("closure") == "confirmed":
                out.append(
                    finding(
                        "warning",
                        "coverage.closure_before_resolved",
                        f"{p}.evidence_coverage.closure",
                        "问题尚未 resolved，但 closure 已 confirmed；确认状态是否需要更新。",
                    )
                )
            if data.get("mode") == "deposit-dispute" and coverage.get("itemization") == "not-applicable":
                out.append(
                    finding(
                        "warning",
                        "coverage.itemization_required",
                        f"{p}.evidence_coverage.itemization",
                        "押金逐项核对通常不能把 itemization 标为 not-applicable。",
                    )
                )

        refs = issue.get("source_refs")
        if not isinstance(refs, list):
            out.append(finding("error", "issue.source_refs", f"{p}.source_refs", "source_refs 必须是 array。"))
            refs = []
        elif len(refs) != len(set(str(item) for item in refs)):
            out.append(finding("warning", "issue.duplicate_source_ref", f"{p}.source_refs", "source_refs 包含重复项。"))
        for ref in refs:
            if ref not in source_id_set:
                out.append(finding("error", "issue.unknown_source", f"{p}.source_refs", f"引用了不存在的来源：{ref}。"))
        if fact_type in {"observed", "document-clause"} and not refs:
            out.append(finding("warning", "claim.no_source", f"{p}.source_refs", f"{fact_type} 记录没有来源。"))
        if fact_type == "inferred" and confidence == "high":
            out.append(finding("warning", "claim.inference_confidence", f"{p}.confidence", "推断不宜标为高置信，除非有专业检查或明确依据。"))

        gaps = issue.get("evidence_gaps")
        if not isinstance(gaps, list):
            out.append(finding("error", "issue.evidence_gaps", f"{p}.evidence_gaps", "evidence_gaps 必须是 array。"))
            gaps = []
        actions = issue.get("next_actions")
        if not isinstance(actions, list):
            out.append(finding("error", "issue.next_actions", f"{p}.next_actions", "next_actions 必须是 array。"))
            actions = []
        if urgency == "emergency" and not actions:
            out.append(finding("error", "safety.no_emergency_action", f"{p}.next_actions", "紧急问题必须包含安全行动。"))
        if urgency == "emergency" and actions:
            action_text = " ".join(str(item) for item in actions)
            if not re.search(r"离开|撤离|紧急|消防|燃气|报警|emergency|evacuate|leave", action_text, re.IGNORECASE):
                out.append(finding("warning", "safety.weak_emergency_action", f"{p}.next_actions", "紧急行动未明确离开危险或联系紧急或专业服务。"))

        requested = issue.get("requested_resolution")
        if not isinstance(requested, str):
            out.append(finding("error", "issue.requested_resolution", f"{p}.requested_resolution", "requested_resolution 必须是 string。"))
        elif not requested.strip():
            out.append(finding("warning", "issue.no_resolution", f"{p}.requested_resolution", "尚未写明希望对方确认或处理什么。"))
        elif LEGAL_CERTAINTY_RE.search(requested):
            out.append(finding("warning", "claim.legal_certainty", f"{p}.requested_resolution", "请求中含确定性法律结论或过度承诺。"))

        closure_refs = issue.get("closure_evidence_refs", [])
        if not isinstance(closure_refs, list):
            out.append(finding("error", "closure.refs_type", f"{p}.closure_evidence_refs", "closure_evidence_refs 必须是 array。"))
            closure_refs = []
        elif len(closure_refs) != len(set(str(item) for item in closure_refs)):
            out.append(finding("warning", "closure.duplicate_ref", f"{p}.closure_evidence_refs", "关闭依据包含重复来源。"))
        for ref in closure_refs:
            if ref not in source_id_set:
                out.append(finding("error", "closure.unknown_source", f"{p}.closure_evidence_refs", f"关闭依据引用了不存在的来源：{ref}。"))
        follow_up = issue.get("follow_up_on")
        if follow_up not in (None, "") and (not isinstance(follow_up, str) or parse_iso(follow_up) is None):
            out.append(finding("error", "closure.follow_up_date", f"{p}.follow_up_on", "follow_up_on 必须是 ISO 日期或日期时间。"))
        closed_at = issue.get("closed_at")
        if closed_at not in (None, "") and (not isinstance(closed_at, str) or parse_iso(closed_at) is None):
            out.append(finding("error", "closure.closed_at", f"{p}.closed_at", "closed_at 必须是 ISO 日期或日期时间。"))
        if status == "resolved":
            if not closure_refs:
                out.append(finding("warning", "closure.no_evidence", f"{p}.closure_evidence_refs", "问题标记为 resolved，但没有关闭依据。"))
            if gaps:
                out.append(finding("warning", "closure.open_gaps", f"{p}.evidence_gaps", "问题标记为 resolved，但仍保留证据缺口；确认是否确已关闭。"))
            if urgency == "emergency" and not closure_refs:
                out.append(finding("warning", "closure.emergency_unverified", p, "紧急问题不能仅凭状态字段关闭，应保留专业处置或复查依据。"))
        else:
            if closure_refs:
                out.append(finding("warning", "closure.refs_before_resolved", f"{p}.closure_evidence_refs", "问题尚未标记为 resolved，但已填写关闭依据；确认状态是否需要更新。"))
            if closed_at not in (None, ""):
                out.append(finding("warning", "closure.date_before_resolved", f"{p}.closed_at", "问题尚未 resolved，却填写了关闭时间。"))

    for duplicate in duplicate_values(issue_ids):
        out.append(finding("error", "issue.duplicate_id", "$.issues", f"问题 ID 重复：{duplicate}。"))

    communications = data.get("communications", [])
    communication_ids: List[str] = []
    if not isinstance(communications, list):
        out.append(finding("error", "communications.type", "$.communications", "communications 必须是 array。"))
    else:
        for index, item in enumerate(communications):
            p = f"$.communications[{index}]"
            if not isinstance(item, dict):
                out.append(finding("error", "communication.type", p, "沟通记录必须是 object。"))
                continue
            cid = item.get("id")
            if not is_nonempty_string(cid) or not COMM_ID_RE.fullmatch(str(cid)):
                out.append(finding("error", "communication.id", f"{p}.id", "沟通 ID 应为 COM-001 这类格式。"))
            else:
                communication_ids.append(str(cid))
            if item.get("direction") not in DIRECTIONS:
                out.append(finding("error", "communication.direction", f"{p}.direction", f"direction 必须是 {sorted(DIRECTIONS)} 之一。"))
            if not is_nonempty_string(item.get("channel")):
                out.append(finding("warning", "communication.channel", f"{p}.channel", "沟通渠道为空。"))
            if not is_nonempty_string(item.get("summary")):
                out.append(finding("warning", "communication.summary", f"{p}.summary", "沟通摘要为空。"))
            ref = item.get("source_ref")
            if ref not in (None, "") and ref not in source_id_set:
                out.append(finding("error", "communication.unknown_source", f"{p}.source_ref", f"找不到沟通来源 {ref}。"))
            dt = item.get("date")
            if not is_nonempty_string(dt) or parse_iso(str(dt)) is None:
                out.append(finding("warning", "communication.date", f"{p}.date", "沟通日期不是可解析的 ISO 日期或日期时间。"))
    for duplicate in duplicate_values(communication_ids):
        out.append(finding("error", "communication.duplicate_id", "$.communications", f"沟通 ID 重复：{duplicate}。"))

    timeline = data.get("timeline")
    if timeline is not None:
        if not isinstance(timeline, dict):
            out.append(finding("error", "timeline.type", "$.timeline", "timeline 必须是 object。"))
        else:
            parsed: Dict[str, datetime] = {}
            for key in ("tenancy_start", "inspection_date", "handover_date", "response_deadline"):
                value = timeline.get(key)
                if value in (None, ""):
                    continue
                if not isinstance(value, str) or parse_iso(value) is None:
                    out.append(finding("error", "timeline.date", f"$.timeline.{key}", "必须是 ISO 日期或日期时间。"))
                else:
                    parsed[key] = parse_iso(value)  # type: ignore[assignment]
            if "tenancy_start" in parsed and "inspection_date" in parsed and parsed["inspection_date"] < parsed["tenancy_start"]:
                out.append(finding("warning", "timeline.order", "$.timeline.inspection_date", "检查日期早于租期开始；确认是否为签约前检查。"))
            if "handover_date" in parsed and "response_deadline" in parsed and parsed["response_deadline"] < parsed["handover_date"]:
                out.append(finding("warning", "timeline.deadline_order", "$.timeline.response_deadline", "回复期限早于交接日期，请核对。"))

    privacy = data.get("privacy")
    if not isinstance(privacy, dict):
        out.append(finding("error", "privacy.type", "$.privacy", "privacy 必须是 object。"))
    else:
        redactions = privacy.get("share_copy_redactions")
        if not isinstance(redactions, list) or any(not is_nonempty_string(item) for item in redactions):
            out.append(finding("error", "privacy.redactions", "$.privacy.share_copy_redactions", "share_copy_redactions 必须是非空字符串数组。"))
            redactions = []
        consent = privacy.get("consent_to_send")
        if not isinstance(consent, bool):
            out.append(finding("error", "privacy.consent", "$.privacy.consent_to_send", "consent_to_send 必须是 boolean。"))
        elif consent and not redactions:
            out.append(finding("warning", "privacy.consent_without_redaction_plan", "$.privacy", "已同意发送但没有分享版隐私处理计划。"))

    for path, text in iter_strings(data):
        if LEGAL_CERTAINTY_RE.search(text) and not path.endswith(".observation") and not path.endswith(".requested_resolution"):
            out.append(finding("warning", "claim.legal_certainty", path, "文本含确定性法律或责任结论，建议改为待核验表达。"))

    return out


def summarize(findings: List[Dict[str, str]]) -> Dict[str, int]:
    return {
        "errors": sum(item["level"] == "error" for item in findings),
        "warnings": sum(item["level"] == "warning" for item in findings),
        "total": len(findings),
    }


def load_json(path: str) -> Any:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="校验住宅租赁证据闭环案件 JSON。")
    parser.add_argument("--case", required=True, help="案件 JSON 路径")
    parser.add_argument("--format", choices=("text", "json"), default="text")
    parser.add_argument("--strict", action="store_true", help="把警告也视为失败")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        data = load_json(args.case)
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        payload = {"ok": False, "fatal": str(exc)}
        print(json.dumps(payload, ensure_ascii=False, indent=2), file=sys.stderr)
        return 2

    findings = validate_case(data)
    counts = summarize(findings)
    ok = counts["errors"] == 0 and (not args.strict or counts["warnings"] == 0)
    if args.format == "json":
        print(json.dumps({"ok": ok, "summary": counts, "findings": findings}, ensure_ascii=False, indent=2))
    else:
        for item in findings:
            print(f"[{item['level'].upper()}] {item['code']} {item['path']} — {item['message']}")
        print(f"SUMMARY errors={counts['errors']} warnings={counts['warnings']} total={counts['total']} ok={str(ok).lower()}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
