"""Thin wrappers around the INSTALLED SkillHub skill scripts (global/tenancy-evidence-loop 2.1.0).
The skill files are never modified; scripts run with `python3 -B -E -s` in a subprocess (-B: no __pycache__ inside the installed skill).
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILL_DIR = ROOT / ".claude" / "skills" / "tenancy-evidence-loop"
PY = sys.executable if Path(sys.executable).name.startswith("python3") else "python3"


def _run(script: str, *args: str) -> dict:
    cmd = ["python3", "-B", "-E", "-s", str(SKILL_DIR / "scripts" / script), *args]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    # never log or display absolute local paths (they contain the user's home directory)
    clean = lambda s: s.replace(str(ROOT), "<project>").replace(str(Path.home()), "~")  # noqa: E731
    out = {"cmd": " ".join(["python3", "-B", "-E", "-s", f"<skill>/scripts/{script}", *[Path(a).name if "/" in a else a for a in args]]),
           "returncode": p.returncode, "stdout": clean(p.stdout), "stderr": clean(p.stderr[-2000:])}
    try:
        out["json"] = json.loads(out["stdout"])
    except json.JSONDecodeError:
        out["json"] = None
    return out


def skill_metadata() -> dict:
    return json.loads((SKILL_DIR / ".skillhub" / "metadata.json").read_text(encoding="utf-8"))


def validate_case(case_path: Path) -> dict:
    return _run("validate_case.py", "--case", str(case_path), "--format", "json")


def render(case_path: Path, out_path: Path, view: str = "full", share: bool = False) -> dict:
    args = ["--case", str(case_path), "--output", str(out_path), "--view", view]
    if share:
        args.append("--share-copy")
    return _run("render_report.py", *args)


def compare(before: Path, after: Path, out_path: Path) -> dict:
    return _run("compare_cases.py", "--before", str(before), "--after", str(after), "--output", str(out_path))


def manifest(input_dir: Path, out_dir: Path, case_id: str) -> dict:
    return _run("evidence_manifest.py", "--input", str(input_dir), "--output-dir", str(out_dir),
                "--case-id", case_id, "--root-label", "originals")
