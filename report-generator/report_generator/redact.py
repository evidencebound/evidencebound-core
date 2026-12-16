"""Placeholder substitution and the denylist scan that fails a build on any leak.

The map is the engagement's private file: replacements (original -> placeholder),
extra deny terms and exact strings to allow. It is never committed for a real
client. The scan runs on the rendered HTML and also sees through HTML entities,
URL encoding, markup splits, case and whitespace or punctuation variants.
"""

from __future__ import annotations

import html
import json
import re
import urllib.parse
from pathlib import Path
from typing import Any

from .errors import ReportError

PLACEHOLDER = re.compile(r"^\[[A-Z][A-Z0-9_-]*\]$")
ALLOWED_DOMAINS = ("evidencebound.org", "github.com", "creativecommons.org")
ALLOWED_IPS = ("127.0.0.1", "0.0.0.0")
TLDS = (
    "com|net|org|io|ai|dev|app|cloud|co|biz|info|me|us|uk|de|eu|ua|fr|nl|ca|au|jp|cn|in|ru|pl|es"
    "|it|ch|se|no|internal|local|localdomain|lan|corp|intranet|svc"
)
RULES: list[tuple[str, str, re.Pattern[str]]] = [
    ("email", "address", re.compile(r"[A-Za-z0-9._%+-]+@((?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,})")),
    (
        "host",
        "hostname",
        re.compile(
            rf"(?<![\w.-])((?:[a-z0-9](?:[a-z0-9-]{{0,61}}[a-z0-9])?\.)+(?:{TLDS}))(?![\w-])", re.I
        ),
    ),
    (
        "ipv4",
        "address",
        re.compile(
            r"(?<![\w.])((?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d))(?![\w-])(?!\.\d)"
        ),
    ),
    ("account-id", "twelve-digit id", re.compile(r"(?<![\w-])(\d{12})(?![\w-])")),
    (
        "account-id",
        "uuid",
        re.compile(
            r"(?<![\w-])([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})(?![\w-])",
            re.I,
        ),
    ),
    (
        "account-id",
        "labelled id",
        re.compile(
            r"\b((?:account|acct|tenant|subscription|org|organization|project)"
            r"[ _-]?(?:id|number|no)\s*[:=#]\s*[\w-]+)",
            re.I,
        ),
    ),
    ("secret", "aws access key", re.compile(r"\b((?:AKIA|ASIA)[0-9A-Z]{16})\b")),
    ("secret", "github token", re.compile(r"\b(gh[pousr]_[A-Za-z0-9]{36,}|github_pat_\w{22,})")),
    ("secret", "slack token", re.compile(r"\b(xox[abprs]-[A-Za-z0-9-]{10,})")),
    (
        "secret",
        "api key",
        re.compile(r"\b(sk-(?:ant-)?[A-Za-z0-9_-]{20,}|[sr]k_live_[A-Za-z0-9]{16,})"),
    ),
    ("secret", "google api key", re.compile(r"\b(AIza[0-9A-Za-z_-]{35})")),
    ("secret", "private key", re.compile(r"(-----BEGIN [A-Z ]*PRIVATE KEY-----)")),
    ("secret", "jwt", re.compile(r"\b(eyJ[\w-]{8,}\.eyJ[\w-]{8,}\.[\w-]{8,})")),
    (
        "secret",
        "credential assignment",
        re.compile(
            r"\b((?:password|passwd|pwd|secret|api[_-]?key|access[_-]?key|auth[_-]?token|token"
            r"|client[_-]?secret)\s*[:=]\s*[\"']?[^\s\"'<>]{6,})",
            re.I,
        ),
    ),
    ("secret", "bearer token", re.compile(r"\b([Bb]earer\s+[A-Za-z0-9._~+/-]{16,}=*)")),
    (
        "secret",
        "credentials in url",
        re.compile(r"([a-z][a-z0-9+.-]*://[^/\s:@<>\"']+:[^/\s@<>\"']+@)"),
    ),
]


def load_map(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ReportError(f"cannot read redaction map: {exc.__class__.__name__}") from exc
    replace: list[tuple[str, str]] = []
    for entry in data.get("replace", []):
        find, placeholder = entry.get("find"), entry.get("with")
        if not isinstance(find, str) or len(find.strip()) < 3:
            raise ReportError("redaction map: every 'find' needs at least three characters")
        if not isinstance(placeholder, str) or not PLACEHOLDER.match(placeholder):
            raise ReportError("redaction map: every 'with' must be a placeholder like [CLIENT]")
        replace.append((find, placeholder))
    deny = [t for t in data.get("deny", []) if isinstance(t, str) and len(t.strip()) >= 3]
    allow = [t for t in data.get("allow", []) if isinstance(t, str) and t]
    replace.sort(key=lambda pair: -len(pair[0]))
    return {"replace": replace, "deny": deny, "allow": allow}


def substitute(value: Any, rmap: dict[str, Any] | None) -> Any:
    """Replace every original with its placeholder, case-insensitively, in all strings."""
    if rmap is None:
        return value
    if isinstance(value, str):
        for find, placeholder in rmap["replace"]:
            value = re.sub(re.escape(find), placeholder, value, flags=re.I)
        return value
    if isinstance(value, list):
        return [substitute(item, rmap) for item in value]
    if isinstance(value, dict):
        return {key: substitute(item, rmap) for key, item in value.items()}
    return value


def _mask(text: str) -> str:
    return f"{text[:2]}... ({len(text)} chars)"


def _squash(text: str) -> str:
    return re.sub(r"[\W_]+", "", text.casefold())


def _views(text: str) -> tuple[list[str], list[str]]:
    """Views for the pattern rules, and views for map terms.

    Pattern views replace tags with a space so that adjacent cells do not join into
    a false hostname. Term views also drop tags outright, so a name split by markup
    is still found.
    """
    unescaped = html.unescape(text)
    decoded = urllib.parse.unquote(unescaped)
    spaced = re.sub(r"<[^>]*>", " ", decoded)
    joined = re.sub(r"<[^>]*>", "", decoded)
    base = [text, unescaped, decoded, spaced]
    patterns = base + [re.sub(r"\s+", " ", view) for view in base]
    terms = patterns + [joined, re.sub(r"\s+", " ", joined)]
    return patterns, terms


def _allowed(kind: str, value: str, rmap: dict[str, Any] | None) -> bool:
    if rmap and any(value.casefold() == a.casefold() for a in rmap["allow"]):
        return True
    if PLACEHOLDER.match(value):
        return True
    if kind in ("email", "host"):
        domain = value.rsplit("@", 1)[-1].casefold()
        return any(domain == d or domain.endswith("." + d) for d in ALLOWED_DOMAINS)
    if kind == "ipv4":
        return value in ALLOWED_IPS
    return False


def _line_of(text: str, value: str) -> int | None:
    index = text.find(value)
    return text.count("\n", 0, index) + 1 if index >= 0 else None


def scan_text(text: str, rmap: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Return findings; an empty list means the text is clean. Values are masked."""
    pattern_views, term_views = _views(text)
    found: dict[tuple[str, str, str], dict[str, Any]] = {}

    def add(kind: str, rule: str, value: str) -> None:
        key = (kind, rule, value.casefold())
        if key not in found:
            found[key] = {
                "kind": kind,
                "rule": rule,
                "value": _mask(value),
                "line": _line_of(text, value),
            }

    if rmap is not None:
        terms = [("replace-original", f) for f, _ in rmap["replace"]]
        terms += [("deny-term", t) for t in rmap["deny"]]
        folded = [view.casefold() for view in term_views]
        squashed = _squash(term_views[-2])
        for rule, term in terms:
            needle = re.sub(r"\s+", " ", term.casefold())
            hit = any(needle in view for view in folded)
            squashed_term = _squash(term)
            if not hit and len(squashed_term) >= 5:
                hit = squashed_term in squashed
            if hit:
                add("map", rule, term)

    for view in pattern_views:
        for kind, rule, pattern in RULES:
            for match in pattern.finditer(view):
                value = match.group(1) if pattern.groups else match.group(0)
                checked = match.group(0) if kind == "email" else value
                if not _allowed(kind, checked, rmap):
                    add(kind, rule, checked)
    return sorted(found.values(), key=lambda f: (f["kind"], f["rule"], f["line"] or 0))
