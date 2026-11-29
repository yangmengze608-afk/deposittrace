from __future__ import annotations

import csv
import hashlib
import json
import shutil
import sys
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import compare_cases  # noqa: E402
import evidence_manifest  # noqa: E402
import markdown_safety  # noqa: E402
import render_report  # noqa: E402
import validate_case  # noqa: E402
import validate_package  # noqa: E402


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))



MALICIOUS_MARKDOWN = "<script>alert(1)</script> [x](javascript:alert(1)) & value|next\n# injected"
DANGEROUS_SCHEME_PAYLOADS = (
    "[x](javascript:alert(1))",
    "[x](JaVaScRiPt :alert(1))",
    "[x](java&#x73;cript:alert(1))",
    "[x](java%73cript%3Aalert(1))",
    "[x](java%2573cript%253Aalert(1))",
    "[x](java&amp;#x73;cript&amp;#58;alert(1))",
    "[x](javascript&colon;alert(1))",
    "![x](data:text/html,<script>alert(1)</script>)",
    "[x](d%2561ta%253atext/html,payload)",
    "[x](j%25252561vascript%2525253Aalert(1))",
    "[x](jav&amp;amp;amp;#97;script&amp;amp;amp;#58;alert(1))",
    "[x](javascript&#58alert(1))",
    "java%73cript%3Ajavascript:data:vbscript:",
    "[x](vbscript:msgbox(1))",
)
ATTACK_CORPUS = (
    MALICIOUS_MARKDOWN,
    "<img src=x onerror=alert(1)>",
    "<svg/onload=alert(1)>",
    "<a href=javascript:alert(1)>click</a>",
    "<javascript:alert(1)>",
    "[ref][id]\n[id]: javascript:alert(1)",
    "```html\n<script>alert(1)</script>\n```",
    "java\t\nscript : alert(1)",
    "d&#97;ta&#58;text/html,<script>alert(1)</script>",
    "v%62script%3Amsgbox(1)",
    "&lt;script&gt;alert(1)&lt;/script&gt;",
    "left|right\n> quote\n---",
)


def assert_safe_markdown(testcase: unittest.TestCase, text: str) -> None:
    lowered = text.casefold()
    for raw in ("<script", "</script", "<img", "javascript:", "vbscript:", "data:text"):
        testcase.assertNotIn(raw, lowered)
    testcase.assertEqual(markdown_safety.audit_markdown_output(text), [])


class ManifestTests(unittest.TestCase):
    def test_manifest_hashes_and_duplicate_group(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            source = base / "source"
            output = source / "generated"
            source.mkdir()
            (source / "a.txt").write_text("same", encoding="utf-8")
            (source / "b.txt").write_text("same", encoding="utf-8")
            (source / "c.txt").write_text("different", encoding="utf-8")
            with redirect_stdout(StringIO()):
                code = evidence_manifest.main(
                    [
                        "--input", str(source),
                        "--output-dir", str(output),
                        "--case-id", "unit-manifest",
                        "--formats", "json",
                        "--collected-at", "2000-01-01T00:00:00Z",
                    ]
                )
            self.assertEqual(code, 0)
            payload = load(output / "manifest.json")
            self.assertEqual(payload["summary"]["files_hashed"], 3)
            files = {item["relative_path"]: item for item in payload["files"]}
            self.assertEqual(files["a.txt"]["sha256"], hashlib.sha256(b"same").hexdigest())
            self.assertEqual(files["a.txt"]["duplicate_group"], files["b.txt"]["duplicate_group"])
            self.assertTrue(files["a.txt"]["duplicate_group"].startswith("DUP-"))
            self.assertNotIn("generated/manifest.json", files)

    def test_manifest_markdown_sanitizes_case_and_paths(self) -> None:
        payload = {
            "case_id": MALICIOUS_MARKDOWN,
            "collected_at": MALICIOUS_MARKDOWN,
            "input_root": MALICIOUS_MARKDOWN,
            "summary": {
                "files_hashed": MALICIOUS_MARKDOWN,
                "bytes_hashed": MALICIOUS_MARKDOWN,
                "duplicate_groups": MALICIOUS_MARKDOWN,
                "skipped_or_error": MALICIOUS_MARKDOWN,
            },
            "files": [{
                "relative_path": MALICIOUS_MARKDOWN,
                "size_bytes": 1,
                "modified_utc": MALICIOUS_MARKDOWN,
                "sha256": MALICIOUS_MARKDOWN,
                "content_class": MALICIOUS_MARKDOWN,
                "duplicate_group": MALICIOUS_MARKDOWN,
            }],
            "skipped": [{"relative_path": MALICIOUS_MARKDOWN, "reason": MALICIOUS_MARKDOWN}],
        }
        text = evidence_manifest.make_markdown(payload)
        self.assertIn("&lt;script&gt;", text)
        assert_safe_markdown(self, text)

    def test_manifest_skips_oversize_without_crashing(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            source = base / "source"
            output = base / "out"
            source.mkdir()
            (source / "large.txt").write_bytes(b"x" * 2048)
            with redirect_stdout(StringIO()):
                code = evidence_manifest.main(
                    ["--input", str(source), "--output-dir", str(output), "--max-file-mb", "0.001", "--formats", "json"]
                )
            self.assertEqual(code, 1)
            payload = load(output / "manifest.json")
            self.assertEqual(payload["summary"]["files_hashed"], 0)
            self.assertEqual(payload["summary"]["skipped_or_error"], 1)

    def test_manifest_csv_escapes_formula_prefix_filenames(self) -> None:
        dangerous_names = (
            "=SUM(1,1).txt",
            "+cmd.txt",
            "-formula.txt",
            "@calc.txt",
        )
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            source = base / "source"
            output = base / "out"
            source.mkdir()
            for index, name in enumerate(dangerous_names):
                (source / name).write_text(f"sample-{index}", encoding="utf-8")

            with redirect_stdout(StringIO()):
                code = evidence_manifest.main(
                    [
                        "--input", str(source),
                        "--output-dir", str(output),
                        "--formats", "json,csv",
                        "--collected-at", "2000-01-01T00:00:00Z",
                    ]
                )

            self.assertEqual(code, 0)
            with (output / "manifest.csv").open("r", encoding="utf-8", newline="") as handle:
                csv_rows = list(csv.DictReader(handle))
            csv_paths = {row["relative_path"] for row in csv_rows}
            self.assertEqual(csv_paths, {"'" + name for name in dangerous_names})

            json_paths = {item["relative_path"] for item in load(output / "manifest.json")["files"]}
            self.assertEqual(json_paths, set(dangerous_names))

    def test_csv_safety_applies_to_every_text_cell(self) -> None:
        fieldnames = ["relative_path", "size_bytes", "modified_utc", "sha256", "suffix", "content_class", "duplicate_group"]
        row = {
            "relative_path": "safe.txt",
            "size_bytes": 7,
            "modified_utc": "=NOW()",
            "sha256": "+cmd",
            "suffix": "-1",
            "content_class": "@SUM(A1:A2)",
            "duplicate_group": "  =hidden",
        }
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "manifest.csv"
            evidence_manifest.atomic_csv_write(output, [row], fieldnames)
            with output.open("r", encoding="utf-8", newline="") as handle:
                stored = next(csv.DictReader(handle))

        self.assertEqual(stored["relative_path"], "safe.txt")
        self.assertEqual(stored["size_bytes"], "7")
        for field in ("modified_utc", "sha256", "suffix", "content_class", "duplicate_group"):
            self.assertTrue(stored[field].startswith("'"), (field, stored[field]))

    def test_csv_safety_also_protects_text_headers(self) -> None:
        fieldnames = ["=path", "+size", "-time", "@hash"]
        row = {field: "ordinary" for field in fieldnames}
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "headers.csv"
            evidence_manifest.atomic_csv_write(output, [row], fieldnames)
            with output.open("r", encoding="utf-8", newline="") as handle:
                header = next(csv.reader(handle))
        self.assertEqual(header, ["'" + field for field in fieldnames])

    def test_csv_safety_handles_control_and_invisible_prefixes(self) -> None:
        for value in ("\t=cmd", "\r=cmd", "\n=cmd", "\ufeff=cmd", "\u200b@cmd"):
            with self.subTest(value=repr(value)):
                self.assertEqual(evidence_manifest.csv_safe_cell(value), "'" + value)
        self.assertEqual(evidence_manifest.csv_safe_cell(42), 42)
        self.assertEqual(evidence_manifest.csv_safe_cell("ordinary.txt"), "ordinary.txt")


class CaseValidationTests(unittest.TestCase):
    def test_bundled_cases_have_no_findings(self) -> None:
        paths = sorted((ROOT / "examples").glob("*/case.json")) + [
            ROOT / "examples" / "incremental-repair" / "before.json",
            ROOT / "examples" / "incremental-repair" / "after.json",
        ]
        for path in paths:
            with self.subTest(path=path):
                findings = validate_case.validate_case(load(path))
                self.assertEqual(validate_case.summarize(findings), {"errors": 0, "warnings": 0, "total": 0}, findings)

    def test_invalid_case_detects_core_failures(self) -> None:
        data = load(ROOT / "examples" / "emergency-gas-smell" / "case.json")
        data["sources"].append(dict(data["sources"][0]))
        data["issues"][0]["source_refs"] = ["SRC-999"]
        data["issues"][0]["next_actions"] = []
        data["sources"][0]["path"] = "../escape.txt"
        codes = {item["code"] for item in validate_case.validate_case(data)}
        self.assertTrue({"source.duplicate_id", "issue.unknown_source", "safety.no_emergency_action", "source.path"}.issubset(codes))

    def test_inference_high_confidence_warns(self) -> None:
        data = load(ROOT / "examples" / "move-in-damp-wall" / "case.json")
        data["issues"][0]["fact_type"] = "inferred"
        data["issues"][0]["confidence"] = "high"
        codes = {item["code"] for item in validate_case.validate_case(data)}
        self.assertIn("claim.inference_confidence", codes)

    def test_lineage_cycle_is_error(self) -> None:
        data = load(ROOT / "examples" / "move-in-damp-wall" / "case.json")
        data["sources"][0]["layer"] = "working"
        data["sources"][0]["derived_from"] = "SRC-002"
        data["sources"][1]["layer"] = "working"
        data["sources"][1]["derived_from"] = "SRC-001"
        codes = {item["code"] for item in validate_case.validate_case(data)}
        self.assertIn("source.lineage_cycle", codes)

    def test_layer_reversal_is_error(self) -> None:
        data = load(ROOT / "examples" / "move-in-damp-wall" / "case.json")
        data["sources"][0]["layer"] = "share"
        data["sources"][1]["layer"] = "working"
        data["sources"][1]["derived_from"] = "SRC-001"
        codes = {item["code"] for item in validate_case.validate_case(data)}
        self.assertIn("source.layer_reversal", codes)

    def test_resolved_without_closure_is_flagged(self) -> None:
        data = load(ROOT / "examples" / "move-in-damp-wall" / "case.json")
        data["issues"][0]["status"] = "resolved"
        data["issues"][0]["closure_evidence_refs"] = []
        codes = {item["code"] for item in validate_case.validate_case(data)}
        self.assertIn("closure.no_evidence", codes)
        self.assertIn("closure.open_gaps", codes)

    def test_duplicate_communication_id_is_error(self) -> None:
        data = load(ROOT / "examples" / "move-out-deposit" / "case.json")
        data["communications"].append(dict(data["communications"][0]))
        codes = {item["code"] for item in validate_case.validate_case(data)}
        self.assertIn("communication.duplicate_id", codes)

    def test_deadline_before_handover_warns(self) -> None:
        data = load(ROOT / "examples" / "move-out-deposit" / "case.json")
        data["timeline"]["response_deadline"] = "2026-06-20"
        codes = {item["code"] for item in validate_case.validate_case(data)}
        self.assertIn("timeline.deadline_order", codes)


class MarkdownSafetyTests(unittest.TestCase):
    def test_empty_value_uses_context_default(self) -> None:
        self.assertEqual(markdown_safety.markdown_inline(None, empty="待补充"), "待补充")
        self.assertEqual(markdown_safety.markdown_table_cell("", empty="—"), "—")

    def test_inline_escapes_html_ampersand_and_markdown_links(self) -> None:
        text = markdown_safety.markdown_inline(MALICIOUS_MARKDOWN)
        self.assertIn("&lt;script&gt;", text)
        self.assertIn("&amp;", text)
        self.assertIn(r"\[x\]\(", text)
        self.assertIn(r"\# injected", text)
        assert_safe_markdown(self, text)

    def test_table_cell_keeps_columns_and_newline_semantics(self) -> None:
        text = markdown_safety.markdown_table_cell(MALICIOUS_MARKDOWN)
        self.assertIn(r"\|", text)
        self.assertIn("<br>", text)
        self.assertNotIn("\n", text)
        assert_safe_markdown(self, text)

    def test_dangerous_scheme_variants_are_neutralized(self) -> None:
        for payload in DANGEROUS_SCHEME_PAYLOADS:
            with self.subTest(payload=payload):
                text = markdown_safety.markdown_inline(payload)
                self.assertIn("blocked-link-scheme", text)
                assert_safe_markdown(self, text)

    def test_adjacent_encoded_scheme_chain_is_bounded_and_fails_closed(self) -> None:
        payload = "javascript%3a" * 100
        text = markdown_safety.markdown_inline(payload)
        self.assertEqual(text, r"\[blocked-link-scheme\]")
        assert_safe_markdown(self, text)

    def test_unicode_line_and_format_controls_cannot_open_new_blocks(self) -> None:
        payload = "safe\u2028# heading\u2029java\u202escript:alert(1)\u2066"
        inline = markdown_safety.markdown_inline(payload)
        cell = markdown_safety.markdown_table_cell(payload)
        self.assertNotIn("\n", inline)
        self.assertNotIn("\n", cell)
        self.assertIn(r"\# heading", inline)
        self.assertIn("blocked-link-scheme", inline)
        self.assertIn("<br>", cell)
        assert_safe_markdown(self, inline)
        assert_safe_markdown(self, cell)

    def test_output_audit_fails_closed(self) -> None:
        with self.assertRaises(ValueError):
            markdown_safety.assert_markdown_output_safe("<script>alert(1)</script>")
        with self.assertRaises(ValueError):
            markdown_safety.assert_markdown_output_safe("[x](javascript:alert(1))")
        with self.assertRaises(ValueError):
            markdown_safety.assert_markdown_output_safe("[x](relative-path)")
        with self.assertRaises(ValueError):
            markdown_safety.assert_markdown_output_safe("<!-- hidden -->")
        with self.assertRaises(ValueError):
            markdown_safety.assert_markdown_output_safe("safe\u200btext")
        with self.assertRaises(ValueError):
            markdown_safety.assert_markdown_output_safe("[x](java%73cript%3Aalert(1))")
        with self.assertRaises(ValueError):
            markdown_safety.assert_markdown_output_safe("[x](javascript&amp;colon;alert(1))")

    def test_attack_corpus_remains_literal_in_both_contexts(self) -> None:
        for payload in ATTACK_CORPUS:
            with self.subTest(payload=payload):
                inline = markdown_safety.markdown_inline(payload)
                cell = markdown_safety.markdown_table_cell(payload)
                self.assertNotIn("\n", inline)
                self.assertNotIn("\n", cell)
                assert_safe_markdown(self, inline)
                assert_safe_markdown(self, cell)


class ReportTests(unittest.TestCase):
    def test_report_has_required_sections(self) -> None:
        data = load(ROOT / "examples" / "move-out-deposit" / "case.json")
        text = render_report.render(data, None, False)
        for section in (
            "## 先看这一页",
            "## 闭环看板",
            "## 问题—证据—缺口—行动矩阵",
            "## 证据索引与完整性",
            "## 沟通草稿",
            "## 假设、不确定性与边界",
        ):
            self.assertIn(section, text)
        self.assertIn("不能单独证明", text)

    def test_emergency_section_precedes_overview(self) -> None:
        data = load(ROOT / "examples" / "emergency-gas-smell" / "case.json")
        text = render_report.render(data, None, False)
        self.assertGreaterEqual(text.find("## 安全优先"), 0)
        self.assertLess(text.find("## 安全优先"), text.find("## 先看这一页"))

    def test_deposit_shortest_path_is_mode_specific(self) -> None:
        data = load(ROOT / "examples" / "move-out-deposit" / "case.json")
        text = render_report.render(data, None, False)
        self.assertIn("把总扣款拆成独立项目", text)
        self.assertNotIn("先补齐无来源问题", text)

    def test_closed_issue_has_transparent_state(self) -> None:
        data = load(ROOT / "examples" / "incremental-repair" / "after.json")
        self.assertEqual(render_report.closure_state(data["issues"][0]), "已关闭")
        text = render_report.render(data, None, False)
        self.assertIn("ISS-001 | 已关闭", text)
        self.assertIn("SRC-005", text)

    def test_share_copy_redacts_extended_sensitive_values(self) -> None:
        data = load(ROOT / "examples" / "move-in-damp-wall" / "case.json")
        data["goal"] = (
            "联系 demo@example.invalid 或 13800138000；门禁码：A8B901；"
            "账户号：6222021234567890；微信号：test_user；网络地址 192.168.1.2。"
        )
        data["property"]["exact_address"] = "测试路 99 号"
        data["property"]["label"] = "测试路 99 号 A 室"
        data["property"]["share_copy_label"] = "A 房屋"
        data["sources"][0]["path"] = "private/测试路 99 号-门禁码A8B901.txt"
        text = render_report.render(data, None, True)
        for value in (
            "demo@example.invalid", "13800138000", "A8B901", "6222021234567890",
            "test_user", "192.168.1.2", "测试路 99 号", "private/",
        ):
            self.assertNotIn(value, text)
        self.assertIn("已隐藏门禁码", text)
        self.assertIn("已隐藏账户号", text)
        self.assertIn("已隐藏私人账号", text)
        self.assertIn("2026-07-12", text)
        self.assertIn("仍需人工复查", text)

    def test_markdown_title_is_sanitized(self) -> None:
        data = load(ROOT / "examples" / "move-in-damp-wall" / "case.json")
        data["property"]["label"] = MALICIOUS_MARKDOWN
        text = render_report.render(data, None, False)
        title = text.splitlines()[0]
        self.assertIn("&lt;script&gt;", title)
        self.assertIn("blocked-link-scheme", title)
        self.assertNotIn("\n", title)
        assert_safe_markdown(self, text)

    def test_markdown_matrix_fields_are_sanitized_and_stay_in_one_row(self) -> None:
        data = load(ROOT / "examples" / "move-in-damp-wall" / "case.json")
        issue = data["issues"][0]
        issue["area"] = MALICIOUS_MARKDOWN
        issue["observation"] = MALICIOUS_MARKDOWN
        issue["evidence_gaps"] = [MALICIOUS_MARKDOWN]
        issue["requested_resolution"] = MALICIOUS_MARKDOWN
        issue["next_actions"] = [MALICIOUS_MARKDOWN]
        text = render_report.render(data, None, False)
        matrix = text.split("## 问题—证据—缺口—行动矩阵", 1)[1].split("## 时间线", 1)[0]
        row = next(line for line in matrix.splitlines() if line.startswith("| ISS-001 |") and "blocked-link-scheme" in line)
        self.assertIn(r"\|", row)
        self.assertIn("<br>", row)
        self.assertEqual(len(__import__("re").findall(r"(?<!\\)\|", row)), 10)
        assert_safe_markdown(self, text)

    def test_markdown_action_list_is_sanitized(self) -> None:
        data = load(ROOT / "examples" / "move-in-damp-wall" / "case.json")
        data["issues"][0]["next_actions"] = [MALICIOUS_MARKDOWN]
        text = render_report.render(data, None, False)
        action_block = text.split("## 下一步行动", 1)[1].split("## 沟通草稿", 1)[0]
        self.assertIn("&lt;script&gt;", action_block)
        self.assertIn("blocked-link-scheme", action_block)
        self.assertNotIn("\n# injected", action_block)
        assert_safe_markdown(self, text)

    def test_markdown_communication_draft_is_sanitized(self) -> None:
        data = load(ROOT / "examples" / "move-in-damp-wall" / "case.json")
        data["issues"][0]["area"] = MALICIOUS_MARKDOWN
        data["issues"][0]["observation"] = MALICIOUS_MARKDOWN
        data["issues"][0]["requested_resolution"] = MALICIOUS_MARKDOWN
        text = render_report.render(data, None, False)
        draft = text.split("## 沟通草稿", 1)[1].split("## 假设、不确定性与边界", 1)[0]
        self.assertIn("&lt;script&gt;", draft)
        self.assertIn("blocked-link-scheme", draft)
        self.assertNotIn("\n# injected", draft)
        assert_safe_markdown(self, text)

    def test_all_report_dynamic_sections_share_one_safety_policy(self) -> None:
        data = load(ROOT / "examples" / "move-in-damp-wall" / "case.json")
        data["case_id"] = MALICIOUS_MARKDOWN
        data["goal"] = MALICIOUS_MARKDOWN
        data["last_updated_at"] = MALICIOUS_MARKDOWN
        data["property"]["label"] = MALICIOUS_MARKDOWN
        data["jurisdiction"]["rules_verified_on"] = MALICIOUS_MARKDOWN
        data["jurisdiction"]["official_sources"] = [MALICIOUS_MARKDOWN]
        data["timeline"]["inspection_date"] = MALICIOUS_MARKDOWN
        data["sources"][0]["path"] = MALICIOUS_MARKDOWN
        data["sources"][0]["notes"] = MALICIOUS_MARKDOWN
        issue = data["issues"][0]
        for key in ("id", "area", "observation", "requested_resolution", "follow_up_on"):
            issue[key] = MALICIOUS_MARKDOWN
        issue["source_refs"] = [MALICIOUS_MARKDOWN]
        issue["evidence_gaps"] = [MALICIOUS_MARKDOWN]
        issue["next_actions"] = [MALICIOUS_MARKDOWN]
        data["communications"][0]["summary"] = MALICIOUS_MARKDOWN
        data["assumptions"] = [MALICIOUS_MARKDOWN]
        text = render_report.render(data, None, False)
        self.assertGreaterEqual(text.count("&lt;script&gt;"), 8)
        assert_safe_markdown(self, text)

    def test_cli_exact_reviewer_payload_is_safe_in_required_sinks(self) -> None:
        data = load(ROOT / "examples" / "move-in-damp-wall" / "case.json")
        exact = "<script>alert(1)</script> [x](javascript:alert(1))"
        data["property"]["label"] = exact
        issue = data["issues"][0]
        issue["area"] = exact
        issue["observation"] = exact
        issue["evidence_gaps"] = [exact]
        issue["requested_resolution"] = exact
        issue["next_actions"] = [exact]
        with tempfile.TemporaryDirectory() as temp:
            case_path = Path(temp) / "case.json"
            output_path = Path(temp) / "report.md"
            case_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            with redirect_stdout(StringIO()):
                code = render_report.main(["--case", str(case_path), "--output", str(output_path)])
            self.assertEqual(code, 0)
            text = output_path.read_text(encoding="utf-8")
        self.assertNotIn(exact, text)
        self.assertIn("&lt;script&gt;", text.splitlines()[0])
        matrix = text.split("## 问题—证据—缺口—行动矩阵", 1)[1].split("## 时间线", 1)[0]
        actions = text.split("## 下一步行动", 1)[1].split("## 沟通草稿", 1)[0]
        draft = text.split("## 沟通草稿", 1)[1].split("## 假设、不确定性与边界", 1)[0]
        for section in (matrix, actions, draft):
            self.assertIn("&lt;script&gt;", section)
            self.assertIn("blocked-link-scheme", section)
        assert_safe_markdown(self, text)

    def test_attack_corpus_cannot_escape_primary_report_sinks(self) -> None:
        for payload in ATTACK_CORPUS:
            with self.subTest(payload=payload):
                data = load(ROOT / "examples" / "move-in-damp-wall" / "case.json")
                data["property"]["label"] = payload
                issue = data["issues"][0]
                issue["area"] = payload
                issue["observation"] = payload
                issue["evidence_gaps"] = [payload]
                issue["requested_resolution"] = payload
                issue["next_actions"] = [payload]
                text = render_report.render(data, None, False)
                matrix = text.split("## 问题—证据—缺口—行动矩阵", 1)[1].split("## 时间线", 1)[0]
                row = next(line for line in matrix.splitlines() if line.startswith("| ISS-001 |"))
                self.assertEqual(len(__import__("re").findall(r"(?<!\\)\|", row)), 10)
                assert_safe_markdown(self, text)

    def test_final_report_audit_catches_accidental_encoder_bypass(self) -> None:
        data = load(ROOT / "examples" / "move-in-damp-wall" / "case.json")
        data["property"]["label"] = "<script>alert(1)</script>"
        original = render_report.md_text
        try:
            render_report.md_text = lambda value, *args, **kwargs: str(value)
            with self.assertRaises(ValueError):
                render_report.render(data, None, False)
        finally:
            render_report.md_text = original

    def test_report_is_deterministic(self) -> None:
        data = load(ROOT / "examples" / "move-in-damp-wall" / "case.json")
        self.assertEqual(render_report.render(data, None, False), render_report.render(data, None, False))


class CompareCaseTests(unittest.TestCase):
    def test_incremental_example_summary(self) -> None:
        base = ROOT / "examples" / "incremental-repair"
        payload = compare_cases.build_diff(load(base / "before.json"), load(base / "after.json"))
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["summary"]["sources_added"], 1)
        self.assertEqual(payload["summary"]["issues_changed"], 1)
        self.assertEqual(payload["summary"]["review_items"], 0)

    def test_risky_changes_have_review_items(self) -> None:
        base = ROOT / "examples" / "incremental-repair"
        before = load(base / "before.json")
        after = json.loads(json.dumps(before))
        after["sources"] = after["sources"][1:]
        after["issues"][0]["urgency"] = "routine"
        after["issues"][0]["status"] = "resolved"
        after["issues"][0]["closure_evidence_refs"] = []
        after["privacy"]["consent_to_send"] = True
        codes = {item["code"] for item in compare_cases.build_diff(before, after)["reviews"]}
        self.assertTrue(
            {"source.removed", "issue.urgency_downgraded", "issue.resolved_without_evidence", "privacy.consent_expanded"}.issubset(codes)
        )

    def test_same_case_has_no_changes(self) -> None:
        data = load(ROOT / "examples" / "move-out-deposit" / "case.json")
        payload = compare_cases.build_diff(data, json.loads(json.dumps(data)))
        self.assertTrue(payload["ok"])
        self.assertEqual(sum(value for key, value in payload["summary"].items() if key.endswith(("added", "removed", "changed"))), 0)
        self.assertEqual(payload["summary"]["review_items"], 0)

    def test_change_report_sanitizes_dynamic_values(self) -> None:
        base = ROOT / "examples" / "incremental-repair"
        before = load(base / "before.json")
        after = load(base / "after.json")
        after["case_id"] = MALICIOUS_MARKDOWN
        after["issues"][0]["observation"] = MALICIOUS_MARKDOWN
        payload = compare_cases.build_diff(before, after)
        payload["summary"]["top_level_changed"] = MALICIOUS_MARKDOWN
        payload["validation"]["after"]["summary"]["errors"] = MALICIOUS_MARKDOWN
        text = compare_cases.render_markdown(payload, Path(MALICIOUS_MARKDOWN), Path(MALICIOUS_MARKDOWN))
        self.assertIn("&lt;script&gt;", text)
        assert_safe_markdown(self, text)

    def test_markdown_reproducible(self) -> None:
        base = ROOT / "examples" / "incremental-repair"
        payload = compare_cases.build_diff(load(base / "before.json"), load(base / "after.json"))
        text = compare_cases.render_markdown(payload, base / "before.json", base / "after.json")
        self.assertEqual(text, (base / "output" / "change-report.md").read_text(encoding="utf-8"))


class PackageTests(unittest.TestCase):
    def test_package_has_no_validation_findings(self) -> None:
        findings = validate_package.validate_package(ROOT)
        self.assertEqual(findings, [])

    def test_external_reference_gate_blocks_custom_term_and_link(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            copy = Path(temp) / ROOT.name
            shutil.copytree(ROOT, copy)
            policy_term = "samplevendorname"
            scheme_link = "ht" + "tps" + "://" + "example" + ".com"
            (copy / "bad-reference.md").write_text(f"{policy_term}\n{scheme_link}\n", encoding="utf-8")
            findings = validate_package.validate_package(copy, forbidden_terms=[policy_term])
            codes = {item["code"] for item in findings}
            self.assertIn("package.external_reference", codes)

    def test_secret_gate_blocks_realistic_token_shape(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            copy = Path(temp) / ROOT.name
            shutil.copytree(ROOT, copy)
            prefix = "g" + "hp_"
            (copy / "bad-secret.txt").write_text(prefix + "A" * 24, encoding="utf-8")
            codes = {item["code"] for item in validate_package.validate_package(copy)}
            self.assertIn("package.secret_like", codes)

    def test_markdown_safety_wiring_gate_blocks_missing_final_audit(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            copy = Path(temp) / ROOT.name
            shutil.copytree(ROOT, copy)
            renderer = copy / "scripts" / "render_report.py"
            source = renderer.read_text(encoding="utf-8")
            renderer.write_text(source.replace("assert_markdown_output_safe(output)", "# final audit intentionally removed", 1), encoding="utf-8")
            codes = {item["code"] for item in validate_package.validate_package(copy)}
            self.assertIn("package.markdown_safety_wiring", codes)

    def test_csv_safety_wiring_gate_blocks_raw_writerows(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            copy = Path(temp) / ROOT.name
            shutil.copytree(ROOT, copy)
            manifest = copy / "scripts" / "evidence_manifest.py"
            source = manifest.read_text(encoding="utf-8")
            source = source.replace(
                "writer.writerows(csv_safe_row(row, fieldnames) for row in rows)",
                "writer.writerows(rows)",
                1,
            )
            manifest.write_text(source, encoding="utf-8")
            codes = {item["code"] for item in validate_package.validate_package(copy)}
            self.assertIn("package.csv_safety_wiring", codes)

    def test_csv_safety_contract_requires_all_formula_prefixes(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            copy = Path(temp) / ROOT.name
            shutil.copytree(ROOT, copy)
            manifest = copy / "scripts" / "evidence_manifest.py"
            source = manifest.read_text(encoding="utf-8")
            source = source.replace(
                'CSV_FORMULA_PREFIXES = frozenset("=+-@")',
                'CSV_FORMULA_PREFIXES = frozenset("=+-")',
                1,
            )
            manifest.write_text(source, encoding="utf-8")
            codes = {item["code"] for item in validate_package.validate_package(copy)}
            self.assertIn("package.csv_safety_contract", codes)

    def test_csv_safety_wiring_gate_blocks_raw_header(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            copy = Path(temp) / ROOT.name
            shutil.copytree(ROOT, copy)
            manifest = copy / "scripts" / "evidence_manifest.py"
            source = manifest.read_text(encoding="utf-8")
            source = source.replace(
                "writer.writerow({field: csv_safe_cell(field) for field in fieldnames})",
                "writer.writeheader()",
                1,
            )
            manifest.write_text(source, encoding="utf-8")
            codes = {item["code"] for item in validate_package.validate_package(copy)}
            self.assertIn("package.csv_safety_wiring", codes)

    def test_readme_image_markup_is_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            copy = Path(temp) / ROOT.name
            shutil.copytree(ROOT, copy)
            readme = copy / "README.md"
            readme.write_text(readme.read_text(encoding="utf-8") + "\n![diagram](assets/diagram.png)\n", encoding="utf-8")
            codes = {item["code"] for item in validate_package.validate_package(copy)}
            self.assertIn("package.readme_image", codes)

    def test_deterministic_zip(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            out1 = Path(temp) / "one.zip"
            out2 = Path(temp) / "two.zip"
            validate_package.create_deterministic_zip(ROOT, out1)
            validate_package.create_deterministic_zip(ROOT, out2)
            self.assertEqual(hashlib.sha256(out1.read_bytes()).hexdigest(), hashlib.sha256(out2.read_bytes()).hexdigest())
            with zipfile.ZipFile(out1) as archive:
                self.assertIn("SKILL.md", archive.namelist())


class WorkflowRegressionTests(unittest.TestCase):
    def test_manifest_persists_label_not_workstation_path(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            source = base / "private-user-folder" / "originals"
            output = base / "out"
            source.mkdir(parents=True)
            (source / "photo-note.txt").write_text("visible mark", encoding="utf-8")
            with redirect_stdout(StringIO()):
                code = evidence_manifest.main(
                    [
                        "--input", str(source), "--output-dir", str(output),
                        "--root-label", "handover-originals", "--formats", "json",
                        "--collected-at", "2000-01-01T00:00:00Z",
                    ]
                )
            self.assertEqual(code, 0)
            payload = load(output / "manifest.json")
            serialized = json.dumps(payload, ensure_ascii=False)
            self.assertEqual(payload["input_root"], "handover-originals")
            self.assertEqual(payload["input_root_label"], "handover-originals")
            self.assertNotIn(str(base), serialized)

    def test_manifest_default_label_is_input_name(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            source = base / "originals"
            output = base / "out"
            source.mkdir()
            (source / "a.txt").write_text("a", encoding="utf-8")
            with redirect_stdout(StringIO()):
                code = evidence_manifest.main(["--input", str(source), "--output-dir", str(output), "--formats", "json"])
            self.assertEqual(code, 0)
            self.assertEqual(load(output / "manifest.json")["input_root_label"], "originals")

    def test_schema_10_remains_backward_compatible(self) -> None:
        data = load(ROOT / "examples" / "move-in-damp-wall" / "case.json")
        data["schema_version"] = "1.0"
        data.pop("workflow_track", None)
        for issue in data["issues"]:
            issue.pop("evidence_coverage", None)
        self.assertEqual(validate_case.summarize(validate_case.validate_case(data)), {"errors": 0, "warnings": 0, "total": 0})

    def test_schema_11_missing_coverage_warns_without_crashing(self) -> None:
        data = load(ROOT / "examples" / "move-in-damp-wall" / "case.json")
        data["issues"][0].pop("evidence_coverage")
        codes = {item["code"] for item in validate_case.validate_case(data)}
        self.assertIn("coverage.missing", codes)

    def test_invalid_coverage_state_is_error(self) -> None:
        data = load(ROOT / "examples" / "move-in-damp-wall" / "case.json")
        data["issues"][0]["evidence_coverage"]["baseline"] = "excellent"
        codes = {item["code"] for item in validate_case.validate_case(data)}
        self.assertIn("coverage.state", codes)

    def test_resolved_issue_requires_confirmed_coverage_closure(self) -> None:
        data = load(ROOT / "examples" / "incremental-repair" / "after.json")
        data["issues"][0]["evidence_coverage"]["closure"] = "partial"
        codes = {item["code"] for item in validate_case.validate_case(data)}
        self.assertIn("coverage.resolved_without_closure", codes)

    def test_deposit_itemization_cannot_be_marked_not_applicable_silently(self) -> None:
        data = load(ROOT / "examples" / "move-out-deposit" / "case.json")
        data["issues"][0]["evidence_coverage"]["itemization"] = "not-applicable"
        codes = {item["code"] for item in validate_case.validate_case(data)}
        self.assertIn("coverage.itemization_required", codes)

    def test_brief_has_exactly_three_actions(self) -> None:
        data = load(ROOT / "examples" / "quick-start-no-files" / "case.json")
        text = render_report.render_brief(data, False)
        block = text.split("## 现在先做的三件事", 1)[1].split("## 最小补证路径", 1)[0]
        self.assertEqual(len([line for line in block.splitlines() if line[:3] in {"1. ", "2. ", "3. "}]), 3)

    def test_brief_emergency_safety_precedes_actions(self) -> None:
        data = load(ROOT / "examples" / "emergency-gas-smell" / "case.json")
        text = render_report.render_brief(data, False)
        self.assertLess(text.find("## 安全优先"), text.find("## 现在先做的三件事"))
        self.assertIn("不要为了继续拍摄", text)

    def test_full_report_exposes_six_dimensions_without_score(self) -> None:
        data = load(ROOT / "examples" / "move-out-deposit" / "case.json")
        text = render_report.render(data, None, False)
        for label in ("当前状态", "入住基线", "时间锚点", "通知回应", "拆项依据", "关闭复查"):
            self.assertIn(label, text)
        self.assertIn("不是胜诉概率、责任分数或证据真实性评分", text)

    def test_deposit_minimum_path_prioritizes_itemization(self) -> None:
        data = load(ROOT / "examples" / "move-out-deposit" / "case.json")
        move = render_report.next_evidence_move(data["issues"][1], data["mode"])
        self.assertIn("逐项金额", move)
        self.assertIn("计算方式", move)

    def test_quick_example_is_reproducible(self) -> None:
        base = ROOT / "examples" / "quick-start-no-files"
        self.assertEqual(render_report.render_brief(load(base / "case.json"), False), (base / "output" / "brief.md").read_text(encoding="utf-8"))

    def test_brief_dynamic_fields_are_sanitized(self) -> None:
        data = load(ROOT / "examples" / "quick-start-no-files" / "case.json")
        data["property"]["label"] = MALICIOUS_MARKDOWN
        data["issues"][0]["next_actions"] = [MALICIOUS_MARKDOWN]
        data["issues"][0]["requested_resolution"] = MALICIOUS_MARKDOWN
        text = render_report.render_brief(data, False)
        self.assertIn("&lt;script&gt;", text)
        self.assertIn("blocked-link-scheme", text)
        assert_safe_markdown(self, text)

    def test_compare_cases_reports_coverage_change(self) -> None:
        base = ROOT / "examples" / "incremental-repair"
        payload = compare_cases.build_diff(load(base / "before.json"), load(base / "after.json"))
        issue = next(item for item in payload["issues"]["changed"] if item["id"] == "ISS-001")
        fields = {item["field"] for item in issue["changes"]}
        self.assertIn("evidence_coverage", fields)

    def test_package_identity_mismatch_is_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            copy = Path(temp) / ROOT.name
            shutil.copytree(ROOT, copy)
            path = copy / "evals" / "evals.json"
            payload = load(path)
            payload["skill_name"] = "different-skill-name"
            path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            codes = {item["code"] for item in validate_package.validate_package(copy)}
            self.assertIn("package.identity_name", codes)

    def test_package_invalid_json_is_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            copy = Path(temp) / ROOT.name
            shutil.copytree(ROOT, copy)
            (copy / "bad.json").write_text('{"broken":', encoding="utf-8")
            codes = {item["code"] for item in validate_package.validate_package(copy)}
            self.assertIn("package.json_invalid", codes)

    def test_package_machine_path_is_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            copy = Path(temp) / ROOT.name
            shutil.copytree(ROOT, copy)
            machine_path = "/" + "mnt/data/private-user/case"
            (copy / "leak.txt").write_text(machine_path, encoding="utf-8")
            codes = {item["code"] for item in validate_package.validate_package(copy)}
            self.assertIn("package.machine_path", codes)

    def test_reserved_skill_name_is_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            copy = Path(temp) / ROOT.name
            shutil.copytree(ROOT, copy)
            path = copy / "SKILL.md"
            source = path.read_text(encoding="utf-8").replace("name: tenancy-evidence-loop", "name: system", 1)
            path.write_text(source, encoding="utf-8")
            codes = {item["code"] for item in validate_package.validate_package(copy)}
            self.assertIn("skill.name_reserved", codes)

    def test_python_dynamic_execution_is_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            copy = Path(temp) / ROOT.name
            shutil.copytree(ROOT, copy)
            (copy / "scripts" / "unsafe.py").write_text("value = eval('1 + 1')\n", encoding="utf-8")
            codes = {item["code"] for item in validate_package.validate_package(copy)}
            self.assertIn("package.python_risk", codes)

    def test_external_policy_blocks_forbidden_identity_without_bundling_it(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            copy = Path(temp) / ROOT.name
            shutil.copytree(ROOT, copy)
            prior_identity = "forbidden-prior-identity"
            (copy / "stale.txt").write_text(prior_identity, encoding="utf-8")
            codes = {item["code"] for item in validate_package.validate_package(copy, forbidden_terms=[prior_identity])}
            self.assertIn("package.external_reference", codes)

    def test_deterministic_zip_revalidates_after_extract(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            archive_path = Path(temp) / "skill.zip"
            extracted = Path(temp) / "extracted"
            validate_package.create_deterministic_zip(ROOT, archive_path)
            with zipfile.ZipFile(archive_path) as archive:
                archive.extractall(extracted)
            self.assertEqual(validate_package.validate_package(extracted), [])


if __name__ == "__main__":
    unittest.main()
