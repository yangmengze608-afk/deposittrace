"""Run the linking evaluation on dev or held-out.

Arms:
  skill_only   the installed skill has no linking step -> every line stays unassigned (NONE)
  rule         strong deterministic rule (literal name, alias map "A是B", unique object word, keyword kinds)
  spark_plain  local Spark, task prompt only
  spark_guided local Spark, task prompt + rules quoted from tenancy-evidence-loop SKILL.md
  system       full DepositTrace (configuration chosen on DEV only; see SYSTEM_CONFIG)

Spark calls are cached per (arm, case, line) in the output raw.jsonl so arms are not re-run.
Usage:  <venv python> eval/run_linking_eval.py dev|heldout  OUT_DIR
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import platform
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from deposittrace.linking import build_messages, gate, parse_json, rule_kind, rule_link, Proposal  # noqa: E402

# Chosen on DEV (see eval/DEV_NOTES.md). Frozen before the held-out run.
SYSTEM_CONFIG = {"literal_rule_shortcut": True, "spark": "guided", "rule_kind_override_on_negation": True}


def norm_dup(t: str) -> str:
    t = re.sub(r"^[（(【\[]?转发[）)】\]]?", "", t)
    return re.sub(r"\s+", "", t)


def system_link(case, eid, text, spark_obj, spark_raw):
    """Full system: literal rule shortcut -> otherwise guided Spark through the gate -> negation override."""
    if SYSTEM_CONFIG["literal_rule_shortcut"]:
        r = rule_link(case, eid, text)
        if r.issue != "NONE" and not r.gate:     # literal full-name match only
            r.source = "rule"
            return r
    p = gate(case, eid, text, spark_obj, spark_raw)
    p.source = "spark"
    if SYSTEM_CONFIG["rule_kind_override_on_negation"]:
        rk = rule_kind(text)
        if rk in ("void_or_unpaid", "quote") and p.kind != rk:
            p.gate.append(f"kind_override:{p.kind}->{rk}")
            p.kind = rk
    return p


def main(split, out_dir):
    cases = json.loads((ROOT / "eval" / f"{split}.json").read_text(encoding="utf-8"))
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    raw_path = out / "raw.jsonl"
    cache = {}
    if raw_path.exists():
        for l in raw_path.read_text(encoding="utf-8").splitlines():
            r = json.loads(l)
            cache[(r["arm"], r["case"], r["evidence_id"])] = r
    spark = None
    preds = []
    with open(raw_path, "a", encoding="utf-8") as fh:
        for case in cases:
            earlier, seen = [], {}
            for eid, text in case["evidence"]:
                case["_earlier_evidence"] = list(earlier)
                row = {"case": case["id"], "evidence_id": eid, "text": text, "gold": case["gold"][eid]}
                dup_of = seen.get(norm_dup(text))
                row["duplicate_of"] = dup_of
                spark_out = {}
                for arm, guided in (("spark_plain", False), ("spark_guided", True)):
                    key = (arm, case["id"], eid)
                    if key not in cache:
                        if spark is None:
                            from deposittrace.spark_local import SparkLocal
                            spark = SparkLocal()
                        msgs = build_messages(case, eid, text, guided)
                        g = spark.generate(msgs)
                        rec = {"arm": arm, "case": case["id"], "evidence_id": eid, "messages": msgs, **g}
                        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
                        fh.flush()
                        cache[key] = rec
                        print(split, case["id"], eid, arm, g["latency_s"], "s", repr(g["raw"][:80]), flush=True)
                    spark_out[arm] = cache[key]
                row["arms"] = {
                    "skill_only": Proposal(eid, "NONE", "not_payment", source="skill_only").to_dict(),
                    "rule": rule_link(case, eid, text).to_dict(),
                }
                for arm in ("spark_plain", "spark_guided"):
                    r = spark_out[arm]
                    p = gate(case, eid, text, parse_json(r["raw"]), r["raw"])
                    row["arms"][arm] = {**p.to_dict(), "latency_s": r["latency_s"]}
                g = spark_out["spark_guided"]
                sp = system_link(case, eid, text, parse_json(g["raw"]), g["raw"])
                row["arms"]["system"] = {**sp.to_dict(), "latency_s": 0.0 if sp.source == "rule" else g["latency_s"],
                                         "duplicate_flag": dup_of is not None}
                preds.append(row)
                earlier.append([eid, text])
                seen.setdefault(norm_dup(text), eid)
    meta = {
        "split": split, "finished": dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).isoformat(),
        "set_sha256": hashlib.sha256((ROOT / "eval" / f"{split}.json").read_bytes()).hexdigest(),
        "system_config": SYSTEM_CONFIG, "platform": platform.platform(),
        "model_revision": "d1b5f26071101c27fcd07728e7a7770e428281f4",
        "spark_load_seconds": getattr(spark, "load_seconds", None), "versions": getattr(spark, "versions", None),
    }
    (out / "predictions.json").write_text(json.dumps(preds, ensure_ascii=False, indent=1), encoding="utf-8")
    (out / "run_meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
