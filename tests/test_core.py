"""Deterministic guarantees (standard library only; no model needed).
Run:  python3 -m unittest discover -s tests -v
"""
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from deposittrace.core import Dossier, apply_decisions, canon, register_incoming  # noqa: E402
from deposittrace.linking import gate, rule_kind, rule_link  # noqa: E402
from deposittrace import skill  # noqa: E402


def fresh():
    base = ROOT / "runs" / "_test_tmp"
    base.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(dir=base))  # inside the project, so local-path leaks would be caught
    shutil.copytree(ROOT / "cases" / "demo", tmp / "c", ignore=shutil.ignore_patterns("reports", "audit.jsonl"))
    for p in (tmp / "c" / "versions").glob("case_v*.json"):
        if p.name != "case_v1.json":
            p.unlink()
    return Dossier(tmp / "c")


class GateTests(unittest.TestCase):
    case = {"issues": [{"id": "ISS-001", "area": "东屋纱窗清洗", "amount": 60}], "materials": [["M1-L1", "东屋是书房"]]}

    def test_rejects_non_verbatim_quote(self):
        p = gate(self.case, "E1-L1", "收据：书房纱窗60元已收", {"issue": "ISS-001", "kind": "paid_receipt", "quote": "东屋纱窗", "context": ""})
        self.assertEqual(p.issue, "NONE")
        self.assertIn("quote_not_verbatim", p.gate)

    def test_rejects_unknown_issue_and_context(self):
        p = gate(self.case, "E1-L1", "书房纱窗", {"issue": "ISS-009", "kind": "paid_receipt", "quote": "书房纱窗", "context": "M9-L9"})
        self.assertEqual(p.issue, "NONE")
        self.assertIn("unknown_issue", p.gate)
        self.assertIn("unknown_context_line", p.gate)

    def test_invalid_json_is_unassigned(self):
        p = gate(self.case, "E1-L1", "x", None, "not json")
        self.assertEqual((p.issue, p.gate), ("NONE", ["invalid_json"]))

    def test_rule_kinds(self):
        self.assertEqual(rule_kind("估价单，尚未付费"), "quote")
        self.assertEqual(rule_kind("收据草稿，已划掉，从未收款"), "void_or_unpaid")
        self.assertEqual(rule_kind("收据：60元已收"), "paid_receipt")

    def test_rule_literal(self):
        c = {"issues": [{"id": "A", "area": "东屋纱窗清洗", "amount": 1}, {"id": "B", "area": "西屋纱窗清洗", "amount": 1}], "materials": []}
        self.assertEqual(rule_link(c, "E", "西屋纱窗清洗费已收").issue, "B")
        self.assertEqual(rule_link(c, "E", "纱窗清洗费已收").issue, "NONE")


class LoopTests(unittest.TestCase):
    def test_only_target_issue_changes_and_skill_validates(self):
        d = fresh()
        old = d.load(1)
        inc = register_incoming(d, "incoming/01_receipt.txt")
        s = apply_decisions(d, inc, [{"line_id": "E1-L1", "action": "accept", "issue": "ISS-002", "kind": "paid_receipt"}])
        new = d.load(2)
        for a, b in zip(old["issues"], new["issues"]):
            if a["id"] != "ISS-002":
                self.assertEqual(canon(a), canon(b))
        self.assertEqual(new["issues"][1]["evidence_coverage"]["itemization"], "confirmed")
        self.assertEqual(skill.validate_case(d.path(2))["returncode"], 0)
        self.assertTrue(all(s["untouched_issues_identical"].values()))

    def test_duplicate_not_counted_twice(self):
        d = fresh()
        inc = register_incoming(d, "incoming/01_receipt.txt")
        apply_decisions(d, inc, [{"line_id": "E1-L1", "action": "accept", "issue": "ISS-002", "kind": "paid_receipt"}])
        inc2 = register_incoming(d, "incoming/02_receipt_forwarded.txt")
        self.assertEqual(inc2["lines"][0]["duplicate_of_line"], "E1-L1")
        s = apply_decisions(d, inc2, [{"line_id": "E2-L1", "action": "accept", "issue": "ISS-002", "kind": "paid_receipt"}])
        self.assertIn("重复", s["changes"][0]["gap_added"])

    def test_amount_mismatch_is_partial(self):
        d = fresh()
        p = d.root / "incoming" / "x.txt"
        p.write_text("收据：西屋纱窗清洗55元，已收。\n", encoding="utf-8")
        inc = register_incoming(d, "incoming/x.txt")
        s = apply_decisions(d, inc, [{"line_id": "E1-L1", "action": "accept", "issue": "ISS-002", "kind": "paid_receipt"}])
        self.assertEqual(s["changes"][0]["itemization"][1], "partial")

    def test_reject_changes_no_issue(self):
        d = fresh()
        inc = register_incoming(d, "incoming/04_property_fee.txt")
        s = apply_decisions(d, inc, [{"line_id": "E1-L1", "action": "reject", "issue": "NONE", "kind": "paid_receipt"}])
        self.assertEqual(s["targets"], [])
        self.assertEqual([canon(i) for i in d.load(1)["issues"]], [canon(i) for i in d.load(2)["issues"]])

    def test_no_local_paths_in_audit_or_skill_output(self):
        from deposittrace.pipeline import finalize
        d = fresh()
        inc = register_incoming(d, "incoming/01_receipt.txt")
        s = apply_decisions(d, inc, [{"line_id": "E1-L1", "action": "accept", "issue": "ISS-002", "kind": "paid_receipt"}])
        res = finalize(d, s)
        text = (d.root / "audit.jsonl").read_text(encoding="utf-8")
        self.assertNotIn(str(Path.home()), text)
        self.assertNotIn(str(Path.home()), json.dumps(res, ensure_ascii=False))
        self.assertEqual(res["validate"]["returncode"], 0)

    def test_audit_log_is_append_only_jsonl(self):
        d = fresh()
        register_incoming(d, "incoming/01_receipt.txt")
        lines = (d.root / "audit.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertTrue(all(json.loads(l)["event"] for l in lines))


if __name__ == "__main__":
    unittest.main()


class DisputeViewTests(unittest.TestCase):
    """The dispute view is read-only: it must not change what Spark sees, and it must show linked evidence."""

    def test_display_fields_do_not_enter_spark_prompt(self):
        from deposittrace.linking import build_messages
        d = fresh()
        msgs = build_messages(d.link_case(), "E1-L1", "收据：睡觉那间的纱网清洗费60元已收。", guided=True)
        text = json.dumps(msgs, ensure_ascii=False)
        for marker in ("compare", "入住交接单（2025-03-01，双方签字）", "requested_resolution", "COM-002", "租客书面回复"):
            self.assertNotIn(marker, text)

    def test_compare_lines_exist_and_requests_differ(self):
        d = fresh()
        lines = {i for i, _ in d.material_lines()}
        for iss in d.meta["issues"]:
            for role in ("claim", "baseline", "checkout"):
                self.assertIn(iss["compare"][role], lines)
        reqs = [i["requested_resolution"] for i in d.load()["issues"]]
        self.assertEqual(len(set(reqs)), len(reqs))
        self.assertEqual(skill.validate_case(d.path(1))["json"]["summary"]["errors"], 0)

    def test_payload_lists_confirmed_evidence_per_issue(self):
        import web.server as srv
        d = fresh()
        old = srv.WORK
        try:
            srv.WORK = d.root
            inc = register_incoming(d, "incoming/01_receipt.txt")
            apply_decisions(d, inc, [{"line_id": "E1-L1", "action": "accept", "issue": "ISS-002", "kind": "paid_receipt"}])
            p = srv.case_payload()
        finally:
            srv.WORK = old
        self.assertEqual([x["line"] for x in p["linked"]["ISS-002"]], ["E1-L1"])
        self.assertEqual(p["linked"]["ISS-001"], [])
        self.assertEqual(p["compare"]["ISS-003"]["baseline"], "M1-L4")
