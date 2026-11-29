"""P1 end-to-end check on the demo case, without the web UI.

Processes cases/demo/incoming/* in order. Review decisions are SCRIPTED here (accept every proposal
that passed the gate, reject NONE) so the loop can be tested; the web workbench uses real clicks.
Works on a fresh copy of the demo case so the original stays at v1.
"""
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from deposittrace.core import Dossier, register_incoming, apply_decisions  # noqa: E402
from deposittrace.pipeline import Linker, finalize  # noqa: E402


def main(work):
    work = Path(work)
    if work.exists():
        shutil.rmtree(work)
    shutil.copytree(ROOT / "cases" / "demo", work, ignore=shutil.ignore_patterns("versions", "reports", "audit.jsonl"))
    (work / "versions").mkdir()
    shutil.copy(ROOT / "cases" / "demo" / "versions" / "case_v1.json", work / "versions" / "case_v1.json")
    d = Dossier(work)
    linker = Linker()
    log = []
    for f in sorted((work / "incoming").glob("*.txt")):
        inc = register_incoming(d, f"incoming/{f.name}")
        props = linker.propose(d, inc)
        decisions = []
        for p in props:
            pr = p["proposal"]
            act = "accept" if pr["issue"] != "NONE" else "reject"
            decisions.append({"line_id": p["line_id"], "action": act, "issue": pr["issue"], "kind": pr["kind"],
                              "proposal": pr, "scripted": True})
        summary = apply_decisions(d, inc, decisions, reviewer="scripted-p1-check")
        res = finalize(d, summary)
        log.append({"file": f.name, "proposals": [{k: v for k, v in p.items() if k != "spark_input"} for p in props],
                    "summary": summary, "validate_ok": (res["validate"]["json"] or {}).get("ok", res["validate"]["returncode"] == 0),
                    "compare": (res["compare"]["json"] or {}).get("summary")})
        print(f.name, "->", [(p["proposal"]["issue"], p["proposal"]["kind"], p["proposal"]["source"]) for p in props],
              "| v", summary["to_version"], "| untouched identical:", all(summary["untouched_issues_identical"].values()),
              "| validate rc", res["validate"]["returncode"], "| diff", (res["compare"]["json"] or {}).get("summary", {}).get("issues_changed"))
    (work / "p1_run_log.json").write_text(json.dumps(log, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else str(ROOT / "runs" / "p1_demo"))
