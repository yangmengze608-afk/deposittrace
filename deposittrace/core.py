"""DepositTrace core loop (deterministic parts).

materials -> numbered evidence lines -> link proposal (rule or local Spark) -> verbatim gate
-> human decision (accept / correct / reject) -> new case version for the skill
-> skill validate_case / compare_cases / render_report.

Guarantees enforced here, not by the model:
  * only the issue a human accepted is modified; every other issue is checked to be byte-identical
    (canonical JSON SHA-256) before the new version is written
  * a duplicate receipt (same normalised text or same file hash as an existing source) never adds a
    second itemization
  * nothing decides liability or legality; amounts are compared, not judged
"""
from __future__ import annotations

import copy
import datetime as dt
import hashlib
import json
import re
from pathlib import Path
from typing import Dict, List, Optional

TZ = dt.timezone(dt.timedelta(hours=8))
GAP_RECEIPT = re.compile(r"票据|收据|付款凭证|实际支出|实际施工|实际凭证")


def now() -> str:
    return dt.datetime.now(TZ).replace(microsecond=0).isoformat()


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def canon(obj) -> str:
    return sha256_bytes(json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8"))


def norm_text(t: str) -> str:
    t = re.sub(r"^[（(【\[]?转发[）)】\]]?", "", t.strip())
    return re.sub(r"\s+", "", t)


def amount_in(text: str) -> Optional[int]:
    m = re.findall(r"(\d+(?:\.\d+)?)\s*元", text)
    return int(float(m[-1])) if m else None


# ------------------------------------------------------------------ dossier
class Dossier:
    """A case folder: dossier.json + materials/*.txt + versions/case_vN.json + incoming/*.txt + audit.jsonl"""

    def __init__(self, root: Path):
        self.root = Path(root)
        self.meta = json.loads((self.root / "dossier.json").read_text(encoding="utf-8"))
        (self.root / "versions").mkdir(exist_ok=True)
        (self.root / "reports").mkdir(exist_ok=True)

    # numbered lines ------------------------------------------------
    def doc_lines(self, rel: str, doc_id: str) -> List[List[str]]:
        text = (self.root / rel).read_text(encoding="utf-8")
        lines = [l.strip() for l in text.splitlines() if l.strip()]
        return [[f"{doc_id}-L{i}", l] for i, l in enumerate(lines, 1)]

    def material_lines(self) -> List[List[str]]:
        out = []
        for m in self.meta["materials"]:
            out += self.doc_lines(m["file"], m["doc_id"])
        return out

    def link_case(self, version: Optional[int] = None) -> dict:
        """The compact view the linker sees: issues with amounts + all numbered material lines,
        plus lines of incoming documents already registered in this case."""
        case = self.load(version)
        amounts = {i["id"]: i["amount"] for i in self.meta["issues"]}
        issues = [{"id": i["id"], "area": i["area"], "amount": amounts.get(i["id"], "?")} for i in case["issues"]]
        mats = self.material_lines()
        for s in case["sources"]:
            if s.get("x_doc_id") and s["x_doc_id"] not in {m["doc_id"] for m in self.meta["materials"]}:
                mats += self.doc_lines(s["path"], s["x_doc_id"])
        return {"id": self.meta["case_id"], "issues": issues, "materials": mats}

    # versions -------------------------------------------------------
    def versions(self) -> List[int]:
        return sorted(int(p.stem.split("_v")[1]) for p in (self.root / "versions").glob("case_v*.json"))

    def path(self, v: int) -> Path:
        return self.root / "versions" / f"case_v{v}.json"

    def load(self, v: Optional[int] = None) -> dict:
        v = v or self.versions()[-1]
        return json.loads(self.path(v).read_text(encoding="utf-8"))

    # audit ------------------------------------------------------------
    def audit(self, event: str, **data):
        rec = {"at": now(), "event": event, **data}
        line = json.dumps(rec, ensure_ascii=False)
        # never persist absolute local paths (they contain the user's home directory)
        proj = str(Path(__file__).resolve().parents[1])
        line = line.replace(proj, "<project>").replace(str(Path.home()), "~")
        with open(self.root / "audit.jsonl", "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
        return rec


# ------------------------------------------------------------------ incoming evidence
def register_incoming(d: Dossier, rel: str) -> dict:
    """Number the lines of a newly arrived document and detect duplicates (no model involved)."""
    case = d.load()
    raw = (d.root / rel).read_bytes()
    file_hash = sha256_bytes(raw)
    existing_ids = [s.get("x_doc_id") for s in case["sources"]] + [m["doc_id"] for m in d.meta["materials"]]
    n = 1 + sum(1 for x in existing_ids if x and x.startswith("E"))
    doc_id = f"E{n}"
    lines = d.doc_lines(rel, doc_id)
    known = {}
    for s in case["sources"]:
        if s.get("x_doc_id") and (d.root / s["path"]).exists():
            for lid, t in d.doc_lines(s["path"], s["x_doc_id"]):
                known.setdefault(norm_text(t), lid)
    dup_file = next((s["id"] for s in case["sources"] if s.get("sha256") == file_hash), None)
    out = {"doc_id": doc_id, "file": rel, "sha256": file_hash, "duplicate_of_source": dup_file,
           "lines": [{"id": lid, "text": t, "duplicate_of_line": known.get(norm_text(t))} for lid, t in lines]}
    d.audit("incoming_registered", doc_id=doc_id, file=rel, sha256=file_hash,
            duplicate_of_source=dup_file, n_lines=len(lines))
    return out


def apply_decisions(d: Dossier, incoming: dict, decisions: List[dict], reviewer: str = "user") -> dict:
    """decisions: [{line_id, action: accept|correct|reject, issue, kind, proposal:{...}}]
    Writes case_v{n+1}.json. Returns a summary incl. the untouched-issue proof."""
    v_old = d.versions()[-1]
    old = d.load(v_old)
    new = copy.deepcopy(old)
    src_id = f"SRC-{len(old['sources']) + 101}"
    accepted = [x for x in decisions if x["action"] in ("accept", "correct") and x.get("issue") not in (None, "", "NONE")]
    targets = sorted({x["issue"] for x in accepted})
    new["sources"].append({
        "id": src_id, "kind": "receipt" if any(x.get("kind") == "paid_receipt" for x in accepted) else "document",
        "path": incoming["file"], "layer": "original",
        "provenance": "synthetic demo material received after move-out (DepositTrace)",
        "captured_or_received_at": now(), "sha256": incoming["sha256"], "derived_from": None,
        "notes": ("关联：" + "、".join(targets)) if targets else "未归项，待人工确认",
        "x_doc_id": incoming["doc_id"],
    })
    amounts = {i["id"]: i["amount"] for i in d.meta["issues"]}
    line_text = {l["id"]: l for l in incoming["lines"]}
    changes = []
    for x in accepted:
        iss = next(i for i in new["issues"] if i["id"] == x["issue"])
        line = line_text[x["line_id"]]
        if src_id not in iss["source_refs"]:
            iss["source_refs"].append(src_id)
        cov = iss.setdefault("evidence_coverage", {})
        before_item = cov.get("itemization", "unknown")
        amt, claimed = amount_in(line["text"]), amounts.get(iss["id"])
        kind = x.get("kind")
        if line.get("duplicate_of_line") or incoming.get("duplicate_of_source"):
            gap = f"{src_id} 与已登记凭证重复（{line.get('duplicate_of_line') or incoming.get('duplicate_of_source')}），不重复计入金额。"
        elif kind == "paid_receipt" and amt is not None and claimed is not None and amt == claimed:
            cov["itemization"] = "confirmed"
            iss["evidence_gaps"] = [g for g in iss["evidence_gaps"] if not GAP_RECEIPT.search(g)]
            gap = None
        elif kind == "paid_receipt":
            cov["itemization"] = "partial"
            gap = f"{src_id} 金额 {amt if amt is not None else '未写明'} 元，与扣款 {claimed} 元不一致或无法核对。"
        elif kind == "quote":
            gap = f"{src_id} 是报价/估价，不是实际付款凭证。"
        elif kind == "void_or_unpaid":
            gap = f"{src_id} 为作废或注明未收款的凭证，不能证明实际支出。"
        else:
            gap = f"{src_id} 不是付款凭证（例如承诺以后提供收据），仍缺实际凭证。"
        if gap and gap not in iss["evidence_gaps"]:
            iss["evidence_gaps"].append(gap)
        changes.append({"issue": iss["id"], "line": x["line_id"], "kind": kind, "amount": amt, "claimed": claimed,
                        "itemization": [before_item, cov.get("itemization")], "gap_added": gap})
    # untouched-issue proof: every non-target issue must be byte-identical
    old_h = {i["id"]: canon(i) for i in old["issues"]}
    new_h = {i["id"]: canon(i) for i in new["issues"]}
    untouched = {k: old_h[k] == new_h[k] for k in old_h if k not in targets}
    if not all(untouched.values()):
        raise RuntimeError(f"untouched issue changed: {untouched}")
    new["last_updated_at"] = now()
    v_new = v_old + 1
    d.path(v_new).write_text(json.dumps(new, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    summary = {"from_version": v_old, "to_version": v_new, "source_added": src_id, "targets": targets,
               "changes": changes, "untouched_issues_identical": untouched,
               "untouched_hashes": {k: new_h[k] for k in untouched}}
    d.audit("version_written", reviewer=reviewer, decisions=decisions, **summary)
    return summary
