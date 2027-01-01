"""Fill the report template from a spec, verified verdicts and a redaction map."""

from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any

from .errors import ReportError
from .redact import load_map, scan_text, substitute
from .sources import Source, load_source

__all__ = ["ReportError", "render_report", "write_report"]

TEMPLATES = Path(__file__).resolve().parents[1] / "templates"
TOKEN = re.compile(r"\{\{(fact|verdict):([A-Za-z0-9_.-]+)\}\}")
SLOT = re.compile(r"\{\{([a-z_]+)\}\}")
PARTIAL_NAME = re.compile(r"^[a-z][a-z0-9-]*$")
ENTITIES = {"’": "&rsquo;", "‑": "&#8209;"}
INLINE_TAGS = ("strong", "b", "code", "em")
CHIPS = {
    "PASS": ("pass", "Pass"),
    "FAIL": ("fail", "Fail"),
    "BLOCKED": ("hold", "Blocked"),
    "UNVERIFIED": ("neutral", "Unverified"),
    "LIMIT": ("neutral", "Limit"),
}
SOCIAL_IMAGE = "https://evidencebound.org/assets/evidencebound-social-card.png"
SOCIAL_ALT = "EvidenceBound — independent technical assurance for consequential AI-agent control"
CONTENT_KEYS = (
    "page",
    "heading",
    "lead",
    "banner",
    "header",
    "map",
    "record",
    "findings",
    "evidence",
)


def esc(text: str) -> str:
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    for char, entity in ENTITIES.items():
        text = text.replace(char, entity)
    return text


def esc_attr(text: str) -> str:
    return esc(text).replace('"', "&quot;")


def _safe_href(href: Any) -> str:
    ok = isinstance(href, str) and (
        (href.startswith("/") and not href.startswith("//"))
        or href.startswith(("https://", "mailto:", "#"))
    )
    if not ok:
        raise ReportError(f"link target not allowed: {href!r}")
    return str(href)


def inline(value: Any) -> str:
    """Plain text, or a list of runs: text, {tag: text} or {"a": text, "href": url}."""
    if isinstance(value, str):
        return esc(value)
    if not isinstance(value, list):
        raise ReportError(f"expected text or a list of runs, got {type(value).__name__}")
    parts: list[str] = []
    for run in value:
        if isinstance(run, str):
            parts.append(esc(run))
        elif isinstance(run, dict) and "a" in run and set(run) == {"a", "href"}:
            parts.append(f'<a href="{esc_attr(_safe_href(run["href"]))}">{esc(run["a"])}</a>')
        elif isinstance(run, dict) and len(run) == 1 and next(iter(run)) in INLINE_TAGS:
            tag, text = next(iter(run.items()))
            parts.append(f"<{tag}>{esc(text)}</{tag}>")
        else:
            raise ReportError(f"inline run not allowed: {run!r}")
    return "".join(parts)


def resolve_tokens(value: Any, facts: dict[str, Any], verdicts: dict[str, str]) -> Any:
    if isinstance(value, str):

        def replace(match: re.Match[str]) -> str:
            kind, name = match.groups()
            table: dict[str, Any] = facts if kind == "fact" else verdicts
            if name not in table:
                raise ReportError(f"unknown token {{{{{kind}:{name}}}}}")
            return str(table[name])

        return TOKEN.sub(replace, value)
    if isinstance(value, list):
        return [resolve_tokens(item, facts, verdicts) for item in value]
    if isinstance(value, dict):
        return {key: resolve_tokens(item, facts, verdicts) for key, item in value.items()}
    return value


def _check_requires(requires: list[Any], facts: dict[str, Any]) -> None:
    for pair in requires:
        left, right = pair
        if left not in facts:
            raise ReportError(f"requires names an unknown fact: {left}")
        expected = facts[right] if isinstance(right, str) and right in facts else right
        if facts[left] != expected:
            raise ReportError(
                f"requires {left} == {right} does not hold ({facts[left]!r} != {expected!r}); "
                "the report text would not be supported by the evidence"
            )


def _head(page: dict[str, Any], kind: str) -> str:
    title, description = esc_attr(page["title"]), esc_attr(page["description"])
    canonical = page.get("canonical")
    lines = [
        f"<title>{esc(page['title'])}</title>",
        f'<meta name="description" content="{description}">',
    ]
    if kind == "client":
        if canonical:
            raise ReportError("a client report has no public canonical URL")
        lines.append('<meta name="robots" content="noindex,nofollow">')
        return "\n".join(lines)
    if canonical:
        url = esc_attr(_safe_href(canonical))
        lines += [
            f'<link rel="canonical" href="{url}">',
            '<meta property="og:type" content="website">',
            '<meta property="og:site_name" content="EvidenceBound">',
            f'<meta property="og:title" content="{title}">',
            f'<meta property="og:description" content="{description}">',
            f'<meta property="og:url" content="{url}">',
            f'<meta property="og:image" content="{SOCIAL_IMAGE}">',
            '<meta property="og:image:width" content="1200">',
            '<meta property="og:image:height" content="630">',
            f'<meta property="og:image:alt" content="{SOCIAL_ALT}">',
            '<meta name="twitter:card" content="summary_large_image">',
            f'<meta name="twitter:title" content="{title}">',
            f'<meta name="twitter:description" content="{description}">',
            f'<meta name="twitter:image" content="{SOCIAL_IMAGE}">',
        ]
    return "\n".join(lines)


def _facts_list(rows: list[Any]) -> str:
    items = [f"<div><dt>{inline(k)}</dt><dd>{inline(v)}</dd></div>" for k, v in rows]
    return "\n".join(['<dl class="h-facts">', *items, "</dl>"])


def _chip(verdict: str) -> str:
    css, label = CHIPS[verdict]
    return f'<span class="h-chip {css}">{label}</span>'


def _record(record: dict[str, Any], verdicts: dict[str, str]) -> str:
    lines = []
    if record.get("lead"):
        lines.append(f'<p class="h-lead">{inline(record["lead"])}</p>')
    lines += [
        '<div class="h-tablewrap">',
        '<table class="h-table stack">',
        '<thead><tr><th scope="col">Transition</th><th scope="col">Question</th>'
        '<th scope="col">Observed</th><th scope="col">Verdict</th></tr></thead>',
        "<tbody>",
    ]
    for row in record["rows"]:
        lines.append(
            f'<tr><th scope="row">{inline(row["label"])}</th>'
            f'<td data-label="Question">{inline(row["question"])}</td>'
            f'<td data-label="Observed">{inline(row["observed"])}</td>'
            f'<td data-label="Verdict">{_chip(verdicts[row["id"]])}</td></tr>'
        )
    lines += ["</tbody>", "</table>", "</div>"]
    if record.get("note"):
        lines.append(f'<p class="h-note">{inline(record["note"])}</p>')
    return "\n".join(lines)


def _findings(findings: list[dict[str, Any]], verdicts: dict[str, str]) -> str:
    lines = ['<div class="h-detail">']
    for finding in findings:
        if "row" in finding:
            if finding["row"] not in verdicts:
                raise ReportError(f"finding {finding['title']!r} names an unknown row")
            verdict = verdicts[finding["row"]]
        elif finding.get("chip") == "limit":
            verdict = "LIMIT"
        else:
            raise ReportError(f"finding {finding['title']!r} needs a row or chip 'limit'")
        lines += [
            "<article>",
            f"<div><h3>{inline(finding['title'])}</h3>{_chip(verdict)}</div>",
            "<div>",
            *[f"<p>{inline(p)}</p>" for p in finding["paragraphs"]],
            "</div>",
            "</article>",
        ]
    lines.append("</div>")
    return "\n".join(lines)


def _evidence(evidence: dict[str, Any]) -> str:
    lines = []
    if evidence.get("lead"):
        lines.append(f'<p class="h-lead">{inline(evidence["lead"])}</p>')
    lines += ['<div class="h-tablewrap">', '<table class="h-table stack">', "<tbody>"]
    for label, value in evidence["rows"]:
        lines.append(f'<tr><th scope="row">{inline(label)}</th><td>{inline(value)}</td></tr>')
    lines += ["</tbody>", "</table>", "</div>"]
    if evidence.get("note"):
        lines.append(f'<p class="h-note">{inline(evidence["note"])}</p>')
    return "\n".join(lines)


def _page_head(content: dict[str, Any]) -> str:
    lines = [f"<h1>{inline(content['heading'])}</h1>"]
    if content.get("lead"):
        lines.append(f'<p class="h-lead">{inline(content["lead"])}</p>')
    if content.get("banner"):
        lines.append(f'<p class="h-banner">{inline(content["banner"])}</p>')
    return "\n".join(lines)


def _closing(name: Any) -> str:
    if name is None:
        return ""
    if not isinstance(name, str) or not PARTIAL_NAME.match(name):
        raise ReportError(f"closing must name a partial, got {name!r}")
    path = TEMPLATES / "partials" / f"{name}.html"
    if not path.is_file():
        raise ReportError(f"no closing partial named {name}")
    return path.read_bytes().replace(b"\r\n", b"\n").decode("utf-8")


def build(spec: dict[str, Any], source: Source, rmap: dict[str, Any] | None) -> str:
    kind = spec.get("kind")
    if kind not in ("sample", "client"):
        raise ReportError(f"kind must be 'sample' or 'client', got {kind!r}")
    if kind == "client" and (rmap is None or not rmap["replace"]):
        raise ReportError("a client report needs a redaction map with at least one replacement")
    _check_requires(spec.get("requires", []), source.facts)
    rows = spec["record"]["rows"]
    ids = [row["id"] for row in rows]
    if len(set(ids)) != len(ids):
        raise ReportError("record row ids must be unique")
    verdicts = {row["id"]: source.row_verdict(row) for row in rows}
    content = {key: spec[key] for key in CONTENT_KEYS if key in spec}
    content = resolve_tokens(content, source.facts, verdicts)
    content = substitute(content, rmap)
    slots = {
        "head": _head(content["page"], kind),
        "page_head": _page_head(content),
        "header": _facts_list(content["header"]),
        "map": "\n".join(
            (
                [f'<p class="h-lead">{inline(content["map"]["lead"])}</p>']
                if content["map"].get("lead")
                else []
            )
            + [_facts_list(content["map"]["facts"])]
        ),
        "record": _record(content["record"], verdicts),
        "findings": _findings(content["findings"], verdicts),
        "evidence": _evidence(content["evidence"]),
        "closing": _closing(spec.get("closing")),
    }
    template = (TEMPLATES / "report.html").read_bytes().replace(b"\r\n", b"\n").decode("utf-8")
    used = set(SLOT.findall(template))
    if used != set(slots):
        raise ReportError(f"template slots differ from the generator: {sorted(used ^ set(slots))}")
    return SLOT.sub(lambda m: slots[m.group(1)], template)


def render_report(spec_path: Path, redaction_map: Path | None = None) -> bytes:
    """Render and scan. Raises ReportError, with findings, if anything sensitive remains."""
    spec_path = Path(spec_path)
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    rmap = load_map(redaction_map) if redaction_map else None
    source = load_source(spec["source"], spec_path.parent)
    html = build(spec, source, rmap)
    findings = scan_text(html, rmap)
    if findings:
        kinds = sorted({f["kind"] for f in findings})
        raise ReportError(
            f"redaction scan failed: {len(findings)} finding(s) of kind {', '.join(kinds)}",
            findings,
        )
    return html.encode("utf-8")


def _write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp = tempfile.mkstemp(dir=path.parent, prefix=".report-")
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
        os.replace(temp, path)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise


def write_report(
    spec_path: Path,
    out: Path,
    redaction_map: Path | None = None,
    pdf: Path | None = None,
    site_root: Path | None = None,
) -> bytes:
    """Write the HTML (and PDF) only after the scan passes. Nothing is written on failure."""
    data = render_report(spec_path, redaction_map)
    if pdf is not None:
        from .pdf import html_to_pdf

        html_to_pdf(data, Path(pdf), site_root or Path(__file__).resolve().parents[2] / "site")
    _write_atomic(Path(out), data)
    return data
