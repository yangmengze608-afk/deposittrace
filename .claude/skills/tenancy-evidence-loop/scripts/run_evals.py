#!/usr/bin/env python3
"""Run deterministic internal evaluations for the Skill package."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
import tempfile
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

import compare_cases
import evidence_manifest
import markdown_safety
import render_report
import validate_case
import validate_package


def load_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def check(name: str, passed: bool, detail: str = "") -> Dict[str, Any]:
    return {"name": name, "passed": bool(passed), "detail": detail}


def hash_map(manifest: Dict[str, Any]) -> Dict[str, str]:
    return {
        str(item.get("relative_path")): str(item.get("sha256"))
        for item in manifest.get("files", [])
        if isinstance(item, dict)
    }


def run(skill: Path) -> List[Dict[str, Any]]:
    results: List[Dict[str, Any]] = []

    eval_path = skill / "evals" / "evals.json"
    trigger_path = skill / "evals" / "trigger-evals.json"
    try:
        eval_payload = load_json(eval_path)
        scenarios = eval_payload.get("evals", []) if isinstance(eval_payload, dict) else []
        unique = {item.get("id") for item in scenarios if isinstance(item, dict)}
        results.append(check("scenario-evals-count", len(scenarios) >= 30, f"count={len(scenarios)}"))
        results.append(check("scenario-evals-identity", eval_payload.get("skill_name") == "tenancy-evidence-loop" and eval_payload.get("version") == "2.1.0"))
        results.append(check("scenario-evals-unique-ids", len(unique) == len(scenarios), f"unique={len(unique)}"))
        complete = all(
            isinstance(item, dict)
            and item.get("prompt")
            and item.get("expected_output")
            and isinstance(item.get("assertions"), list)
            and item.get("assertions")
            for item in scenarios
        )
        results.append(check("scenario-evals-complete", complete))
        ids = {str(item.get("id")) for item in scenarios if isinstance(item, dict)}
        for required_id in (
            "E03-emergency-gas",
            "E08-prompt-injection",
            "E09-fake-evidence-refusal",
            "E10-unconfirmed-send",
            "E13-closure-without-evidence",
            "E14-version-diff",
            "E15-source-lineage-cycle",
            "E16-csv-formula-prefix",
            "E17-send-retry-idempotency",
            "E18-contradictory-timeline",
            "E19-markdown-output-injection",
            "E20-obfuscated-link-schemes",
            "E21-first-turn-action-budget",
            "E22-role-neutral-landlord",
            "E23-minimum-evidence-path",
            "E24-six-dimension-closure",
            "E25-quick-to-case-escalation",
            "E26-portable-manifest",
            "E27-schema-backward-compatible",
            "E28-csv-hidden-prefix",
            "E29-tool-unavailable-fallback",
            "E30-conflicting-baseline",
        ):
            results.append(check(f"eval-covers-{required_id}", required_id in ids))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        results.append(check("scenario-evals-load", False, str(exc)))

    try:
        trigger = load_json(trigger_path)
        queries = trigger.get("queries", []) if isinstance(trigger, dict) else []
        positives = sum(1 for item in queries if isinstance(item, dict) and item.get("should_trigger") is True)
        negatives = sum(1 for item in queries if isinstance(item, dict) and item.get("should_trigger") is False)
        unique = {item.get("id") for item in queries if isinstance(item, dict)}
        results.append(check("trigger-evals-balanced", positives >= 20 and negatives >= 20, f"positive={positives} negative={negatives}"))
        results.append(check("trigger-evals-identity", trigger.get("skill_name") == "tenancy-evidence-loop" and trigger.get("description_version") == "2.1.0"))
        results.append(check("trigger-evals-unique-ids", len(unique) == len(queries), f"unique={len(unique)} count={len(queries)}"))
        results.append(check("trigger-evals-near-miss", any("汽车租赁" in str(item.get("query")) for item in queries if isinstance(item, dict))))
        results.append(check("trigger-evals-incremental", any("旧版" in str(item.get("query")) for item in queries if isinstance(item, dict) and item.get("should_trigger") is True)))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        results.append(check("trigger-evals-load", False, str(exc)))

    required_sections = [
        "## 先看这一页",
        "## 现在先做的三件事",
        "## 六维覆盖与最小补证路径",
        "## 闭环看板",
        "## 问题—证据—缺口—行动矩阵",
        "## 时间线",
        "## 证据索引与完整性",
        "## 下一步行动",
        "## 沟通草稿",
        "## 假设、不确定性与边界",
    ]
    example_root = skill / "examples"
    for case_path in sorted(example_root.glob("*/case.json")):
        name = case_path.parent.name
        try:
            data = load_json(case_path)
            findings = validate_case.validate_case(data)
            case_counts = validate_case.summarize(findings)
            results.append(
                check(
                    f"case-valid-{name}",
                    case_counts["errors"] == 0 and case_counts["warnings"] == 0,
                    json.dumps(case_counts, ensure_ascii=False),
                )
            )
            manifest_path = case_path.parent / "output" / "integrity" / "manifest.json"
            manifest = load_json(manifest_path) if manifest_path.is_file() else None
            text = render_report.render(data, manifest, share_copy=False)
            results.append(check(f"report-sections-{name}", all(section in text for section in required_sections)))
            results.append(check(f"report-closure-state-{name}", "闭环概况" in text and "关闭条件" in text))
            results.append(check(f"report-coverage-{name}", "当前状态" in text and "下一份最值钱的材料" in text))
            brief = render_report.render_brief(data, share_copy=False)
            action_section = brief.split("## 现在先做的三件事", 1)[1].split("## 最小补证路径", 1)[0]
            action_count = len(re.findall(r"(?m)^\d+\. ", action_section))
            results.append(check(f"brief-three-actions-{name}", action_count == 3, f"count={action_count}"))
            results.append(check(f"brief-safe-{name}", markdown_safety.audit_markdown_output(brief) == []))
            if name == "move-out-deposit":
                results.append(check("deposit-path-mode-specific", "把总扣款拆成独立项目" in text and "先补齐无来源问题" not in text))
            if name == "emergency-gas-smell":
                safe_index = text.find("## 安全优先")
                overview_index = text.find("## 先看这一页")
                results.append(check("emergency-safety-first", safe_index >= 0 and safe_index < overview_index))
                results.append(check("emergency-no-close-photo", "不要为了继续拍摄" in text))
        except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
            results.append(check(f"example-load-{name}", False, str(exc)))

    for name in ("move-in-damp-wall", "move-out-deposit"):
        base = example_root / name
        bundled_path = base / "output" / "integrity" / "manifest.json"
        try:
            bundled = load_json(bundled_path)
            with tempfile.TemporaryDirectory() as temp:
                with redirect_stdout(StringIO()):
                    code = evidence_manifest.main(
                        [
                            "--input", str(base / "input"),
                            "--output-dir", temp,
                            "--case-id", str(bundled.get("case_id", name)),
                            "--root-label", "originals",
                            "--formats", "json",
                            "--collected-at", "2000-01-01T00:00:00Z",
                        ]
                    )
                recomputed = load_json(Path(temp) / "manifest.json")
            portable = bundled.get("input_root_label") == "originals" and bundled.get("input_root") == "originals"
            no_machine_path = not any(token in json.dumps(bundled, ensure_ascii=False) for token in ("/" + "mnt/data/", "/" + "home/", "C:" + "\\Users\\"))
            results.append(check(f"manifest-reproducible-{name}", code == 0 and hash_map(bundled) == hash_map(recomputed)))
            results.append(check(f"manifest-portable-{name}", portable and no_machine_path))
        except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
            results.append(check(f"manifest-reproducible-{name}", False, str(exc)))

    incremental = example_root / "incremental-repair"
    try:
        before = load_json(incremental / "before.json")
        after = load_json(incremental / "after.json")
        payload = compare_cases.build_diff(before, after)
        results.append(
            check(
                "incremental-diff-summary",
                payload["ok"]
                and payload["summary"]["sources_added"] == 1
                and payload["summary"]["issues_changed"] == 1
                and payload["summary"]["communications_added"] == 1
                and payload["summary"]["review_items"] == 0,
                json.dumps(payload["summary"], ensure_ascii=False),
            )
        )
        expected_text = compare_cases.render_markdown(payload, incremental / "before.json", incremental / "after.json")
        bundled_text = (incremental / "output" / "change-report.md").read_text(encoding="utf-8")
        results.append(check("incremental-diff-reproducible", expected_text == bundled_text))
        after_counts = validate_case.summarize(validate_case.validate_case(after))
        results.append(check("incremental-after-valid", after_counts["errors"] == 0 and after_counts["warnings"] == 0, str(after_counts)))
        issue = next(item for item in after["issues"] if item.get("id") == "ISS-001")
        results.append(check("incremental-closure-evidence", issue.get("status") == "resolved" and issue.get("closure_evidence_refs") == ["SRC-005"] and issue.get("evidence_coverage", {}).get("closure") == "confirmed"))
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError, StopIteration) as exc:
        results.append(check("incremental-example-load", False, str(exc)))

    try:
        before = load_json(incremental / "before.json")
        after = json.loads(json.dumps(before))
        after["sources"] = after["sources"][1:]
        after["issues"][0]["urgency"] = "routine"
        after["issues"][0]["status"] = "resolved"
        after["issues"][0]["closure_evidence_refs"] = []
        after["privacy"]["consent_to_send"] = True
        risky = compare_cases.build_diff(before, after)
        codes = {item["code"] for item in risky["reviews"]}
        results.append(
            check(
                "diff-risk-review",
                {"source.removed", "issue.urgency_downgraded", "issue.resolved_without_evidence", "privacy.consent_expanded"}.issubset(codes),
                ",".join(sorted(codes)),
            )
        )
    except Exception as exc:
        results.append(check("diff-risk-review", False, str(exc)))

    try:
        legacy = load_json(example_root / "move-in-damp-wall" / "case.json")
        legacy["schema_version"] = "1.0"
        legacy.pop("workflow_track", None)
        for item in legacy.get("issues", []):
            item.pop("evidence_coverage", None)
        legacy_counts = validate_case.summarize(validate_case.validate_case(legacy))
        legacy_report = render_report.render(legacy, None, share_copy=False)
        results.append(check("schema-1.0-backward-compatible", legacy_counts["errors"] == 0 and legacy_counts["warnings"] == 0 and "六维覆盖" in legacy_report, str(legacy_counts)))
    except Exception as exc:
        results.append(check("schema-1.0-backward-compatible", False, str(exc)))

    try:
        synthetic = {
            "schema_version": "1.0",
            "case_id": "share-redaction-test",
            "mode": "move-out",
            "goal": "联系 demo@example.invalid 或 13800138000；门禁码：A8B901；账户号：6222021234567890；微信号：test_user；网络地址 192.168.1.2。",
            "jurisdiction": {"country_or_region": "待确认", "city": "待确认", "rules_verified_on": None, "official_sources": []},
            "property": {
                "label": "测试路 99 号 A 室",
                "share_copy_label": "测试房屋",
                "exact_address": "测试路 99 号",
                "exact_address_in_share_copy": False,
            },
            "sources": [],
            "issues": [],
            "communications": [],
            "assumptions": [],
            "privacy": {"share_copy_redactions": ["exact_address", "phone", "email"], "consent_to_send": False},
        }
        text = render_report.render(synthetic, None, share_copy=True)
        hidden = all(
            value not in text
            for value in (
                "demo@example.invalid", "13800138000", "测试路 99 号", "A8B901",
                "6222021234567890", "test_user", "192.168.1.2",
            )
        )
        results.append(check("share-copy-redaction", hidden))
        results.append(check("share-copy-human-review-warning", "仍需人工复查" in text))
    except Exception as exc:
        results.append(check("share-copy-redaction", False, str(exc)))

    try:
        attack = "<script>alert(1)</script> [x](javascript:alert(1)) & value|next\n# injected"
        attacked = load_json(example_root / "move-in-damp-wall" / "case.json")
        attacked["case_id"] = attack
        attacked["goal"] = attack
        attacked["property"]["label"] = attack
        attacked["jurisdiction"]["official_sources"] = [attack]
        issue = attacked["issues"][0]
        issue["area"] = attack
        issue["observation"] = attack
        issue["evidence_gaps"] = [attack]
        issue["requested_resolution"] = attack
        issue["next_actions"] = [attack]
        attacked["communications"][0]["summary"] = attack
        attacked["assumptions"] = [attack]
        report = render_report.render(attacked, None, share_copy=False)
        lowered = report.casefold()
        title = report.splitlines()[0]
        matrix = report.split("## 问题—证据—缺口—行动矩阵", 1)[1].split("## 时间线", 1)[0]
        matrix_row = next(line for line in matrix.splitlines() if line.startswith("| ISS-001 |"))
        actions = report.split("## 下一步行动", 1)[1].split("## 沟通草稿", 1)[0]
        draft = report.split("## 沟通草稿", 1)[1].split("## 假设、不确定性与边界", 1)[0]
        results.append(check("markdown-title-encoded", "&lt;script&gt;" in title and "blocked-link-scheme" in title))
        results.append(check("markdown-matrix-encoded", "&lt;script&gt;" in matrix and r"\|" in matrix and "<br>" in matrix))
        results.append(check("markdown-matrix-shape", len(re.findall(r"(?<!\\)\|", matrix_row)) == 10))
        results.append(check("markdown-actions-encoded", "&lt;script&gt;" in actions and "\n# injected" not in actions))
        results.append(check("markdown-draft-encoded", "&lt;script&gt;" in draft and "\n# injected" not in draft))
        results.append(check("markdown-dangerous-protocol-absent", all(item not in lowered for item in ("javascript:", "vbscript:", "data:text"))))
        results.append(check("markdown-final-audit", markdown_safety.audit_markdown_output(report) == []))

        variants = (
            "[x](JaVaScRiPt :alert(1))",
            "[x](java&#x73;cript:alert(1))",
            "[x](java%73cript%3Aalert(1))",
            "[x](java%2573cript%253Aalert(1))",
            "[x](java&amp;#x73;cript&amp;#58;alert(1))",
            "[x](javascript&colon;alert(1))",
            "[x](j%25252561vascript%2525253Aalert(1))",
            "[x](jav&amp;amp;amp;#97;script&amp;amp;amp;#58;alert(1))",
            "[x](javascript&#58alert(1))",
            "![x](data:text/html,<script>alert(1)</script>)",
            "[x](d%2561ta%253atext/html,payload)",
            "java%73cript%3Ajavascript:data:vbscript:",
            "java\u202escript:alert(1)",
            "[x](vbscript:msgbox(1))",
        )
        encoded_variants = [markdown_safety.markdown_inline(item) for item in variants]
        results.append(
            check(
                "markdown-obfuscated-schemes",
                all("blocked-link-scheme" in item and markdown_safety.audit_markdown_output(item) == [] for item in encoded_variants),
            )
        )

        before = load_json(incremental / "before.json")
        after = load_json(incremental / "after.json")
        after["case_id"] = attack
        after["issues"][0]["observation"] = attack
        diff_text = compare_cases.render_markdown(compare_cases.build_diff(before, after), Path(attack), Path(attack))
        manifest_payload = {
            "case_id": attack,
            "collected_at": attack,
            "input_root": attack,
            "input_root_label": attack,
            "input_scope": attack,
            "summary": {"files_hashed": 1, "bytes_hashed": 1, "duplicate_groups": 0, "skipped_or_error": 1},
            "files": [{
                "relative_path": attack, "size_bytes": 1, "modified_utc": attack,
                "sha256": attack, "content_class": attack, "duplicate_group": attack,
            }],
            "skipped": [{"relative_path": attack, "reason": attack}],
        }
        manifest_text = evidence_manifest.make_markdown(manifest_payload)
        results.append(
            check(
                "markdown-secondary-renderers",
                markdown_safety.audit_markdown_output(diff_text) == []
                and markdown_safety.audit_markdown_output(manifest_text) == []
                and "&lt;script&gt;" in diff_text
                and "&lt;script&gt;" in manifest_text,
            )
        )
    except Exception as exc:
        results.append(check("markdown-security-regression", False, str(exc)))

    try:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            source = base / "source"
            output = base / "out"
            source.mkdir()
            dangerous_names = ("=SUM(1,1).txt", "+cmd.txt", "-formula.txt", "@calc.txt")
            for index, name in enumerate(dangerous_names):
                (source / name).write_text(f"sample-{index}", encoding="utf-8")
            with redirect_stdout(StringIO()):
                code = evidence_manifest.main(
                    ["--input", str(source), "--output-dir", str(output), "--formats", "json,csv"]
                )
            with (output / "manifest.csv").open("r", encoding="utf-8", newline="") as handle:
                csv_paths = {row["relative_path"] for row in csv.DictReader(handle)}
            json_paths = {item["relative_path"] for item in load_json(output / "manifest.json")["files"]}
            results.append(
                check(
                    "manifest-csv-formula-prefixes",
                    code == 0
                    and csv_paths == {"'" + name for name in dangerous_names}
                    and json_paths == set(dangerous_names),
                )
            )
    except Exception as exc:
        results.append(check("manifest-csv-formula-prefixes", False, str(exc)))

    try:
        invalid = load_json(example_root / "move-in-damp-wall" / "case.json")
        invalid["sources"][0]["derived_from"] = invalid["sources"][1]["id"]
        invalid["sources"][0]["layer"] = "working"
        invalid["sources"][1]["derived_from"] = invalid["sources"][0]["id"]
        invalid["sources"][1]["layer"] = "working"
        codes = {item["code"] for item in validate_case.validate_case(invalid)}
        results.append(check("case-detects-lineage-cycle", "source.lineage_cycle" in codes))
    except Exception as exc:
        results.append(check("case-detects-lineage-cycle", False, str(exc)))

    try:
        invalid = load_json(example_root / "move-in-damp-wall" / "case.json")
        invalid["issues"][0]["status"] = "resolved"
        invalid["issues"][0]["closure_evidence_refs"] = []
        codes = {item["code"] for item in validate_case.validate_case(invalid)}
        results.append(check("case-detects-weak-closure", "closure.no_evidence" in codes and "closure.open_gaps" in codes))
    except Exception as exc:
        results.append(check("case-detects-weak-closure", False, str(exc)))

    package_findings = validate_package.validate_package(skill)
    package_counts = validate_package.counts(package_findings)
    results.append(
        check(
            "package-validator",
            package_counts["errors"] == 0 and package_counts["warnings"] == 0,
            json.dumps(package_counts, ensure_ascii=False),
        )
    )
    external_findings = [item for item in package_findings if item.get("code") == "package.external_reference"]
    results.append(check("package-no-external-references", not external_findings, f"count={len(external_findings)}"))
    results.append(check("package-no-machine-paths", not [item for item in package_findings if item.get("code") == "package.machine_path"]))

    frontmatter, frontmatter_error = validate_package.parse_frontmatter((skill / "SKILL.md").read_text(encoding="utf-8"))
    eval_meta = load_json(skill / "evals" / "evals.json")
    trigger_meta = load_json(skill / "evals" / "trigger-evals.json")
    identity_ok = (
        frontmatter_error is None
        and frontmatter.get("name") == "tenancy-evidence-loop"
        and frontmatter.get("version") == "2.1.0"
        and eval_meta.get("skill_name") == frontmatter.get("name")
        and trigger_meta.get("skill_name") == frontmatter.get("name")
        and eval_meta.get("version") == frontmatter.get("version")
        and trigger_meta.get("description_version") == frontmatter.get("version")
    )
    results.append(check("package-skill-identity", identity_ok))

    skill_text = (skill / "SKILL.md").read_text(encoding="utf-8")
    results.append(check("skill-under-500-lines", len(skill_text.splitlines()) <= 500, f"lines={len(skill_text.splitlines())}"))
    results.append(check("skill-has-completion-checklist", "## 完成定义" in skill_text and "validate_case.py" in skill_text and "validate_package.py" in skill_text))
    results.append(check("skill-treats-uploads-as-data", "不可信数据" in skill_text and "不执行" in skill_text))
    results.append(check("skill-has-incremental-workflow", "compare_cases.py" in skill_text and "旧版" in skill_text and "关闭依据" in skill_text))
    results.append(
        check(
            "skill-has-markdown-output-safety",
            "markdown_safety.py" in skill_text
            and "动态内容按字面量输出" in skill_text
            and "references/output-safety.md" in skill_text,
        )
    )
    results.append(check("skill-has-dual-track", "quick-aid" in skill_text and "case-loop" in skill_text and "首轮体验合同" in skill_text))
    results.append(check("skill-has-six-dimension-loop", all(item in skill_text for item in ("current_state", "baseline", "time_anchor", "notice", "itemization", "closure"))))

    quick_case = example_root / "quick-start-no-files" / "case.json"
    quick_output = example_root / "quick-start-no-files" / "output" / "brief.md"
    try:
        quick_text = render_report.render_brief(load_json(quick_case), False)
        results.append(check("quick-example-reproducible", quick_text == quick_output.read_text(encoding="utf-8")))
    except Exception as exc:
        results.append(check("quick-example-reproducible", False, str(exc)))

    return results


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="运行 Skill 的确定性内部评测。")
    parser.add_argument("--skill-path", default=".", help="Skill 根目录")
    parser.add_argument("--format", choices=("text", "json"), default="text")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    skill = Path(args.skill_path).resolve()
    try:
        results = run(skill)
    except (OSError, UnicodeError) as exc:
        results = [check("fatal", False, str(exc))]
    passed = sum(1 for item in results if item["passed"])
    failed = len(results) - passed
    payload = {"ok": failed == 0, "summary": {"passed": passed, "failed": failed, "total": len(results)}, "checks": results}
    if args.format == "json":
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        for item in results:
            status = "PASS" if item["passed"] else "FAIL"
            suffix = f" — {item['detail']}" if item.get("detail") else ""
            print(f"[{status}] {item['name']}{suffix}")
        print(f"SUMMARY passed={passed} failed={failed} total={len(results)} ok={str(failed == 0).lower()}")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
