#!/usr/bin/env python3
"""Context-aware escaping for untrusted values written into Markdown.

Dynamic case data is always rendered as literal text, never as author-supplied
Markdown or HTML.  The helpers in this module are deliberately small and have
no third-party dependencies so every report-producing script can share the
same policy.
"""

from __future__ import annotations

import html
import re
import unicodedata
from urllib.parse import unquote
from typing import Any, List

# These characters can open Markdown links, images, emphasis, code spans, or
# block structures when attacker-controlled text is inserted into a document.
_MARKDOWN_META_RE = re.compile(r"([\\`*_{}\[\]()#!+])")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
_ZERO_WIDTH_RE = re.compile(r"[\u00ad\u180e\u200b\u200c\u200d\u2060\ufeff]")
_UNICODE_LINE_BREAK_RE = re.compile(r"[\x85\u2028\u2029]")
_RAW_TAG_RE = re.compile(r"<\s*/?\s*([A-Za-z][A-Za-z0-9:_-]*)\b[^>]*>")


def _encoded_letter(letter: str) -> str:
    code = ord(letter)
    # Support direct and recursively percent/entity-encoded spellings used to
    # obscure URI schemes.  A small upper bound avoids pathological regex work
    # while covering realistic multi-pass encoder chains.
    percent = rf"%(?:25){{0,6}}{code:02x}"
    decimal_entity = rf"&(?:amp;){{0,6}}#0*{code};?"
    hexadecimal_entity = rf"&(?:amp;){{0,6}}#x0*{code:x};?"
    return rf"(?:{re.escape(letter)}|{percent}|{decimal_entity}|{hexadecimal_entity})"


def _scheme_pattern(word: str) -> str:
    separator = r"(?:[\s\x00-\x1f\x7f-\x9f\u200b\u200c\u200d\u2060\ufeff])*"
    return separator.join(_encoded_letter(letter) for letter in word)


_DANGEROUS_SCHEME_RE = re.compile(
    rf"(?<![A-Za-z0-9])(?:{_scheme_pattern('javascript')}|{_scheme_pattern('vbscript')}|{_scheme_pattern('data')})"
    rf"(?:[\s\x00-\x1f\x7f-\x9f\u200b\u200c\u200d\u2060\ufeff])*"
    rf"(?::|%(?:25){{0,6}}3a|&(?:amp;){{0,6}}#0*58;?|&(?:amp;){{0,6}}#x0*3a;?|&(?:amp;){{0,6}}colon;?)",
    re.IGNORECASE,
)

# Defense-in-depth audit patterns for the final generated Markdown.  <br> is
# the only raw HTML emitted by our own table-cell newline formatter.  Reports
# intentionally do not create clickable links from case data.
_DIRECT_DANGEROUS_SCHEME_RE = re.compile(r"(?i)(?<![A-Za-z0-9])(?:javascript|vbscript|data)\s*:")
_ACTIVE_LINK_RE = re.compile(r"(?<!\\)!?\[(?:\\.|[^]\n])*\]\((?:\\.|[^)\n])*\)")
_REFERENCE_LINK_RE = re.compile(r"(?m)^\s*(?<!\\)\[[^]\n]+\]:\s*\S+")


def coerce_text(value: Any, empty: str = "") -> str:
    """Return a deterministic string representation for a scalar value."""

    if value is None or value == "":
        return empty
    return str(value)


def normalize_untrusted_text(value: Any, empty: str = "") -> str:
    """Normalize line endings and remove invisible control separators."""

    text = coerce_text(value, empty)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _UNICODE_LINE_BREAK_RE.sub("\n", text)
    text = _CONTROL_RE.sub("", text)
    text = _ZERO_WIDTH_RE.sub("", text)
    # Strip remaining Unicode control/format characters (for example bidi
    # overrides and isolate marks) while retaining the two separators whose
    # meaning is handled explicitly by the context encoders below.
    return "".join(
        char
        for char in text
        if char in {"\n", "\t"} or unicodedata.category(char) not in {"Cc", "Cf"}
    )


def neutralize_dangerous_schemes(text: str) -> str:
    """Replace executable URI schemes, including adjacent/obfuscated forms.

    Multiple passes are intentional. An encoded colon ends in an ASCII hex
    letter, so an immediately adjacent second scheme can fail the first pass's
    boundary check. Re-running after replacement gives the next scheme a safe
    non-alphanumeric boundary. The loop is bounded and always shortens or
    stabilizes attacker-controlled scheme text.
    """

    current = text
    # A normal value stabilizes in one pass; adjacent encoded schemes may need
    # several.  The explicit cap prevents a deliberately long chain from
    # turning sanitation into quadratic work.  If the cap is reached, fail
    # closed for that field rather than returning partially rewritten text.
    for _ in range(32):
        updated = _DANGEROUS_SCHEME_RE.sub("[blocked-link-scheme]", current)
        if updated == current:
            return updated
        current = updated
    return "[blocked-link-scheme]"


def _escape_literal_fragment(text: str) -> str:
    # URI checks happen before HTML entity encoding.  Then HTML-significant
    # characters and Markdown control punctuation are escaped for literal text.
    text = neutralize_dangerous_schemes(text)
    text = html.escape(text, quote=False)
    text = _MARKDOWN_META_RE.sub(r"\\\1", text)
    return text


def _canonicalize_for_scheme_audit(text: str) -> str:
    """Decode common transport layers only for final dangerous-scheme audit.

    The generated document itself is never decoded or rewritten here.  This
    auxiliary view catches a future encoder regression that leaves a dangerous
    protocol hidden behind nested percent or character-entity encoding.
    """

    current = normalize_untrusted_text(text)
    for _ in range(8):
        decoded = html.unescape(unquote(current))
        decoded = normalize_untrusted_text(decoded)
        if decoded == current:
            break
        current = decoded
    return current


def markdown_inline(value: Any, empty: str = "") -> str:
    """Encode an untrusted value for an inline Markdown text context.

    Newlines and tabs are flattened so the value cannot open a new heading,
    list, block quote, code fence, or link definition.
    """

    text = normalize_untrusted_text(value, empty)
    text = text.replace("\t", " ").replace("\n", " ")
    return _escape_literal_fragment(text)


def markdown_table_cell(value: Any, empty: str = "—") -> str:
    """Encode an untrusted value for a Markdown table cell.

    Literal pipes remain visible without creating columns.  Source newlines are
    represented by the renderer-owned <br> tag, inserted only after escaping.
    """

    text = normalize_untrusted_text(value, empty)
    safe_lines = [_escape_literal_fragment(part.replace("\t", " ")) for part in text.split("\n")]
    return "<br>".join(safe_lines).replace("|", r"\|")


def audit_markdown_output(text: str) -> List[str]:
    """Return fail-closed findings for unsafe constructs in generated output."""

    findings: List[str] = []
    if _CONTROL_RE.search(text) or _ZERO_WIDTH_RE.search(text):
        findings.append("generated Markdown contains control or zero-width characters")
    if _DIRECT_DANGEROUS_SCHEME_RE.search(_canonicalize_for_scheme_audit(text)):
        findings.append("generated Markdown contains a dangerous URI scheme")
    if _ACTIVE_LINK_RE.search(text) or _REFERENCE_LINK_RE.search(text):
        findings.append("generated Markdown contains active link or image syntax")

    # Remove only the exact renderer-owned newline marker. Any other literal
    # '<' can begin raw HTML, an autolink, or a comment and is therefore fatal.
    without_owned_breaks = text.replace("<br>", "")
    if "<" in without_owned_breaks:
        findings.append("generated Markdown contains a raw HTML or autolink delimiter")
    for match in _RAW_TAG_RE.finditer(text):
        if match.group(0) != "<br>":
            findings.append(f"generated Markdown contains raw HTML tag <{match.group(1).casefold()}>")
    return sorted(set(findings))


def assert_markdown_output_safe(text: str) -> None:
    """Raise ValueError when a renderer violates the shared output policy."""

    findings = audit_markdown_output(text)
    if findings:
        raise ValueError("; ".join(findings))
