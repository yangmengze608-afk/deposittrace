#!/usr/bin/env python3
"""Validate a Skill directory and optionally build a deterministic ZIP.

The validator enforces structure, encoding, content signatures, frontmatter,
package hygiene, credential scanning and reproducible packaging.
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import sys
import zipfile
from pathlib import Path, PurePosixPath
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

MAX_PACKAGE_BYTES = 100 * 1024 * 1024
MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_FILES = 500
ALLOWED_EXTENSIONS = {
    ".md", ".txt", ".json", ".yaml", ".yml", ".html", ".css", ".csv", ".pdf",
    ".toml", ".xml", ".xsd", ".xsl", ".dtd", ".ini", ".cfg", ".env",
    ".js", ".cjs", ".mjs", ".ts", ".py", ".sh", ".rb", ".go", ".rs", ".java", ".kt", ".lua", ".sql", ".r", ".bat", ".ps1", ".zsh", ".bash",
    ".png", ".jpg", ".jpeg", ".svg", ".gif", ".webp", ".ico",
    ".doc", ".xls", ".ppt", ".docx", ".xlsx", ".pptx",
}
TEXT_EXTENSIONS = {
    ".md", ".txt", ".json", ".yaml", ".yml", ".html", ".css", ".csv",
    ".toml", ".xml", ".xsd", ".xsl", ".dtd", ".ini", ".cfg", ".env",
    ".js", ".cjs", ".mjs", ".ts", ".py", ".sh", ".rb", ".go", ".rs", ".java", ".kt", ".lua", ".sql", ".r", ".bat", ".ps1", ".zsh", ".bash", ".svg",
}
NAME_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?$")
REFERENCE_RE = re.compile(r"(?<![A-Za-z0-9_.-])((?:references|templates|schemas|scripts|examples|evals)/[A-Za-z0-9_./-]+)")
README_IMAGE_RE = re.compile(r"!\s*\[|<\s*(?:img|picture|source)\b", re.IGNORECASE)
RESERVED_NAMES = {
    "admin", "api", "dashboard", "search", "auth", "me", "global",
    "system", "static", "assets", "health",
}
MACHINE_PATH_PATTERNS = (
    re.compile(r"(?i)(?:^|[\s'\"`(])(?:[A-Za-z]:[\\/](?:Users|Documents|Desktop|Downloads|Temp|tmp)[\\/])"),
    re.compile(r"(?:^|[\s'\"`(])/(?:mnt/data|home|Users|private/var/folders|tmp)/"),
)

MARKDOWN_SAFETY_MODULE = "scripts/markdown_safety.py"
MARKDOWN_PRODUCERS = (
    "scripts/render_report.py",
    "scripts/compare_cases.py",
    "scripts/evidence_manifest.py",
)
MARKDOWN_REQUIRED_FUNCTIONS = {
    "markdown_inline",
    "markdown_table_cell",
    "assert_markdown_output_safe",
}
MARKDOWN_REQUIRED_IMPORTS = MARKDOWN_REQUIRED_FUNCTIONS


def add(findings: List[Dict[str, str]], level: str, code: str, path: str, message: str) -> None:
    findings.append({"level": level, "code": code, "path": path, "message": message})


def ignored_path(path: Path) -> bool:
    parts = set(path.parts)
    return bool(
        "__MACOSX" in parts
        or "__pycache__" in parts
        or ".pytest_cache" in parts
        or path.name == ".DS_Store"
        or path.name.startswith("._")
        or path.suffix == ".pyc"
    )


def all_files(root: Path) -> List[Path]:
    return sorted((path for path in root.rglob("*") if path.is_file() and not ignored_path(path.relative_to(root))), key=lambda item: item.relative_to(root).as_posix())


def read_utf8(path: Path) -> Tuple[Optional[str], Optional[str]]:
    try:
        data = path.read_bytes()
    except OSError as exc:
        return None, str(exc)
    if b"\x00" in data:
        return None, "contains NUL byte"
    try:
        return data.decode("utf-8"), None
    except UnicodeDecodeError as exc:
        return None, str(exc)


def parse_frontmatter(text: str) -> Tuple[Dict[str, str], Optional[str]]:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, "SKILL.md 必须以 YAML frontmatter 起始。"
    try:
        end = next(index for index, line in enumerate(lines[1:], start=1) if line.strip() == "---")
    except StopIteration:
        return {}, "SKILL.md 的 frontmatter 缺少结束分隔线。"
    values: Dict[str, str] = {}
    for raw in lines[1:end]:
        if not raw or raw[0].isspace() or raw.lstrip().startswith("#") or ":" not in raw:
            continue
        key, value = raw.split(":", 1)
        values[key.strip()] = value.strip().strip('"\'')
    return values, None


def term_present(text: str, term: str) -> bool:
    """Match a caller-supplied caller-supplied policy term without echoing it in findings."""
    cleaned = term.strip()
    if not cleaned:
        return False
    if any("\u4e00" <= char <= "\u9fff" for char in cleaned):
        return cleaned in text
    escaped = re.escape(cleaned)
    return re.search(rf"(?<![A-Za-z0-9]){escaped}(?![A-Za-z0-9])", text, re.IGNORECASE) is not None


def external_reference_hits(text: str, forbidden_terms: Sequence[str] = ()) -> List[str]:
    """Detect links/domains plus optional terms supplied from outside the package."""
    hits: List[str] = []
    scheme = r"\b[A-Za-z][A-Za-z0-9+.\-]{2,}" + re.escape("://")
    web_prefix = "w" + r"ww\."
    domain = r"\b(?:[A-Za-z0-9-]+\.)+(?:com|org|net|io|cn|gov|edu|dev|ai)\b"
    doi = r"\b10\.\d{4,9}/[-._;()/:A-Za-z0-9]+\b"
    for label, pattern in (
        ("scheme-link", scheme),
        ("web-prefix", web_prefix),
        ("bare-domain", domain),
        ("identifier-link", doi),
    ):
        if re.search(pattern, text, re.IGNORECASE):
            hits.append(label)
    for index, term in enumerate(forbidden_terms, start=1):
        if term_present(text, term):
            hits.append(f"forbidden-term-{index:02d}")
    return sorted(set(hits))


def load_forbidden_terms(inline: Sequence[str], files: Sequence[str]) -> List[str]:
    """Load optional policy terms from CLI arguments or files outside the Skill tree."""
    terms = [item.strip() for item in inline if item.strip()]
    for raw_path in files:
        path = Path(raw_path)
        text, error = read_utf8(path)
        if error or text is None:
            raise OSError(f"无法读取禁用词策略文件 {path}: {error}")
        for raw in text.splitlines():
            item = raw.strip()
            if item and not item.startswith("#"):
                terms.append(item)
    # Preserve order while removing exact duplicates.
    return list(dict.fromkeys(terms))


def scan_secret_like(text: str) -> List[str]:
    prefix_a = "A" + "KI" + "A"
    prefix_b = "g" + "hp_"
    prefix_c = "s" + "k-"
    patterns = [
        ("cloud-access-key", re.compile(r"\b" + re.escape(prefix_a) + r"[A-Z0-9]{16}\b")),
        ("prefixed-personal-token", re.compile(r"\b" + re.escape(prefix_b) + r"[A-Za-z0-9]{20,}\b")),
        ("prefixed-api-token", re.compile(r"\b" + re.escape(prefix_c) + r"[A-Za-z0-9_-]{20,}\b")),
        (
            "generic-secret-assignment",
            re.compile(r"(?i)\b(?:api[_-]?key|access[_-]?key|secret|password|token)\b\s*[:=]\s*[\"']?([A-Za-z0-9_\-/.+]{12,})"),
        ),
    ]
    placeholders = {
        "your", "example", "sample", "placeholder", "changeme", "replace", "dummy", "mock", "test", "fake", "todo", "xxx", "redacted"
    }
    hits: List[str] = []
    for label, pattern in patterns:
        for match in pattern.finditer(text):
            value = match.group(1) if match.lastindex else match.group(0)
            lower = value.lower()
            if any(item in lower for item in placeholders):
                continue
            stripped = set(value)
            if stripped and stripped.issubset({"x", "X", "*", "-"}):
                continue
            hits.append(label)
            break
    return hits


def has_machine_path(text: str) -> bool:
    """Detect persisted workstation or temporary paths that harm portability/privacy."""

    return any(pattern.search(text) for pattern in MACHINE_PATH_PATTERNS)


def dotted_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        prefix = dotted_name(node.value)
        return f"{prefix}.{node.attr}" if prefix else node.attr
    return ""


def scan_python_risks(text: str, filename: str) -> List[str]:
    """Conservative SAST for dynamic execution, shelling and undeclared networking."""

    try:
        tree = ast.parse(text, filename=filename)
    except SyntaxError:
        return []  # Syntax is reported separately by compile and package checks.

    risky_calls = {
        "eval": "dynamic-eval",
        "exec": "dynamic-exec",
        "os.system": "shell-exec",
        "os.popen": "shell-exec",
        "subprocess.Popen": "subprocess",
        "subprocess.run": "subprocess",
        "subprocess.call": "subprocess",
        "subprocess.check_call": "subprocess",
        "subprocess.check_output": "subprocess",
        "pickle.load": "unsafe-deserialization",
        "pickle.loads": "unsafe-deserialization",
        "marshal.load": "unsafe-deserialization",
        "marshal.loads": "unsafe-deserialization",
        "yaml.load": "unsafe-yaml-load",
    }
    network_modules = {"requests", "httpx", "aiohttp", "socket", "urllib.request", "http.client"}
    hits: List[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            name = dotted_name(node.func)
            if name in risky_calls:
                hits.append(risky_calls[name])
            if name.startswith("subprocess."):
                for keyword in node.keywords:
                    if keyword.arg == "shell" and isinstance(keyword.value, ast.Constant) and keyword.value.value is True:
                        hits.append("subprocess-shell-true")
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name in network_modules:
                    hits.append("network-import")
        elif isinstance(node, ast.ImportFrom):
            if node.module in network_modules:
                hits.append("network-import")
    return sorted(set(hits))


def validate_binary_signature(path: Path, data: bytes) -> Optional[str]:
    ext = path.suffix.lower()
    if ext == ".png" and not data.startswith(bytes.fromhex("89504e470d0a1a0a")):
        return "PNG 文件头不正确。"
    if ext in {".jpg", ".jpeg"} and not data.startswith(bytes.fromhex("ffd8ff")):
        return "JPEG 文件头不正确。"
    if ext == ".gif" and not data.startswith(b"GIF8"):
        return "GIF 文件头不正确。"
    if ext == ".webp" and not (len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP"):
        return "WebP 文件头不正确。"
    if ext == ".pdf" and not data.startswith(b"%PDF"):
        return "PDF 文件头不正确。"
    if ext == ".ico" and not data.startswith(bytes.fromhex("00000100")):
        return "ICO 文件头不正确。"
    return None


def validate_markdown_safety_wiring(root: Path, findings: List[Dict[str, str]]) -> None:
    """Require every Markdown producer to use the shared fail-closed policy."""

    module_path = root / MARKDOWN_SAFETY_MODULE
    module_text, module_error = read_utf8(module_path) if module_path.is_file() else (None, "missing")
    if module_error or module_text is None:
        add(findings, "error", "package.markdown_safety_module", MARKDOWN_SAFETY_MODULE, "缺少可读取的统一 Markdown 输出安全模块。")
        return
    try:
        module_tree = ast.parse(module_text, filename=MARKDOWN_SAFETY_MODULE)
    except SyntaxError as exc:
        add(findings, "error", "package.markdown_safety_syntax", MARKDOWN_SAFETY_MODULE, f"统一 Markdown 输出安全模块语法错误：{exc.msg}。")
        return
    module_functions = {node.name for node in module_tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
    has_html_escape = any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "html"
        and node.func.attr == "escape"
        for node in ast.walk(module_tree)
    )
    if not MARKDOWN_REQUIRED_FUNCTIONS.issubset(module_functions) or not has_html_escape:
        add(
            findings,
            "error",
            "package.markdown_safety_contract",
            MARKDOWN_SAFETY_MODULE,
            "统一模块缺少正文编码、表格编码、HTML 转义或最终成品审计契约。",
        )

    for rel in MARKDOWN_PRODUCERS:
        path = root / rel
        producer_text, producer_error = read_utf8(path) if path.is_file() else (None, "missing")
        if producer_error or producer_text is None:
            add(findings, "error", "package.markdown_producer", rel, "Markdown 生产器缺失或不可读。")
            continue
        try:
            producer_tree = ast.parse(producer_text, filename=rel)
        except SyntaxError as exc:
            add(findings, "error", "package.markdown_producer_syntax", rel, f"Markdown 生产器语法错误：{exc.msg}。")
            continue
        imported: set[str] = set()
        for node in producer_tree.body:
            if isinstance(node, ast.ImportFrom) and node.module == "markdown_safety":
                imported.update(alias.asname or alias.name for alias in node.names)

        unsafe_output_functions: List[str] = []
        output_functions = [
            node for node in producer_tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and any(isinstance(child, ast.Return) and isinstance(child.value, ast.Name) and child.value.id == "output" for child in ast.walk(node))
        ]
        for function in output_functions:
            call_lines = [
                getattr(child, "lineno", 0)
                for child in ast.walk(function)
                if isinstance(child, ast.Call)
                and isinstance(child.func, ast.Name)
                and child.func.id == "assert_markdown_output_safe"
                and len(child.args) == 1
                and isinstance(child.args[0], ast.Name)
                and child.args[0].id == "output"
            ]
            return_lines = [
                getattr(child, "lineno", 0)
                for child in ast.walk(function)
                if isinstance(child, ast.Return) and isinstance(child.value, ast.Name) and child.value.id == "output"
            ]
            if not call_lines or any(not any(call_line < return_line for call_line in call_lines) for return_line in return_lines):
                unsafe_output_functions.append(function.name)

        if not MARKDOWN_REQUIRED_IMPORTS.issubset(imported) or not output_functions or unsafe_output_functions:
            add(
                findings,
                "error",
                "package.markdown_safety_wiring",
                rel,
                "Markdown 生产器未统一导入安全模块，或存在未在写出前执行失败关闭审计的输出函数。",
            )


def validate_csv_safety_wiring(root: Path, findings: List[Dict[str, str]]) -> None:
    """Require every CSV row to pass through the shared text-cell guard."""

    rel = "scripts/evidence_manifest.py"
    path = root / rel
    text, error = read_utf8(path) if path.is_file() else (None, "missing")
    if error or text is None:
        add(findings, "error", "package.csv_safety_module", rel, "证据清单脚本缺失或不可读。")
        return
    try:
        tree = ast.parse(text, filename=rel)
    except SyntaxError as exc:
        add(findings, "error", "package.csv_safety_syntax", rel, f"CSV 安全模块语法错误：{exc.msg}。")
        return

    functions = {
        node.name: node
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    cell_fn = functions.get("csv_safe_cell")
    row_fn = functions.get("csv_safe_row")
    if cell_fn is None or row_fn is None:
        add(findings, "error", "package.csv_safety_contract", rel, "缺少统一 CSV 文本单元格或整行防护函数。")
        return

    formula_prefixes: set[str] = set()
    for node in tree.body:
        if not isinstance(node, (ast.Assign, ast.AnnAssign)):
            continue
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        if not any(isinstance(target, ast.Name) and target.id == "CSV_FORMULA_PREFIXES" for target in targets):
            continue
        value_node = node.value
        if value_node is not None:
            for child in ast.walk(value_node):
                if isinstance(child, ast.Constant) and isinstance(child.value, str):
                    formula_prefixes.update(child.value)

    cell_names = {node.id for node in ast.walk(cell_fn) if isinstance(node, ast.Name)}
    row_calls_cell = any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "csv_safe_cell"
        for node in ast.walk(row_fn)
    )
    writerow_calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "writerow"
    ]
    header_uses_cell_guard = any(
        any(
            isinstance(child, ast.Call)
            and isinstance(child.func, ast.Name)
            and child.func.id == "csv_safe_cell"
            for child in ast.walk(call)
        )
        for call in writerow_calls
    )
    writerows_calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "writerows"
    ]
    writerows_uses_row_guard = any(
        any(
            isinstance(child, ast.Call)
            and isinstance(child.func, ast.Name)
            and child.func.id == "csv_safe_row"
            for child in ast.walk(call)
        )
        for call in writerows_calls
    )

    if (
        not set("=+-@").issubset(formula_prefixes)
        or "CSV_FORMULA_PREFIXES" not in cell_names
        or "CSV_CONTROL_PREFIXES" not in cell_names
        or "CSV_IGNORABLE_PREFIXES" not in cell_names
        or not row_calls_cell
    ):
        add(findings, "error", "package.csv_safety_contract", rel, "CSV 防护未覆盖 =、+、-、@ 或未应用到每个文本单元格。")
    if not writerow_calls or not header_uses_cell_guard or not writerows_calls or not writerows_uses_row_guard:
        add(findings, "error", "package.csv_safety_wiring", rel, "CSV 表头或数据行仍可能绕过统一公式前缀防护。")


def validate_package(root: Path, forbidden_terms: Sequence[str] = ()) -> List[Dict[str, str]]:
    findings: List[Dict[str, str]] = []
    root = root.resolve()
    if not root.is_dir():
        add(findings, "error", "package.not_directory", str(root), "指定路径不是目录。")
        return findings

    files = all_files(root)
    if len(files) > MAX_FILES:
        add(findings, "error", "package.file_count", ".", f"文件数 {len(files)} 超过 {MAX_FILES}。")
    total_bytes = 0
    for path in files:
        rel = path.relative_to(root).as_posix()
        pure = PurePosixPath(rel)
        if pure.is_absolute() or any(part in {"", ".", ".."} for part in pure.parts):
            add(findings, "error", "package.unsafe_path", rel, "路径不安全。")
        if path.is_symlink():
            add(findings, "error", "package.symlink", rel, "Skill 包不应包含符号链接。")
            continue
        try:
            data = path.read_bytes()
        except OSError as exc:
            add(findings, "error", "package.read", rel, str(exc))
            continue
        size = len(data)
        total_bytes += size
        if size > MAX_FILE_BYTES:
            add(findings, "error", "package.file_size", rel, f"单文件 {size} 字节超过限制。")
        ext = path.suffix.lower()
        if ext not in ALLOWED_EXTENSIONS:
            add(findings, "error", "package.extension", rel, f"不允许的扩展名：{ext or '<none>'}。")
            continue
        signature_error = validate_binary_signature(path, data)
        if signature_error:
            add(findings, "error", "package.signature", rel, signature_error)
        if ext in TEXT_EXTENSIONS:
            text, error = read_utf8(path)
            if error or text is None:
                add(findings, "error", "package.utf8", rel, f"文本必须是无 NUL 的 UTF-8：{error}。")
                continue
            for hit in scan_secret_like(text):
                add(findings, "error", "package.secret_like", rel, f"检测到疑似凭证模式：{hit}。")
            for hit in external_reference_hits(text, forbidden_terms):
                add(findings, "error", "package.external_reference", rel, f"检测到不适合 Skill 包的外部引用：{hit}。")
            if has_machine_path(text):
                add(findings, "error", "package.machine_path", rel, "检测到机器绝对路径或临时工作目录残留。")
            if ext == ".json":
                try:
                    json.loads(text)
                except json.JSONDecodeError as exc:
                    add(findings, "error", "package.json_invalid", rel, f"JSON 无法解析：第 {exc.lineno} 行第 {exc.colno} 列。")
            if ext == ".py":
                try:
                    ast.parse(text, filename=rel)
                except SyntaxError as exc:
                    add(findings, "error", "package.python_syntax", rel, f"Python 语法错误：{exc.msg}。")
                for hit in scan_python_risks(text, rel):
                    add(findings, "error", "package.python_risk", rel, f"检测到高风险代码模式：{hit}。")

    if total_bytes > MAX_PACKAGE_BYTES:
        add(findings, "error", "package.total_size", ".", f"总大小 {total_bytes} 字节超过限制。")

    validate_markdown_safety_wiring(root, findings)
    validate_csv_safety_wiring(root, findings)

    skill_path = root / "SKILL.md"
    skill_text = ""
    skill_name = ""
    skill_version = ""
    if not skill_path.is_file():
        add(findings, "error", "package.skill_missing", "SKILL.md", "缺少唯一必需文件 SKILL.md。")
    else:
        skill_text, error = read_utf8(skill_path)
        if error or skill_text is None:
            add(findings, "error", "skill.utf8", "SKILL.md", f"SKILL.md 无法按 UTF-8 读取：{error}。")
            skill_text = ""
        else:
            frontmatter, frontmatter_error = parse_frontmatter(skill_text)
            if frontmatter_error:
                add(findings, "error", "skill.frontmatter", "SKILL.md", frontmatter_error)
            name = frontmatter.get("name", "")
            description = frontmatter.get("description", "")
            skill_name = name
            skill_version = frontmatter.get("version", "")
            if not name:
                add(findings, "error", "skill.name_missing", "SKILL.md", "frontmatter 缺少 name。")
            elif len(name) < 2 or len(name) > 64 or not NAME_RE.fullmatch(name) or "--" in name:
                add(findings, "error", "skill.name", "SKILL.md", "name 必须是 2-64 位小写字母、数字和单连字符，首尾不能为连字符。")
            elif name in RESERVED_NAMES:
                add(findings, "error", "skill.name_reserved", "SKILL.md", "name 使用了平台保留字。")
            if not description:
                add(findings, "error", "skill.description_missing", "SKILL.md", "frontmatter 缺少 description。")
            elif len(description) < 40:
                add(findings, "warning", "skill.description_short", "SKILL.md", "description 过短，可能无法稳定表达触发边界。")
            if len(skill_text.splitlines()) > 500:
                add(findings, "warning", "skill.too_long", "SKILL.md", "SKILL.md 超过 500 行，建议把细节渐进拆分到支撑文件。")

    required_files = (
        "README.md", "LICENSE.txt", "NOTICE.md",
        "schemas/case.schema.json", "scripts/validate_case.py", "scripts/render_report.py",
        "scripts/markdown_safety.py", "scripts/compare_cases.py", "scripts/evidence_manifest.py",
        "scripts/validate_package.py", "scripts/run_evals.py",
        "evals/evals.json", "evals/trigger-evals.json", "evals/assertions.md", "tests/test_scripts.py",
        "references/first-turn-experience.md", "references/decision-loop.md",
        "templates/quick-brief.md", "templates/handover-confirmation.md",
        "examples/quick-start-no-files/case.json", "examples/quick-start-no-files/output/brief.md",
    )
    for required in required_files:
        if not (root / required).is_file():
            add(findings, "warning", "package.recommended_missing", required, "建议包含该工程或评测文件。")

    if skill_text:
        refs = sorted(set(match.rstrip(".,;:)]}") for match in REFERENCE_RE.findall(skill_text)))
        for ref in refs:
            if not (root / ref).exists():
                add(findings, "error", "skill.broken_reference", "SKILL.md", f"引用不存在：{ref}。")

    # Release identity must be consistent across discovery, evals and docs.
    identity_files = (
        ("evals/evals.json", "skill_name", "version"),
        ("evals/trigger-evals.json", "skill_name", "description_version"),
    )
    for rel, name_key, version_key in identity_files:
        path = root / rel
        if not path.is_file():
            continue
        text, error = read_utf8(path)
        if error or text is None:
            continue
        try:
            payload = json.loads(text)
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict):
            if skill_name and payload.get(name_key) != skill_name:
                add(findings, "error", "package.identity_name", rel, f"{name_key} 与 SKILL.md name 不一致。")
            if skill_version and payload.get(version_key) != skill_version:
                add(findings, "error", "package.identity_version", rel, f"{version_key} 与 SKILL.md version 不一致。")

    readme_path = root / "README.md"
    readme_text, readme_error = read_utf8(readme_path) if readme_path.is_file() else (None, "missing")
    if skill_name and (readme_error or readme_text is None or skill_name not in readme_text):
        add(findings, "error", "package.identity_readme", "README.md", "README 未包含与 SKILL.md 一致的 Skill 标识。")
    if readme_text is not None and README_IMAGE_RE.search(readme_text):
        add(findings, "error", "package.readme_image", "README.md", "README 必须保持纯文本说明，不应包含 Markdown 或 HTML 图片。")

    for rel in ("LICENSE.txt", "NOTICE.md"):
        path = root / rel
        text, error = read_utf8(path) if path.is_file() else (None, "missing")
        if skill_name and (error or text is None or skill_name not in text):
            add(findings, "error", "package.identity_notice", rel, "Skill 标识未与 SKILL.md name 保持一致。")

    return findings


def counts(findings: List[Dict[str, str]]) -> Dict[str, int]:
    return {
        "errors": sum(item["level"] == "error" for item in findings),
        "warnings": sum(item["level"] == "warning" for item in findings),
    }


def create_deterministic_zip(root: Path, output: Path) -> None:
    root_resolved = root.resolve()
    output_resolved = output.resolve()
    try:
        output_resolved.relative_to(root_resolved)
    except ValueError:
        pass
    else:
        raise ValueError("ZIP output must be outside the skill directory")
    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for path in all_files(root):
            if path.is_symlink() or not path.is_file():
                continue
            rel = path.relative_to(root)
            info = zipfile.ZipInfo(rel.as_posix(), date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (0o644 & 0xFFFF) << 16
            info.flag_bits |= 0x800
            archive.writestr(info, path.read_bytes())


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="校验 Skill 目录并可选生成确定性 ZIP。")
    parser.add_argument("--path", required=True, help="Skill 根目录")
    parser.add_argument("--format", choices=("text", "json"), default="text")
    parser.add_argument("--strict", action="store_true", help="把警告也视为失败")
    parser.add_argument("--forbidden-term", action="append", default=[], help="额外禁用词；可重复使用，建议从包外传入")
    parser.add_argument("--forbidden-terms-file", action="append", default=[], help="UTF-8 禁用词策略文件；每行一项，文件不要放入 Skill 包")
    parser.add_argument("--create-zip", help="校验通过后生成 ZIP；路径必须在 Skill 目录外")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    root = Path(args.path)
    try:
        forbidden_terms = load_forbidden_terms(args.forbidden_term, args.forbidden_terms_file)
    except OSError as exc:
        payload = {"ok": False, "summary": {"errors": 1, "warnings": 0}, "zip": None, "findings": [{"level": "error", "code": "package.policy_file", "path": ".", "message": str(exc)}]}
        if args.format == "json":
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            print(f"[ERROR] package.policy_file . — {exc}")
            print("SUMMARY errors=1 warnings=0 ok=false")
        return 2
    findings = validate_package(root, forbidden_terms)
    summary = counts(findings)
    ok = summary["errors"] == 0 and (not args.strict or summary["warnings"] == 0)
    zip_path: Optional[str] = None
    if ok and args.create_zip:
        try:
            target = Path(args.create_zip)
            create_deterministic_zip(root, target)
            zip_path = str(target)
        except (OSError, ValueError, zipfile.BadZipFile) as exc:
            add(findings, "error", "package.zip_build", str(args.create_zip), str(exc))
            summary = counts(findings)
            ok = False

    payload = {"ok": ok, "summary": summary, "zip": zip_path, "findings": findings}
    if args.format == "json":
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        for item in findings:
            print(f"[{item['level'].upper()}] {item['code']} {item['path']} — {item['message']}")
        if zip_path:
            print(f"ZIP {zip_path}")
        print(f"SUMMARY errors={summary['errors']} warnings={summary['warnings']} ok={str(ok).lower()}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
