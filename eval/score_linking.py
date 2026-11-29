"""Score predictions.json (standard library only; anyone can re-score from the saved outputs).

Metrics per arm (defined before the held-out run):
  link_correct      issue == gold issue (incl. NONE)                         / all lines
  wrong_link        assigned to an issue but gold is a DIFFERENT issue or NONE  (the dangerous error)
  unassigned_detect gold NONE predicted NONE                                 / gold NONE lines
  coverage          gold has an issue and prediction got it                  / gold non-NONE lines
  kind_correct      kind == gold kind                                        / all lines
  both_correct      issue and kind both correct                              / all lines
  context_correct   cited context line == gold context, where gold context is non-empty
  duplicates_flag   (system only) duplicate lines flagged
  median_latency_s  per line (Spark arms; system counts rule shortcuts as 0 s)
"""
import json
import statistics
import sys
from pathlib import Path

ARMS = ["skill_only", "rule", "spark_plain", "spark_guided", "system"]


def score(pred_path):
    rows = json.loads(Path(pred_path).read_text(encoding="utf-8"))
    res = {}
    for arm in ARMS:
        n = len(rows)
        lc = wl = kc = bc = cov = covn = un = unn = cc = ccn = 0
        lat, by_cat, errors = [], {}, []
        for r in rows:
            g, p = r["gold"], r["arms"][arm]
            ok = p["issue"] == g["issue"]
            lc += ok
            if p["issue"] != "NONE" and p["issue"] != g["issue"]:
                wl += 1
            if g["issue"] == "NONE":
                unn += 1
                un += p["issue"] == "NONE"
            else:
                covn += 1
                cov += ok
            kc += p["kind"] == g["kind"]
            bc += ok and p["kind"] == g["kind"]
            if g["context"]:
                ccn += 1
                cc += p.get("context") == g["context"]
            if "latency_s" in p:
                lat.append(p["latency_s"])
            c = by_cat.setdefault(g["cat"], [0, 0])
            c[0] += ok and p["kind"] == g["kind"]
            c[1] += 1
            if not (ok and p["kind"] == g["kind"]):
                errors.append({"case": r["case"], "line": r["evidence_id"], "gold": [g["issue"], g["kind"]],
                               "pred": [p["issue"], p["kind"]], "gate": p.get("gate"), "raw": p.get("raw", "")[:160]})
        res[arm] = {"link_correct": [lc, n], "wrong_link": wl, "unassigned_detect": [un, unn],
                    "coverage": [cov, covn], "kind_correct": [kc, n], "both_correct": [bc, n],
                    "context_correct": [cc, ccn] if arm not in ("skill_only", "rule") else None,
                    "median_latency_s": statistics.median(lat) if lat else None,
                    "by_category_both_correct": by_cat, "errors": errors}
        if arm == "system":
            d = [r for r in rows if r["gold"]["cat"] == "duplicate"]
            res[arm]["duplicates_flagged"] = [sum(r["arms"]["system"].get("duplicate_flag", False) for r in d), len(d)]
            res[arm]["false_duplicate_flags"] = sum(r["arms"]["system"].get("duplicate_flag", False) for r in rows if r["gold"]["cat"] != "duplicate")
    return res


if __name__ == "__main__":
    res = score(sys.argv[1])
    out = Path(sys.argv[1]).with_name("score.json")
    out.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    for arm, m in res.items():
        print(f"{arm:13s} link {m['link_correct']} wrong {m['wrong_link']} none-detect {m['unassigned_detect']} "
              f"cover {m['coverage']} kind {m['kind_correct']} both {m['both_correct']} ctx {m['context_correct']} "
              f"lat {m['median_latency_s']}" + (f" dup {m.get('duplicates_flagged')}" if arm == 'system' else ""))
