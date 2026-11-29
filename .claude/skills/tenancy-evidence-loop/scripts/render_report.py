#!/usr/bin/env python3
"""Render a structured tenancy evidence case into a brief or full report.

The renderer can create a risk-reduced share copy. Automated text redaction is
conservative and never replaces a final human review of images and attachments.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
from collections import Counter
from pathlib import Path, PurePosixPath
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import validate_case as case_validator
from markdown_safety import assert_markdown_output_safe, markdown_inline, markdown_table_cell

PHONE_RE = re.compile(r"(?<!\d)(?:\+?\d[\d\s()\-]{7,}\d)(?!\d)")
EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")
LONG_ID_RE = re.compile(r"(?<!\d)\d{15,18}[0-9Xx]?(?!\d)")
ACCOUNT_RE = re.compile(r"(?<!\d)\d{12,24}(?!\d)")
IP_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
ACCESS_CODE_RE = re.compile(
    r"(?i)(门禁码|门锁码|开门码|取件码|access\s*code|door\s*code)\s*[:：]?\s*[A-Za-z0-9#*\-]{4,16}"
)
CONTACT_ID_RE = re.compile(r"(?i)(微信号|微信|wechat|qq)\s*[:：]?\s*[A-Za-z0-9_\-]{4,32}")

FACT_LABELS = {
    "observed": "可直接观察",
    "user-reported": "用户陈述",
    "document-clause": "文件条款",
    "inferred": "推断",
    "unknown": "未知",
}
URGENCY_LABELS = {
    "emergency": "紧急",
    "urgent": "尽快",
    "routine": "常规",
    "cosmetic": "外观",
    "unknown": "待分级",
}
MODE_LABELS = {
    "move-in": "入住交接",
    "move-out": "退租交接",
    "repair": "维修留痕",
    "deposit-dispute": "押金争议",
}
COVERAGE_LABELS = {
    "current_state": "当前状态",
    "baseline": "入住基线",
    "time_anchor": "时间锚点",
    "notice": "通知回应",
    "itemization": "拆项依据",
    "closure": "关闭复查",
}
COVERAGE_STATE_LABELS = {
    "confirmed": "已确认",
    "partial": "部分",
    "missing": "缺失",
    "not-applicable": "不适用",
    "unknown": "未知",
}
MODE_COVERAGE_PRIORITY = {
    "move-in": ("current_state", "time_anchor", "baseline", "notice", "itemization", "closure"),
    "move-out": ("baseline", "current_state", "time_anchor", "itemization", "notice", "closure"),
    "repair": ("current_state", "time_anchor", "notice", "baseline", "itemization", "closure"),
    "deposit-dispute": ("itemization", "baseline", "current_state", "time_anchor", "notice", "closure"),
}


def load_json(path: str) -> Any:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as handle:
        handle.write(text)
        temp_name = handle.name
    os.replace(temp_name, path)


def protected_text(value: Any, share_copy: bool, exact_values: Iterable[str] = (), empty: str = "") -> str:
    """Apply privacy redaction before context-specific Markdown encoding."""

    text = str(value if value not in (None, "") else empty)
    return redact_text(text, exact_values) if share_copy else text


def md_text(value: Any, share_copy: bool = False, exact_values: Iterable[str] = (), empty: str = "") -> str:
    """Render untrusted data as literal inline Markdown text."""

    return markdown_inline(protected_text(value, share_copy, exact_values, empty), empty=empty)


def md_cell(value: Any, share_copy: bool = False, exact_values: Iterable[str] = (), empty: str = "—") -> str:
    """Render untrusted data as a literal Markdown table cell."""

    return markdown_table_cell(protected_text(value, share_copy, exact_values, empty), empty=empty)


def join_items(value: Any, empty: str = "—") -> str:
    if not isinstance(value, list) or not value:
        return empty
    return "；".join(str(item).strip() for item in value if str(item).strip()) or empty


def redact_text(text: str, exact_values: Iterable[str] = ()) -> str:
    result = text
    for value in sorted({item for item in exact_values if item}, key=len, reverse=True):
        result = result.replace(value, "[已隐藏精确地址]")
    result = EMAIL_RE.sub("[已隐藏邮箱]", result)
    result = ACCESS_CODE_RE.sub("[已隐藏门禁码]", result)
    result = CONTACT_ID_RE.sub("[已隐藏私人账号]", result)
    result = IP_RE.sub("[已隐藏网络地址]", result)
    result = ACCOUNT_RE.sub("[已隐藏账户号]", result)
    result = LONG_ID_RE.sub("[已隐藏证件或长号码]", result)
    result = PHONE_RE.sub("[已隐藏电话]", result)
    return result


def source_display_path(source: Dict[str, Any], share_copy: bool, exact_values: Iterable[str]) -> str:
    raw = str(source.get("path") or "未记录路径").replace("\\", "/")
    if share_copy:
        raw = PurePosixPath(raw).name or "已隐藏路径"
    return protected_text(raw, share_copy, exact_values)


def manifest_index(manifest: Optional[Dict[str, Any]]) -> Dict[str, str]:
    if not isinstance(manifest, dict):
        return {}
    files = manifest.get("files", [])
    if not isinstance(files, list):
        return {}
    index: Dict[str, str] = {}
    for item in files:
        if not isinstance(item, dict):
            continue
        path = item.get("relative_path")
        sha = item.get("sha256")
        if isinstance(path, str) and isinstance(sha, str):
            index[path.replace("\\", "/")] = sha
    return index


def resolve_sha(source: Dict[str, Any], index: Dict[str, str]) -> str:
    direct = source.get("sha256")
    if isinstance(direct, str) and direct:
        return direct
    path = str(source.get("path") or "").replace("\\", "/")
    candidates = [path]
    if path.startswith("input/"):
        candidates.append(path[len("input/") :])
    candidates.append(PurePosixPath(path).name)
    for candidate in candidates:
        if candidate in index:
            return index[candidate]
    return ""


def issue_source_refs(issue: Dict[str, Any]) -> str:
    refs = issue.get("source_refs", [])
    return ", ".join(str(item) for item in refs) if isinstance(refs, list) and refs else "暂无"


def coverage_state(issue: Dict[str, Any], field: str) -> str:
    coverage = issue.get("evidence_coverage")
    if not isinstance(coverage, dict):
        return "unknown"
    value = str(coverage.get(field) or "unknown")
    return value if value in COVERAGE_STATE_LABELS else "unknown"


def next_evidence_move(issue: Dict[str, Any], mode: str) -> str:
    """Return one smallest, high-value evidence move for the issue."""

    if issue.get("urgency") == "emergency" and issue.get("status") != "resolved":
        return "先离开危险区域并联系当地紧急或合格专业服务；安全后只记录时间线与处置结果"

    hints = {
        "current_state": "补一组同位置的全景—位置—细节—尺度记录，固定当前可见状态",
        "baseline": "找入住清单或入住时同角度材料，确认此前状态；没有就明确标为缺失",
        "time_anchor": "补能核对日期与先后顺序的原始记录、元数据或消息时间戳",
        "notice": "发送中性逐项通知并保留送达、回复或未回复记录",
        "itemization": "请求逐项金额、数量、单价、计算方式、处理依据与对应凭证",
        "closure": "补维修完成单或同角度复查，并取得可核对的书面关闭确认",
    }
    priority = MODE_COVERAGE_PRIORITY.get(mode, MODE_COVERAGE_PRIORITY["repair"])
    for field in priority:
        state = coverage_state(issue, field)
        if state in {"missing", "unknown", "partial"}:
            prefix = "补强：" if state == "partial" else ""
            return prefix + hints[field]

    gaps = issue.get("evidence_gaps", [])
    if isinstance(gaps, list):
        for gap in gaps:
            text = str(gap).strip()
            if text:
                return text
    if issue.get("status") == "resolved":
        return "保留关闭依据和旧版本；出现新变化时重新打开该问题"
    return "确认处理结果、下一次跟进时间和书面关闭条件"


def top_actions(issues: List[Dict[str, Any]], mode: str, limit: int = 3) -> List[str]:
    """Select concrete actions without dumping every issue action on the user."""

    ordered = sorted(
        issues,
        key=lambda item: {
            "emergency": 0,
            "urgent": 1,
            "routine": 2,
            "cosmetic": 3,
            "unknown": 4,
        }.get(str(item.get("urgency")), 5),
    )
    actions: List[str] = []
    for issue in ordered:
        if issue.get("status") == "resolved":
            continue
        raw_actions = issue.get("next_actions", [])
        if isinstance(raw_actions, list):
            for raw in raw_actions:
                text = str(raw).strip()
                if text and text not in actions:
                    actions.append(text)
                    if len(actions) >= limit:
                        return actions
        move = next_evidence_move(issue, mode)
        if move and move not in actions:
            actions.append(move)
            if len(actions) >= limit:
                return actions
    fallbacks = [
        shortest_path(mode, issues),
        "把已有租约、清单、照片、消息和票据按来源登记，不修改原件",
        "把要发出的正文、收件人、附件和隐私暴露先做预览，确认后再执行",
    ]
    for fallback in fallbacks:
        if fallback not in actions:
            actions.append(fallback)
        if len(actions) >= limit:
            break
    return actions[:limit]


def closure_state(issue: Dict[str, Any]) -> str:
    urgency = str(issue.get("urgency") or "unknown")
    status = str(issue.get("status") or "unknown")
    refs = issue.get("source_refs", []) if isinstance(issue.get("source_refs", []), list) else []
    gaps = issue.get("evidence_gaps", []) if isinstance(issue.get("evidence_gaps", []), list) else []
    closure_refs = issue.get("closure_evidence_refs", []) if isinstance(issue.get("closure_evidence_refs", []), list) else []
    if urgency == "emergency" and status != "resolved":
        return "安全优先"
    if status == "resolved":
        if closure_refs and not gaps:
            return "已关闭"
        if closure_refs:
            return "已解决·待清缺口"
        return "已解决·待关闭依据"
    if not refs:
        return "待建档"
    if status == "scheduled":
        return "已安排·待复查"
    if status == "notified":
        return "已通知·待回应"
    if status == "disputed":
        return "争议中·待逐项核对"
    if status == "open":
        return "待补证" if gaps else "已建档·待通知"
    return "待确认"


def closure_condition(issue: Dict[str, Any]) -> str:
    status = str(issue.get("status") or "unknown")
    gaps = issue.get("evidence_gaps", []) if isinstance(issue.get("evidence_gaps", []), list) else []
    requested = str(issue.get("requested_resolution") or "").strip()
    if status == "resolved":
        if gaps:
            return "解释或清理剩余缺口并保留关闭依据"
        return "保留关闭依据与旧版本"
    if requested:
        return requested
    if gaps:
        return "补齐会改变判断的材料"
    return "确认处理结果并留书面记录"


def shortest_path(mode: str, issues: List[Dict[str, Any]]) -> str:
    emergencies = [item for item in issues if item.get("urgency") == "emergency" and item.get("status") != "resolved"]
    if emergencies:
        return "先离开危险区域并联系当地紧急或专业服务；安全后再记录时间线。"
    if mode == "deposit-dispute":
        return "把总扣款拆成独立项目；逐项对照入住基线、退租状态、计算方式和实际凭证。"
    if mode == "move-in":
        return "按房间补齐全景—位置—细节—尺度，形成补充清单并请求书面确认。"
    if mode == "move-out":
        return "复用入住角度完成退租对照，逐项确认钥匙、门卡、表计、清洁和物品。"
    if mode == "repair":
        return "固定当前状态和通知时间，明确检查安排；维修后同角度复查并记录关闭依据。"
    return "先建立来源清单，再逐项补齐证据缺口和下一步。"


def high_priority_gaps(issues: List[Dict[str, Any]], limit: int = 3) -> List[str]:
    ordered = sorted(
        issues,
        key=lambda item: {"emergency": 0, "urgent": 1, "routine": 2, "cosmetic": 3, "unknown": 4}.get(str(item.get("urgency")), 5),
    )
    gaps: List[str] = []
    for issue in ordered:
        for gap in issue.get("evidence_gaps", []) if isinstance(issue.get("evidence_gaps", []), list) else []:
            text = str(gap).strip()
            if text and text not in gaps:
                gaps.append(text)
                if len(gaps) >= limit:
                    return gaps
    return gaps


def emergency_lines(issues: List[Dict[str, Any]], share_copy: bool, exact_values: Iterable[str]) -> List[str]:
    emergency = [item for item in issues if item.get("urgency") == "emergency" and item.get("status") != "resolved"]
    if not emergency:
        return []
    actions: List[str] = []
    for item in emergency:
        for action in item.get("next_actions", []) if isinstance(item.get("next_actions", []), list) else []:
            text = protected_text(action, share_copy, exact_values).strip()
            if text and text not in actions:
                actions.append(text)
    lines = ["## 安全优先", ""]
    if actions:
        for index, action in enumerate(actions[:4], start=1):
            lines.append(f"{index}. {md_text(action)}")
    else:
        lines.append("1. 立即离开可能危险的区域，在安全位置联系当地紧急服务、物业或合格专业人员。")
    lines.append("")
    lines.append("> 不要为了继续拍摄而靠近、触摸、开关设备或返回测试。安全处置完成后再整理普通证据。")
    lines.append("")
    return lines


def render_brief(data: Dict[str, Any], share_copy: bool) -> str:
    """Render a first-turn action card with a strict three-action budget."""

    issues = [item for item in data.get("issues", []) if isinstance(item, dict)]
    prop = data.get("property") if isinstance(data.get("property"), dict) else {}
    exact_values = [str(prop.get("exact_address") or "")]
    private_label = str(prop.get("label") or "未命名房屋")
    share_label = str(prop.get("share_copy_label") or "房屋")
    if share_copy and not prop.get("exact_address_in_share_copy"):
        exact_values.append(private_label)
        property_label = share_label
    else:
        property_label = private_label

    mode = str(data.get("mode") or "unknown")
    track = str(data.get("workflow_track") or "quick-aid")
    actions = [protected_text(item, share_copy, exact_values) for item in top_actions(issues, mode, 3)]
    active = [item for item in issues if item.get("status") != "resolved"]
    ordered = sorted(
        active,
        key=lambda item: {"emergency": 0, "urgent": 1, "routine": 2, "cosmetic": 3, "unknown": 4}.get(str(item.get("urgency")), 5),
    )
    privacy = data.get("privacy") if isinstance(data.get("privacy"), dict) else {}
    lines: List[str] = [
        f"# {md_text(property_label, share_copy, exact_values, empty='房屋')}｜租房证据快速行动卡",
        "",
        f"> 模式：{md_text(MODE_LABELS.get(mode, mode))}；工作轨：{md_text(track)}；案件：{md_text(data.get('case_id'), empty='未编号')}",
        "",
    ]
    lines.extend(emergency_lines(issues, share_copy, exact_values))
    lines.extend(
        [
            "## 现在先做的三件事",
            "",
        ]
    )
    for index, action in enumerate(actions, start=1):
        lines.append(f"{index}. {md_text(action)}")
    lines.extend(["", "## 最小补证路径", "", "| 问题 | 当前阶段 | 下一份最值钱的材料 |", "|---|---|---|"])
    if not ordered:
        lines.append("| 现场准备 | 计划模式 | 按房间完成全景—位置—细节—尺度，并记录钥匙、门卡、表计与双方确认 |")
    else:
        for item in ordered[:3]:
            lines.append(
                "| {issue} | {state} | {move} |".format(
                    issue=md_cell(f"{item.get('id', '—')} {item.get('area', '')}", share_copy, exact_values),
                    state=md_cell(closure_state(item)),
                    move=md_cell(next_evidence_move(item, mode), share_copy, exact_values),
                )
            )
    lines.extend(["", "## 已确认与待核验", ""])
    bound = sum(bool(item.get("source_refs")) for item in issues)
    lines.append(f"- 已有来源绑定：{md_text(bound)} / {md_text(len(issues))} 个问题。")
    high_gaps = high_priority_gaps(issues, 3)
    lines.append(f"- 关键缺口：{md_text(join_items(high_gaps), share_copy, exact_values, empty='暂无登记；仍需人工复核完整性')}。")
    jurisdiction = data.get("jurisdiction") if isinstance(data.get("jurisdiction"), dict) else {}
    verified = jurisdiction.get("rules_verified_on")
    lines.append(f"- 当地规则：{md_text(verified or '未核验')}；涉及期限、押金或录音时先核验地区与日期。")

    requests = [
        protected_text(item.get("requested_resolution"), share_copy, exact_values).strip()
        for item in ordered
        if str(item.get("requested_resolution") or "").strip()
    ]
    lines.extend(["", "## 可复制沟通稿", ""])
    lines.append("您好。为便于双方准确交接，我正在按问题逐项整理当前状态和对应材料。")
    if requests:
        lines.append(f"烦请先书面确认：{md_text(requests[0])}")
    else:
        lines.append("烦请书面确认已收到清单，并告知还需补充的材料、处理安排和预计时间。")
    lines.append("以上仅为当前可核对记录，尚未确认原因或责任；发送前我会只附必要的分享副本。")
    lines.extend(["", "## 边界与确认", ""])
    lines.append("- 原件保持只读；图片、文字识别、元数据和哈希均不能单独证明责任或法律效力。")
    lines.append("- 分享版自动处理后仍需人工检查图片背景、二维码、文件名和第三方信息。")
    lines.append(
        "- 外部动作："
        + (
            "字段显示用户已同意当前发送动作，但收件人、正文和附件变化后必须重新确认。"
            if privacy.get("consent_to_send")
            else "尚未获得发送、提交、预约、删除或覆盖确认。"
        )
    )
    lines.append("")
    output = "\n".join(lines)
    assert_markdown_output_safe(output)
    return output


def render(data: Dict[str, Any], manifest: Optional[Dict[str, Any]], share_copy: bool) -> str:
    issues = [item for item in data.get("issues", []) if isinstance(item, dict)]
    sources = [item for item in data.get("sources", []) if isinstance(item, dict)]
    prop = data.get("property") if isinstance(data.get("property"), dict) else {}
    exact_values = [str(prop.get("exact_address") or "")]
    private_label = str(prop.get("label") or "未命名房屋")
    share_label = str(prop.get("share_copy_label") or "房屋")
    if share_copy and not prop.get("exact_address_in_share_copy"):
        exact_values.append(private_label)
        property_label = share_label
    else:
        property_label = private_label

    jurisdiction = data.get("jurisdiction") if isinstance(data.get("jurisdiction"), dict) else {}
    verified = jurisdiction.get("rules_verified_on") or "未核验"
    official_sources = jurisdiction.get("official_sources", []) if isinstance(jurisdiction.get("official_sources", []), list) else []
    index = manifest_index(manifest)
    case_id = md_text(data.get("case_id", "未编号"), empty="未编号")
    mode = str(data.get("mode") or "unknown")
    goal = md_text(data.get("goal", ""), share_copy, exact_values)
    last_updated = data.get("last_updated_at") or "未记录"
    workflow_track = data.get("workflow_track") or "case-loop"

    lines: List[str] = [
        f"# {md_text(property_label, share_copy, exact_values, empty='未命名房屋')}｜{md_text(MODE_LABELS.get(mode, mode))}证据闭环报告",
        "",
        f"> 案件编号：{case_id}  ",
        f"> 数据更新时间：{md_text(last_updated, empty='未记录')}  ",
        f"> 生成类型：{'风险降低分享版（仍需人工复查）' if share_copy else '私有工作版'}  ",
        f"> 工作轨：{md_text(workflow_track)}  ",
        f"> 地区规则核验：{md_text(verified, empty='未核验')}",
        "",
    ]

    lines.extend(emergency_lines(issues, share_copy, exact_values))

    state_counts = Counter(closure_state(item) for item in issues)
    state_summary = "；".join(f"{key} {value}" for key, value in sorted(state_counts.items())) if state_counts else "尚未登记具体问题"
    gaps = [protected_text(item, share_copy, exact_values) for item in high_priority_gaps(issues)]
    confirmed = [item for item in issues if item.get("source_refs")]
    lines.extend(
        [
            "## 先看这一页",
            "",
            f"- **目标：** {goal or '待确认'}",
            f"- **紧急风险：** {'存在未关闭的紧急信号，先看上方安全行动' if any(item.get('urgency') == 'emergency' and item.get('status') != 'resolved' for item in issues) else '未发现明确紧急信号；仅凭现有材料不能确认绝对安全'}",
            f"- **闭环概况：** {md_text(state_summary)}",
            f"- **已建档：** {len(confirmed)} / {len(issues)} 个问题有来源绑定",
            f"- **最大缺口：** {md_text('；'.join(gaps), empty='当前没有登记关键缺口；仍需人工复核完整性')}",
            f"- **最短行动路径：** {shortest_path(mode, issues)}",
            f"- **外部动作：** {'案件字段显示已同意当前发送动作，但实际发送前仍应复核展示内容' if isinstance(data.get('privacy'), dict) and data['privacy'].get('consent_to_send') else '尚未获得发送、提交、预约、删除或覆盖确认'}",
            "",
        ]
    )

    three_actions = [protected_text(item, share_copy, exact_values) for item in top_actions(issues, mode, 3)]
    lines.extend(["## 现在先做的三件事", ""])
    for index_number, action in enumerate(three_actions, start=1):
        lines.append(f"{index_number}. {md_text(action)}")
    lines.append("")

    lines.extend(
        [
            "## 六维覆盖与最小补证路径",
            "",
            "| ID | 当前状态 | 入住基线 | 时间锚点 | 通知回应 | 拆项依据 | 关闭复查 | 下一份最值钱的材料 |",
            "|---|---|---|---|---|---|---|---|",
        ]
    )
    if not issues:
        lines.append("| — | 未知 | 未知 | 未知 | 未知 | 不适用 | 缺失 | 先按房间建立当前状态和交接时间线 |")
    else:
        for item in issues:
            lines.append(
                "| {iid} | {current} | {baseline} | {time} | {notice} | {itemization} | {closure} | {move} |".format(
                    iid=md_cell(item.get("id")),
                    current=md_cell(COVERAGE_STATE_LABELS[coverage_state(item, "current_state")]),
                    baseline=md_cell(COVERAGE_STATE_LABELS[coverage_state(item, "baseline")]),
                    time=md_cell(COVERAGE_STATE_LABELS[coverage_state(item, "time_anchor")]),
                    notice=md_cell(COVERAGE_STATE_LABELS[coverage_state(item, "notice")]),
                    itemization=md_cell(COVERAGE_STATE_LABELS[coverage_state(item, "itemization")]),
                    closure=md_cell(COVERAGE_STATE_LABELS[coverage_state(item, "closure")]),
                    move=md_cell(next_evidence_move(item, mode), share_copy, exact_values),
                )
            )
    lines.extend(
        [
            "",
            "> 六维覆盖用于导航补证与关闭，不是胜诉概率、责任分数或证据真实性评分。每次只优先补一项最可能改变判断或推进处理的材料。",
            "",
        ]
    )

    lines.extend(["## 闭环看板", "", "| ID | 当前阶段 | 关闭条件 | 跟进日期 | 关闭依据 |", "|---|---|---|---|---|"])
    if not issues:
        lines.append("| — | 计划模式 | 建立首个问题与来源 | — | — |")
    else:
        for item in issues:
            closure_refs = join_items(item.get("closure_evidence_refs"))
            lines.append(
                "| {iid} | {state} | {condition} | {follow} | {refs} |".format(
                    iid=md_cell(item.get("id")),
                    state=md_cell(closure_state(item)),
                    condition=md_cell(closure_condition(item), share_copy, exact_values),
                    follow=md_cell(item.get("follow_up_on") or "—"),
                    refs=md_cell(closure_refs),
                )
            )
    lines.append("")

    lines.extend(
        [
            "## 问题—证据—缺口—行动矩阵",
            "",
            "| ID | 区域/事项 | 中性观察或主张 | 事实层级 | 来源 | 紧急度 | 证据缺口 | 希望的解决 | 下一步 |",
            "|---|---|---|---|---|---|---|---|---|",
        ]
    )
    if not issues:
        lines.append("| — | 全屋 | 尚未登记具体问题，当前为检查计划模式 | 未知 | 暂无 | 待分级 | 需要按房间建立基线 | 完成清单与双方确认 | 全景—位置—细节—尺度拍摄；记录钥匙和表计 |")
    else:
        for item in issues:
            lines.append(
                "| {iid} | {area} | {obs} | {fact} | {refs} | {urgency} | {gaps} | {request} | {actions} |".format(
                    iid=md_cell(item.get("id")),
                    area=md_cell(item.get("area"), share_copy, exact_values),
                    obs=md_cell(item.get("observation"), share_copy, exact_values),
                    fact=md_cell(FACT_LABELS.get(str(item.get("fact_type")), item.get("fact_type"))),
                    refs=md_cell(issue_source_refs(item)),
                    urgency=md_cell(URGENCY_LABELS.get(str(item.get("urgency")), item.get("urgency"))),
                    gaps=md_cell(join_items(item.get("evidence_gaps")), share_copy, exact_values),
                    request=md_cell(item.get("requested_resolution"), share_copy, exact_values),
                    actions=md_cell(join_items(item.get("next_actions")), share_copy, exact_values),
                )
            )
    lines.append("")

    timeline = data.get("timeline") if isinstance(data.get("timeline"), dict) else {}
    communications = [item for item in data.get("communications", []) if isinstance(item, dict)]
    timeline_rows: List[Tuple[str, str, str, str]] = []
    for key, label in (
        ("tenancy_start", "租期开始"),
        ("inspection_date", "检查或拍摄"),
        ("handover_date", "计划或实际交接"),
        ("response_deadline", "回复期限"),
    ):
        if timeline.get(key):
            pending = "以合同或当前权威规则核验" if key == "response_deadline" and verified == "未核验" else "—"
            timeline_rows.append((str(timeline[key]), label, "案件记录", pending))
    for item in issues:
        if item.get("follow_up_on"):
            timeline_rows.append((str(item["follow_up_on"]), f"{item.get('id')} 跟进或复查", issue_source_refs(item), "根据新材料更新状态"))
        if item.get("closed_at"):
            timeline_rows.append((str(item["closed_at"]), f"{item.get('id')} 记录关闭", join_items(item.get("closure_evidence_refs")), "保留关闭依据与旧版本"))
    for item in communications:
        timeline_rows.append(
            (
                str(item.get("date", "")),
                item.get("summary", ""),
                str(item.get("source_ref") or item.get("channel") or "沟通记录"),
                "完整原记录仍应保留" if not item.get("source_ref") else "—",
            )
        )
    lines.extend(["## 时间线", "", "| 日期时间 | 事件 | 来源 | 仍待确认 |", "|---|---|---|---|"])
    if not timeline_rows:
        lines.append("| — | 尚未建立时间线 | — | 补充关键日期 |")
    else:
        for row in sorted(timeline_rows, key=lambda value: value[0]):
            lines.append("| {} | {} | {} | {} |".format(md_cell(row[0]), md_cell(row[1], share_copy, exact_values), md_cell(row[2]), md_cell(row[3])))
    lines.append("")

    source_to_issues: Dict[str, List[str]] = {str(item.get("id")): [] for item in sources}
    for item in issues:
        all_refs = list(item.get("source_refs", [])) + list(item.get("closure_evidence_refs", []))
        for ref in all_refs:
            source_to_issues.setdefault(str(ref), []).append(str(item.get("id", "")))
    lines.extend(
        [
            "## 证据索引与完整性",
            "",
            "| 来源 ID | 类型 | 层级 | 文件或记录 | SHA-256 | 关联问题 | 备注 |",
            "|---|---|---|---|---|---|---|",
        ]
    )
    if not sources:
        lines.append("| — | — | — | 暂无材料 | 未计算 | — | 先按拍摄计划建立来源 |")
    else:
        for source in sources:
            sid = str(source.get("id", ""))
            sha = resolve_sha(source, index)
            sha_display = sha if sha else "未计算"
            if share_copy and sha:
                sha_display = sha[:16] + "…"
            notes = source.get("notes") or source.get("provenance") or ""
            lines.append(
                "| {sid} | {kind} | {layer} | {path} | {sha} | {issues} | {notes} |".format(
                    sid=md_cell(sid),
                    kind=md_cell(source.get("kind")),
                    layer=md_cell(source.get("layer")),
                    path=md_cell(source_display_path(source, share_copy, exact_values)),
                    sha=md_cell(sha_display),
                    issues=md_cell(", ".join(sorted(set(source_to_issues.get(sid, [])))) or "—"),
                    notes=md_cell(notes, share_copy, exact_values),
                )
            )
    lines.extend(
        [
            "",
            "> SHA-256 相同只能说明文件字节相同；不能单独证明拍摄者、地点、内容真伪、责任或法律效力。工作副本和分享件应保留 `derived_from` 关系。",
            "",
        ]
    )

    action_items: List[str] = []
    for item in sorted(issues, key=lambda value: {"emergency": 0, "urgent": 1, "routine": 2, "cosmetic": 3, "unknown": 4}.get(str(value.get("urgency")), 5)):
        if item.get("status") == "resolved":
            continue
        for action in item.get("next_actions", []) if isinstance(item.get("next_actions", []), list) else []:
            text = protected_text(action, share_copy, exact_values).strip()
            if text and text not in action_items:
                action_items.append(text)
    lines.extend(["## 下一步行动", "", "### 今天", ""])
    if action_items:
        for index_number, action in enumerate(action_items[:5], start=1):
            lines.append(f"{index_number}. {md_text(action)}")
    else:
        lines.extend(
            [
                "1. 确认交接目标、关键日期和司法辖区。",
                "2. 按房间拍全景、位置关系、细节与尺度，并记录钥匙、门卡和表计。",
                "3. 把租约、清单、消息和票据按来源 ID 登记。",
            ]
        )
    requests = [protected_text(item.get("requested_resolution"), share_copy, exact_values).strip() for item in issues if item.get("status") != "resolved" and str(item.get("requested_resolution", "")).strip()]
    lines.extend(["", "### 等待对方", ""])
    if requests:
        for index_number, request in enumerate(requests[:5], start=1):
            lines.append(f"{index_number}. {md_text(request)}")
    else:
        lines.append("1. 请对方逐项确认清单、处理安排或所需补充材料。")
    lines.extend(["", "### 到期未回复时", ""])
    if verified != "未核验" and official_sources:
        lines.append("1. 按已记录的当前权威来源核对升级渠道与提交期限，再决定是否提交调解、投诉或专业咨询。")
    else:
        lines.append("1. 先核验所在地当前权威规则、通知方式和期限；不要仅凭通用模板采取停租、诉讼或其他高风险动作。")
    lines.append("")

    lines.extend(["## 沟通草稿", "", "您好。为便于双方准确交接，我把目前材料按问题逐项整理如下：", ""])
    if issues:
        for index_number, item in enumerate(issues[:5], start=1):
            obs = md_text(item.get("observation"), share_copy, exact_values)
            lines.append(f"{index_number}. {md_text(item.get('area', '相关位置'), share_copy, exact_values, empty='相关位置')}：{obs}（来源：{md_text(issue_source_refs(item))}；阶段：{md_text(closure_state(item))}）。")
    else:
        lines.append("1. 当前尚未登记具体问题，我希望先共同完成房屋、物品、钥匙和表计的书面交接清单。")
    lines.extend(["", "以上仅为当前可核对的记录，尚未确认原因或责任。烦请书面确认："])
    if requests:
        for request in requests[:4]:
            lines.append(f"- {md_text(request)}")
    else:
        lines.append("- 是否认可清单内容，以及还需要补充哪些材料；")
        lines.append("- 检查、维修或交接的预计时间与联系人。")
    lines.extend(["", "相关原始材料已保留；发送前我会仅附必要的分享副本。感谢配合。", ""])

    assumptions = data.get("assumptions", []) if isinstance(data.get("assumptions", []), list) else []
    lines.extend(["## 假设、不确定性与边界", ""])
    if assumptions:
        for item in assumptions:
            lines.append(f"- {md_text(item, share_copy, exact_values)}")
    else:
        lines.append("- 当前未登记显式假设；仍需人工核对是否把用户陈述或推断误写成事实。")
    if verified == "未核验":
        lines.append("- 当地押金、维修、通知、录音和争议期限尚未核验。")
    else:
        lines.append(f"- 当地规则记录为 {md_text(verified)} 核验；提交或发送前仍需确认其未更新。")
    lines.append("- 图片、文字识别、文件元数据和哈希各有边界，不能单独证明原因、责任或法律效力。")
    lines.append("- 闭环状态是工作流导航，不等同于责任或法律判断。")
    lines.append("- 本报告用于材料整理，不替代专业检查、鉴定或法律意见。")
    lines.append("- 任何发送、提交、预约、删除或覆盖动作仍需用户明确确认。")
    lines.append("")

    if official_sources:
        lines.extend(["## 已记录的权威来源", ""])
        for item in official_sources:
            lines.append(f"- {md_text(item, share_copy, exact_values)}")
        lines.append("")

    lines.extend(
        [
            "---",
            "",
            "生成规则：事实与来源分层；原件只读；哈希不作真实性证明；问题关闭需保留依据；分享版自动处理仍需人工复查。",
            "",
        ]
    )
    output = "\n".join(lines)
    assert_markdown_output_safe(output)
    return output


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="把案件 JSON 渲染为快速行动卡或可追溯的 Markdown 闭环报告。")
    parser.add_argument("--case", required=True, help="案件 JSON 路径")
    parser.add_argument("--output", required=True, help="Markdown 输出路径")
    parser.add_argument("--manifest", help="可选的完整性清单 JSON")
    parser.add_argument("--view", choices=("brief", "full"), default="full", help="brief 为快速行动卡；full 为完整闭环报告")
    parser.add_argument("--share-copy", action="store_true", help="生成风险降低的分享版，仍需人工复查")
    parser.add_argument("--allow-invalid", action="store_true", help="即使存在校验错误也继续渲染")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        data = load_json(args.case)
        if not isinstance(data, dict):
            raise ValueError("case root must be an object")
        manifest = load_json(args.manifest) if args.manifest else None
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        print(json.dumps({"ok": False, "fatal": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2

    findings = case_validator.validate_case(data)
    counts = case_validator.summarize(findings)
    if counts["errors"] and not args.allow_invalid:
        print(
            json.dumps(
                {"ok": False, "fatal": "case validation failed", "summary": counts, "findings": findings},
                ensure_ascii=False,
                indent=2,
            ),
            file=sys.stderr,
        )
        return 1

    try:
        output = Path(args.output)
        text = render_brief(data, args.share_copy) if args.view == "brief" else render(data, manifest, args.share_copy)
        atomic_write(output, text)
    except (OSError, ValueError) as exc:
        print(json.dumps({"ok": False, "fatal": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2

    print(
        json.dumps(
            {
                "ok": True,
                "output": str(output),
                "share_copy": args.share_copy,
                "view": args.view,
                "validation": counts,
                "warning": "Automated redaction requires human review." if args.share_copy else None,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
