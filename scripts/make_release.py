"""Build the public package in release/DepositTrace/ (nothing is uploaded).

Included: code, web, tests, demo case, eval sets + frozen records + raw outputs, P0 verification,
installed skill (unmodified, MIT, needed for reproduction), docs, demo screenshots/video.
Excluded: model weights, venvs, node_modules, working copies, caches.
Text files are scanned: absolute local paths are replaced with <project> / ~ and the result is
reported; any remaining hit fails the build.
"""
import hashlib
import json
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "release" / "DepositTrace"
INCLUDE = ["README.md", "REPRODUCE.md", "THIRD_PARTY_NOTICES.md", "start_mac.sh", "start_mac.command", "requirements-model.txt", ".gitignore", "deposittrace", "web", "tests", "cases/demo", "eval", "p0_skill_verification",
           "scripts", "demo", ".claude/skills/tenancy-evidence-loop", "skill_install_log.json",
           "runs/p1_demo"]
EXCLUDE_PARTS = {"__pycache__", "clean_copy", "node_modules", ".venv", "models", "skillhub_metadata_moved", "video", "local.env", ".DS_Store"}
TEXT = {".py", ".md", ".json", ".jsonl", ".txt", ".html", ".csv", ".log", ".sha256", ".sh", ".command"}
HOME = str(Path.home())
ALLOW_PUBLIC = ["yangmengze608-afk"]
LEAK_PATTERNS = [Path.home().name, "/Us" + "ers/", r"sk-[A-Za-z0-9]{16,}", "xfyun_" + "api_key", r"[A-Za-z0-9._%+-]+@gmail\.com",
                 "608" + "tt", r"(?i)bearer\s+[a-z0-9]{20,}", r"hf_[A-Za-z0-9]{30,}", r"ghp_[A-Za-z0-9]{30,}"]


def main():
    if OUT.exists():
        shutil.rmtree(OUT)
    files = []
    for inc in INCLUDE:
        src = ROOT / inc
        paths = [src] if src.is_file() else [p for p in src.rglob("*") if p.is_file()]
        for p in paths:
            rel = p.relative_to(ROOT)
            if set(rel.parts) & EXCLUDE_PARTS:
                continue
            dst = OUT / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            if p.suffix in TEXT:
                t = p.read_text(encoding="utf-8", errors="strict")
                t2 = t.replace(str(ROOT), "<project>").replace(HOME, "~")
                dst.write_text(t2, encoding="utf-8")
                shutil.copymode(p, dst)
                if t2 != t:
                    files.append((str(rel), "paths_sanitized"))
            else:
                shutil.copy2(p, dst)
    leaks = []
    for p in OUT.rglob("*"):
        if p.is_file() and p.suffix in TEXT:
            t = p.read_text(encoding="utf-8")
            for a in ALLOW_PUBLIC:          # the entrant's own public profile handle, listed on purpose
                t = t.replace(a, "")
            for pat in LEAK_PATTERNS:
                if re.search(pat, t):
                    leaks.append((str(p.relative_to(OUT)), pat))
    manifest = {str(p.relative_to(OUT)): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in sorted(OUT.rglob("*")) if p.is_file()}
    (OUT / "RELEASE_MANIFEST.json").write_text(json.dumps({"sanitized": files, "files": manifest}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(len(manifest), "files;", len(files), "sanitized;", "leaks:", leaks)
    if leaks:
        sys.exit(1)


if __name__ == "__main__":
    main()
