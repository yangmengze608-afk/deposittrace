"""End-to-end DepositTrace loop. The linking logic is imported from the frozen evaluation
runner (eval/run_linking_eval.py: system_link) so the product and the evaluation use identical code.
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from typing import List, Optional

from . import skill
from .core import Dossier, apply_decisions, register_incoming
from .linking import build_messages, parse_json

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("run_linking_eval", ROOT / "eval" / "run_linking_eval.py")
_rle = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_rle)
system_link = _rle.system_link
SYSTEM_CONFIG = _rle.SYSTEM_CONFIG


class Linker:
    """Holds the local Spark model (loaded once)."""

    def __init__(self, spark=None):
        self._spark = spark

    @property
    def spark(self):
        if self._spark is None:
            from .spark_local import SparkLocal
            self._spark = SparkLocal()
        return self._spark

    def propose(self, d: Dossier, incoming: dict) -> List[dict]:
        case = d.link_case()
        earlier = []
        out = []
        for line in incoming["lines"]:
            case["_earlier_evidence"] = list(earlier)
            msgs = build_messages(case, line["id"], line["text"], guided=True)
            # literal-name shortcut needs no model call; ask Spark only when the rule cannot decide
            from .linking import rule_link
            r = rule_link(case, line["id"], line["text"])
            if SYSTEM_CONFIG["literal_rule_shortcut"] and r.issue != "NONE" and not r.gate:
                gen = {"raw": "", "latency_s": 0.0, "input_tokens": 0, "output_tokens": 0, "skipped": "literal_rule_shortcut"}
            else:
                gen = self.spark.generate(msgs)
            p = system_link(case, line["id"], line["text"], parse_json(gen["raw"]), gen["raw"])
            rec = {"line_id": line["id"], "text": line["text"], "duplicate_of_line": line.get("duplicate_of_line"),
                   "proposal": p.to_dict(), "spark": {k: gen.get(k) for k in ("raw", "latency_s", "input_tokens", "output_tokens", "skipped")},
                   "spark_input": msgs}
            d.audit("proposal", line_id=line["id"], source=p.source, issue=p.issue, kind=p.kind, quote=p.quote,
                    context=p.context, gate=p.gate, spark_raw=gen["raw"], latency_s=gen["latency_s"])
            out.append(rec)
            earlier.append([line["id"], line["text"]])
        return out


def finalize(d: Dossier, summary: dict) -> dict:
    """Run the skill's own validator, diff and reports on the new version."""
    v0, v1 = summary["from_version"], summary["to_version"]
    rep = d.root / "reports"
    res = {
        "validate": skill.validate_case(d.path(v1)),
        "compare": skill.compare(d.path(v0), d.path(v1), rep / f"change_v{v0}_to_v{v1}.md"),
        "brief": skill.render(d.path(v1), rep / f"brief_v{v1}.md", view="brief"),
        "full": skill.render(d.path(v1), rep / f"full_v{v1}.md", view="full"),
        "share": skill.render(d.path(v1), rep / f"share_v{v1}.md", view="full", share=True),
    }
    d.audit("skill_run", version=v1, **{k: {"cmd": x["cmd"], "returncode": x["returncode"], "json": x["json"]} for k, x in res.items()})
    return res
