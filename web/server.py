"""DepositTrace local workbench. Binds to 127.0.0.1 only; no external requests.

Run (needs the Python env that has torch + transformers for local Spark):
    <venv>/bin/python web/server.py [--port 8770] [--fresh]

Works on a working copy (runs/workbench_case) so cases/demo stays at version 1.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from deposittrace import skill  # noqa: E402
from deposittrace.core import Dossier, apply_decisions, canon, register_incoming  # noqa: E402
from deposittrace.pipeline import Linker, finalize, SYSTEM_CONFIG  # noqa: E402

WORK = ROOT / "runs" / "workbench_case"
LOCK = threading.Lock()
STATE = {"linker": Linker(), "pending": None}


def reset_case():
    if WORK.exists():
        shutil.rmtree(WORK)
    shutil.copytree(ROOT / "cases" / "demo", WORK, ignore=shutil.ignore_patterns("reports", "audit.jsonl"))
    for p in (WORK / "versions").glob("case_v*.json"):
        if p.name != "case_v1.json":
            p.unlink()
    STATE["pending"] = None


def case_payload():
    d = Dossier(WORK)
    case = d.load()
    registered = {s["path"] for s in case["sources"]}
    incoming = sorted(f"incoming/{p.name}" for p in (WORK / "incoming").glob("*.txt"))
    amounts = {i["id"]: i["amount"] for i in d.meta["issues"]}
    docs = []
    for m in d.meta["materials"]:
        docs.append({"doc_id": m["doc_id"], "file": m["file"], "kind": m["kind"], "lines": d.doc_lines(m["file"], m["doc_id"])})
    for s in case["sources"]:
        if s.get("x_doc_id", "").startswith("E"):
            docs.append({"doc_id": s["x_doc_id"], "file": s["path"], "kind": s["kind"], "source_id": s["id"],
                         "lines": d.doc_lines(s["path"], s["x_doc_id"])})
    for doc, m in zip(docs, d.meta["materials"]):
        doc["label"] = m.get("label", m["file"])
    all_audit = []
    if (WORK / "audit.jsonl").exists():
        all_audit = [json.loads(l) for l in (WORK / "audit.jsonl").read_text(encoding="utf-8").splitlines()]
    audit = all_audit[-60:]
    # Read-only view helpers (no new judgement): which evidence lines a person linked to each issue,
    # taken from the append-only audit log, and the fixed comparison lines of the demo dossier.
    linked = {i["id"]: [] for i in d.meta["issues"]}
    for a in all_audit:
        if a.get("event") == "version_written":
            for c in a.get("changes", []):
                linked.setdefault(c["issue"], []).append({
                    "line": c["line"], "kind": c["kind"], "amount": c.get("amount"),
                    "duplicate": "重复" in (c.get("gap_added") or "")})
    compare = {i["id"]: i.get("compare", {}) for i in d.meta["issues"]}
    meta = skill.skill_metadata()
    return {
        "title": d.meta["title"], "case": case, "amounts": amounts, "versions": d.versions(), "docs": docs,
        "deposit": d.meta.get("deposit"), "compare": compare, "linked": linked,
        "incoming": [{"file": f, "registered": f in registered,
                      "preview": (WORK / f).read_text(encoding="utf-8").strip()[:60]} for f in incoming],
        "reports": sorted(p.name for p in (WORK / "reports").glob("*.md")) if (WORK / "reports").exists() else [],
        "audit": audit, "pending": STATE["pending"],
        "skill": {"coordinate": f"{meta['namespace']}/{meta['slug']}", "version": meta["version"],
                  "versionId": meta["versionId"], "fingerprint": meta["fingerprint"]},
        "model": {"name": "Spark-X2.6-4B", "revision": "d1b5f260", "precision": "BF16", "runtime": "transformers 4.57.1 · MPS",
                  "loaded": STATE["linker"]._spark is not None},
        "system_config": SYSTEM_CONFIG,
    }


def provenance():
    """Read-only facts for reviewers: install record, package fingerprint, native checks, evaluation."""
    def read(p):
        p = ROOT / p
        return p.read_text(encoding="utf-8") if p.exists() else None
    meta = skill.skill_metadata()
    ev = {}
    for split, d in (("dev", "eval/runs/dev_v1/score.json"), ("heldout", "eval/runs/heldout_final/score.json")):
        s = read(d)
        if s:
            s = json.loads(s)
            ev[split] = {arm: {k: m[k] for k in ("link_correct", "wrong_link", "unassigned_detect", "coverage", "kind_correct", "both_correct", "median_latency_s")}
                         for arm, m in s.items()}
    return {
        "install_command": "skillhub install global/tenancy-evidence-loop --version 2.1.0 --scope project --agent claude-code --registry https://skill.xfyun.cn",
        "cli": "@astron-team/skillhub 0.3.1 (project-local, --ignore-scripts)",
        "install_log": json.loads((read("skill_install_log.json") or "{}").replace(str(ROOT), "<project>")),
        "skill": {k: meta[k] for k in ("registry", "namespace", "slug", "version", "versionId", "fingerprint")},
        "skill_files": len(meta["files"]),
        "hash_check": (read("p0_skill_verification/hash_check.txt") or "").strip(),
        "native_evals": (read("p0_skill_verification/run_evals.txt") or "").strip().splitlines()[-1:] ,
        "model": {"repo": "XHToken/Spark-X2.6-4B", "revision": "d1b5f26071101c27fcd07728e7a7770e428281f4",
                  "note": "safetensors LFS hashes identical to HF main 64ca8f2a (checked 2026-11-28)",
                  "precision": "bfloat16, no quantization", "runtime": "transformers 4.57.1, torch 2.14.1, MPS (Apple M3 16 GB)",
                  "decoding": "greedy, enable_thinking=False, max_new_tokens=120"},
        "system_config": SYSTEM_CONFIG, "eval": ev,
    }


def safe_case_file(rel: str) -> Path:
    p = (WORK / rel).resolve()
    if not str(p).startswith(str(WORK.resolve()) + "/") or not p.is_file():
        raise ValueError("bad path")
    return p


class H(BaseHTTPRequestHandler):
    server_version = "DepositTrace/1.0"

    def log_message(self, fmt, *args):
        sys.stderr.write("[web] " + fmt % args + "\n")

    def _host_ok(self):
        host = (self.headers.get("Host") or "").split(":")[0]
        return host in ("127.0.0.1", "localhost")

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if not self._host_ok():
            return self._send(403, {"error": "host"})
        u = urlparse(self.path)
        q = parse_qs(u.query)
        try:
            if u.path in ("/", "/index.html"):
                return self._send(200, (ROOT / "web" / "index.html").read_bytes(), "text/html; charset=utf-8")
            if u.path == "/api/case":
                with LOCK:
                    return self._send(200, case_payload())
            if u.path == "/api/file":
                return self._send(200, {"text": safe_case_file(q["path"][0]).read_text(encoding="utf-8")})
            if u.path == "/api/report":
                name = Path(q["name"][0]).name
                return self._send(200, {"name": name, "text": safe_case_file(f"reports/{name}").read_text(encoding="utf-8")})
            if u.path == "/api/provenance":
                return self._send(200, provenance())
            if u.path == "/api/version":
                v = int(q["v"][0])
                return self._send(200, json.loads(Dossier(WORK).path(v).read_text(encoding="utf-8")))
        except (KeyError, ValueError, FileNotFoundError) as e:
            return self._send(400, {"error": str(e)})
        return self._send(404, {"error": "not found"})

    def do_POST(self):
        if not self._host_ok():
            return self._send(403, {"error": "host"})
        origin = self.headers.get("Origin")
        if origin and urlparse(origin).hostname not in ("127.0.0.1", "localhost"):
            return self._send(403, {"error": "origin"})
        if "application/json" not in (self.headers.get("Content-Type") or ""):
            return self._send(415, {"error": "json only"})
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        u = urlparse(self.path)
        try:
            with LOCK:
                if u.path == "/api/reset":
                    reset_case()
                    return self._send(200, {"ok": True})
                d = Dossier(WORK)
                if u.path == "/api/incoming":
                    rel = body["file"]
                    safe_case_file(rel)
                    if STATE["pending"]:
                        return self._send(409, {"error": "先处理当前待审核的材料"})
                    inc = register_incoming(d, rel)
                    props = STATE["linker"].propose(d, inc)
                    STATE["pending"] = {"incoming": inc, "proposals": props}
                    return self._send(200, STATE["pending"])
                if u.path == "/api/decide":
                    pend = STATE["pending"]
                    if not pend:
                        return self._send(409, {"error": "no pending material"})
                    issue_ids = {i["id"] for i in d.load()["issues"]} | {"NONE"}
                    decisions = []
                    for x in body["decisions"]:
                        if x["action"] not in ("accept", "correct", "reject") or x.get("issue", "NONE") not in issue_ids:
                            return self._send(400, {"error": "bad decision"})
                        prop = next(p["proposal"] for p in pend["proposals"] if p["line_id"] == x["line_id"])
                        decisions.append({**x, "proposal": prop})
                    old = d.load()
                    summary = apply_decisions(d, pend["incoming"], decisions, reviewer="workbench-user")
                    res = finalize(d, summary)
                    STATE["pending"] = None
                    new = d.load()
                    return self._send(200, {
                        "summary": summary,
                        "validate": res["validate"]["json"] or {"returncode": res["validate"]["returncode"], "stdout": res["validate"]["stdout"]},
                        "compare": (res["compare"]["json"] or {}).get("summary"),
                        "reports": {k: Path(res[k]["json"]["output"]).name for k in ("brief", "full", "share") if res[k]["json"]}
                                   | {"change": f"change_v{summary['from_version']}_to_v{summary['to_version']}.md"},
                        "issue_hashes": {i["id"]: [canon(i), canon(j)] for i, j in zip(old["issues"], new["issues"])},
                        "skill_commands": [res[k]["cmd"] for k in ("validate", "compare", "brief", "full", "share")],
                    })
        except (KeyError, ValueError) as e:
            return self._send(400, {"error": str(e)})
        return self._send(404, {"error": "not found"})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8770)
    ap.add_argument("--fresh", action="store_true", help="reset the working copy to version 1")
    ap.add_argument("--preload", action="store_true", help="load Spark before serving")
    a = ap.parse_args()
    if a.fresh or not WORK.exists():
        reset_case()
    if a.preload:
        STATE["linker"].spark  # noqa: B018
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), H)
    print(f"DepositTrace workbench: http://127.0.0.1:{a.port}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
