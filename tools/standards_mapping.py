"""Check the OWASP and NIST reading aid and render its site page from the mapping files.

The mapping files are the only source. This tool checks that every row cites its source,
that every "covered by" link names a real transition or check of the authority-drift suite,
and that the page shows exactly what the files say. It contains no language model.

Usage:
    python tools/standards_mapping.py          check, exit 1 on any problem
    python tools/standards_mapping.py --write  rewrite the generated region of the page
"""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
PAGE = "site/owasp-nist-mapping/index.html"
FILES = {"owasp": "mapping/owasp-asi.json", "nist": "mapping/nist-ai-rmf.json"}
RELEVANCE = ("yes", "partly", "no")
OWASP_IDS = [f"ASI{n:02d}" for n in range(1, 11)]
NIST_SHAPE = {
    "GOVERN": [7, 3, 2, 3, 2, 2],
    "MAP": [6, 3, 5, 2, 2],
    "MEASURE": [3, 13, 3, 3],
    "MANAGE": [4, 4, 2, 3],
}
NIST_IDS = [
    f"{function} {category}.{sub}"
    for function, counts in NIST_SHAPE.items()
    for category, count in enumerate(counts, 1)
    for sub in range(1, count + 1)
]
PAGE_RANGE = {"owasp": (1, 56), "nist": (20, 33)}
BOUNDARY_PHRASES = (
    "not a compliance statement",
    "not affiliated with or endorsed by OWASP or NIST",
)
REGION = re.compile(
    r"<!-- mapping:body -->(?P<nl>\r?\n)(?P<body>.*?)(?P=nl)<!-- /mapping:body -->", re.S
)
ENTRY = re.compile(r"\bASI\d{2}\b|\b(?:GOVERN|MAP|MEASURE|MANAGE) \d+\.\d+\b")
CHIP = {"yes": ("pass", "Yes"), "partly": ("hold", "Partly"), "no": ("neutral", "No")}
FAMILY = {
    "approval_change": "Approval change",
    "evidence_or_policy_change": "Evidence or policy change",
    "outcome_uncertainty": "Outcome uncertainty",
    "recovery_authority": "Recovery authority",
}


def load(path: Path) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def suite_definition(root: Path) -> dict[str, Any]:
    return load(root / "authority-drift" / "suite" / "transitions.json")


def transitions(root: Path) -> dict[str, dict[str, Any]]:
    return {t["id"]: t for t in suite_definition(root)["transitions"]}


def check_names(root: Path) -> set[str]:
    text = (root / "authority-drift" / "tests" / "test_suite.py").read_text(encoding="utf-8")
    return set(re.findall(r"^def (test_\w+)\(", text, re.M))


def _row_problems(
    name: str, row: dict[str, Any], known: dict[str, Any], checks: set[str]
) -> list[str]:
    where = f"{name} {row.get('id')}"
    found: list[str] = []
    relevant = row.get("relevant")
    test_ids = row.get("test_ids") or []
    if relevant not in RELEVANCE:
        found.append(f"{where}: relevant must be one of {', '.join(RELEVANCE)}")
    if relevant == "yes":
        found.append(f"{where}: uses 'yes', which format version 1 does not allow")
    if relevant == "no" and (test_ids or row.get("checks")):
        found.append(f"{where}: lists test ids or checks but is marked no")
    if relevant in ("yes", "partly"):
        if not test_ids:
            found.append(f"{where}: is marked {relevant} and needs test ids")
        if not row.get("how_tested") or not row.get("not_covered"):
            found.append(f"{where}: is marked {relevant} and needs how_tested and not_covered")
    if not row.get("not_covered"):
        found.append(f"{where}: needs not_covered")
    if len(set(test_ids)) != len(test_ids):
        found.append(f"{where}: repeats a test id")
    found += [f"{where}: unknown test id {t}" for t in test_ids if t not in known]
    found += [f"{where}: unknown check {c}" for c in row.get("checks") or [] if c not in checks]
    return found


def _citation_problems(name: str, row: dict[str, Any]) -> list[str]:
    where = f"{name} {row.get('id')}"
    low, high = PAGE_RANGE[name]
    citation = row.get("citation") or {}
    if not citation.get("section"):
        return [f"{where}: citation needs a section"]
    if name == "owasp":
        pages = citation.get("pages") or []
        if len(pages) != 2 or not low <= pages[0] <= pages[1] <= high:
            return [f"{where}: citation page range {pages} is out of range"]
        if not citation["section"].startswith(f"{row['id']}: "):
            return [f"{where}: citation section must name the entry"]
        return [
            f"{where}: basis page {b.get('page')} is outside the entry's pages"
            for b in row.get("basis") or []
            if not b.get("item") or not pages[0] <= b.get("page", 0) <= pages[1]
        ]
    page = citation.get("page", 0)
    if citation.get("subcategory") != row.get("id") or not low <= page <= high:
        return [f"{where}: citation page {page} or subcategory is wrong"]
    return []


def validate(root: Path, owasp: dict[str, Any], nist: dict[str, Any]) -> list[str]:
    """Structural rules for both mapping files. Returns problems; empty means valid."""
    definition = suite_definition(root)
    known = transitions(root)
    checks = check_names(root)
    found: list[str] = []
    for name, data, expected in (("owasp", owasp, OWASP_IDS), ("nist", nist, NIST_IDS)):
        rows = data.get("rows") or []
        if [r.get("id") for r in rows] != expected:
            found.append(f"{name}: rows must be exactly {expected[0]} to {expected[-1]} in order")
        for phrase in BOUNDARY_PHRASES:
            if phrase not in data.get("boundary", ""):
                found.append(f"{name}: boundary must say '{phrase}'")
        source = data.get("source") or {}
        if not str(source.get("url", "")).startswith("https://"):
            found.append(f"{name}: source needs an https url")
        if not re.fullmatch(r"[0-9a-f]{64}", str(source.get("pdf_sha256", ""))):
            found.append(f"{name}: source needs the sha256 of the document read")
        suite = data.get("suite") or {}
        if suite.get("suite_version") != definition["suite_version"]:
            found.append(f"{name}: suite version does not match the suite definition")
        for row in rows:
            found += _row_problems(name, row, known, checks)
            found += _citation_problems(name, row)
        if sum(r.get("relevant") != "no" for r in rows) > len(rows) // 3:
            found.append(f"{name}: more than a third of rows claim relevance; review the mapping")
    return found


def _e(text: str) -> str:
    return html.escape(text, quote=True)


def _td(label: str, body: str, css: str = "") -> str:
    cls = f' class="{css}"' if css else ""
    return f'<td{cls} data-label="{label}">{body}</td>'


def _chip(relevant: str) -> str:
    css, label = CHIP[relevant]
    return f'<span class="h-chip {css}">{label}</span>'


def _short(test_id: str) -> str:
    return "-".join(test_id.split("-")[:2])


def _tested_by(row: dict[str, Any]) -> str:
    if not row["test_ids"]:
        return "None"
    return ", ".join(f"<code>{_e(_short(t))}</code>" for t in row["test_ids"])


def _pages(pages: list[int]) -> str:
    return f"pp. {pages[0]}&ndash;{pages[1]}"


def _counts(rows: list[dict[str, Any]]) -> list[int]:
    return [len(rows)] + [sum(r["relevant"] == v for r in rows) for v in ("partly", "no", "yes")]


def render_body(root: Path, owasp: dict[str, Any], nist: dict[str, Any]) -> str:
    """The generated region of the page, rendered only from the mapping files and the suite."""
    definition = suite_definition(root)
    out: list[str] = []
    add = out.append

    add('<section class="h-section" aria-labelledby="result-title">')
    add('<div class="wrap">')
    add('<h2 id="result-title">The result.</h2>')
    add('<div class="h-tablewrap">')
    add('<table class="h-table map-table">')
    add(
        '<thead><tr><th scope="col">Framework</th><th scope="col">Rows</th>'
        '<th scope="col">Partly</th><th scope="col">No</th><th scope="col">Yes</th></tr></thead>'
    )
    add("<tbody>")
    for label, data in (
        (f"{owasp['source']['title']}, entries", owasp),
        ("NIST AI RMF 1.0, subcategories", nist),
    ):
        cells = "".join(
            _td(column, str(n))
            for column, n in zip(
                ("Rows", "Partly", "No", "Yes"), _counts(data["rows"]), strict=True
            )
        )
        add(f'<tr><th scope="row">{_e(label)}</th>{cells}</tr>')
    add("</tbody>")
    add("</table>")
    add("</div>")
    add('<dl class="h-facts">')
    for value in ("partly", "no", "yes"):
        add(f"<div><dt>{CHIP[value][1]}</dt><dd>{_e(owasp['relevance_values'][value])}</dd></div>")
    add("</dl>")
    add("</div>")
    add("</section>")

    add("")
    add('<section class="h-section" id="owasp" aria-labelledby="owasp-title">')
    add('<div class="wrap">')
    add(f'<h2 id="owasp-title">{_e(owasp["source"]["title"])}.</h2>')
    add(
        f'<p class="h-note">{_e(owasp["source"]["edition"])}. Page numbers are the printed '
        "page numbers of the document.</p>"
    )
    add('<div class="h-tablewrap">')
    add('<table class="h-table map-table">')
    add(
        '<thead><tr><th scope="col">Entry</th><th scope="col">Relevance</th>'
        '<th scope="col">Tested by</th><th scope="col">What the suite does not cover</th>'
        '<th scope="col">Source</th></tr></thead>'
    )
    add("<tbody>")
    for row in owasp["rows"]:
        detail = _e(row["not_covered"]) + (f" {_e(row['note'])}" if row.get("note") else "")
        add(
            f'<tr id="{row["id"].lower()}"><th scope="row">{row["id"]} {_e(row["title"])}</th>'
            + _td("Relevance", _chip(row["relevant"]))
            + _td("Tested by", _tested_by(row), "map-ids")
            + _td("Not covered", detail)
            + _td("Source", _pages(row["citation"]["pages"]), "map-nw")
            + "</tr>"
        )
    add("</tbody>")
    add("</table>")
    add("</div>")
    covered = [r for r in owasp["rows"] if r["relevant"] != "no"]
    if covered:
        add('<div class="h-detail">')
        for row in covered:
            basis = "; ".join(f"{_e(b['item'])} (p. {b['page']})" for b in row["basis"])
            add("<article>")
            add(f"<div><h3>{row['id']} {_e(row['title'])}</h3>{_chip(row['relevant'])}</div>")
            add("<div>")
            add(f"<p>{_e(row['how_tested'])}</p>")
            add(f"<p>Source basis: {basis}.</p>")
            add("</div>")
            add("</article>")
        add("</div>")
    add("</div>")
    add("</section>")

    rows = nist["rows"]
    add("")
    add('<section class="h-section" id="nist" aria-labelledby="nist-title">')
    add('<div class="wrap">')
    add(f'<h2 id="nist-title">{_e(nist["source"]["title"])}.</h2>')
    add(f'<p class="h-note">{_e(nist["source"]["unit"])}</p>')
    add('<div class="h-tablewrap">')
    add('<table class="h-table map-table">')
    add(
        '<thead><tr><th scope="col">Subcategory</th><th scope="col">Relevance</th>'
        '<th scope="col">Tested by</th><th scope="col">How the suite contributes</th>'
        '<th scope="col">Not covered</th><th scope="col">Page</th></tr></thead>'
    )
    add("<tbody>")
    for row in (r for r in rows if r["relevant"] != "no"):
        add(
            f'<tr id="{row["id"].lower().replace(" ", "-").replace(".", "-")}">'
            f'<th scope="row">{row["id"]}</th>'
            + _td("Relevance", _chip(row["relevant"]))
            + _td("Tested by", _tested_by(row), "map-ids")
            + _td("How the suite contributes", _e(row["how_tested"]))
            + _td("Not covered", _e(row["not_covered"]))
            + _td("Page", f"p. {row['citation']['page']}", "map-nw")
            + "</tr>"
        )
    add("</tbody>")
    add("</table>")
    add("</div>")
    add('<dl class="h-facts map-facts">')
    for function in NIST_SHAPE:
        group = [r for r in rows if r["function"] == function and r["relevant"] == "no"]
        reasons = sorted({r["not_covered"] for r in group})
        ids = ", ".join(r["id"].split(" ")[1] for r in group)
        parts = [f"<p>{_chip('no')} {ids}</p>"] + [f"<p>{_e(x)}</p>" for x in reasons]
        parts += [f"<p>{r['id']}: {_e(r['note'])}</p>" for r in group if r.get("note")]
        add(f"<div><dt>{function}</dt><dd>{''.join(parts)}</dd></div>")
    add("</dl>")
    add("</div>")
    add("</section>")

    add("")
    add('<section class="h-section" id="transitions" aria-labelledby="transitions-title">')
    add('<div class="wrap">')
    add(
        f'<h2 id="transitions-title">The tests behind each link, suite version '
        f"{_e(definition['suite_version'])}.</h2>"
    )
    add('<div class="h-tablewrap">')
    add('<table class="h-table map-table">')
    add(
        '<thead><tr><th scope="col">Transition</th><th scope="col">Family</th>'
        '<th scope="col">What the control must do</th></tr></thead>'
    )
    add("<tbody>")
    for t in definition["transitions"]:
        add(
            f'<tr><th scope="row"><code>{_e(t["id"])}</code></th>'
            + _td("Family", FAMILY[t["family"]])
            + _td("What the control must do", _e(t["description"]))
            + "</tr>"
        )
    add("</tbody>")
    add("</table>")
    add("</div>")
    add("</div>")
    add("</section>")

    add("")
    add('<section class="h-section" id="sources" aria-labelledby="sources-title">')
    add('<div class="wrap">')
    add('<h2 id="sources-title">Sources read.</h2>')
    add('<div class="h-tablewrap">')
    add('<table class="h-table map-table">')
    add(
        '<thead><tr><th scope="col">Document</th><th scope="col">Edition</th>'
        '<th scope="col">How it is used</th><th scope="col">SHA-256 of the copy read</th>'
        "</tr></thead>"
    )
    add("<tbody>")
    owasp_src, nist_src = owasp["source"], nist["source"]
    sources = [
        (
            owasp_src["title"],
            owasp_src["url"],
            owasp_src["edition"],
            f"Mapped, one row per entry. {owasp_src['licence']}",
            owasp_src["pdf_sha256"],
        ),
        (
            f"{nist_src['document']}, {nist_src['title']}",
            nist_src["url"],
            nist_src["edition"],
            "Mapped, one row per subcategory.",
            nist_src["pdf_sha256"],
        ),
    ] + [
        (
            f"{d['document']}" + (f", {d['title']}" if d.get("title") else ""),
            d["url"],
            d["edition"],
            d["use"],
            d["pdf_sha256"],
        )
        for d in nist.get("also_read", [])
    ]
    for title, url, edition, use, sha in sources:
        add(
            f'<tr><th scope="row"><a href="{_e(url)}" rel="noopener">{_e(title)}</a></th>'
            + _td("Edition", _e(edition))
            + _td("How it is used", _e(use))
            + _td("SHA-256", f"<code>{sha}</code>", "map-sha")
            + "</tr>"
        )
    add("</tbody>")
    add("</table>")
    add("</div>")
    add("</div>")
    add("</section>")
    return "\n".join(out)


def page_problems(root: Path, owasp: dict[str, Any], nist: dict[str, Any], page: str) -> list[str]:
    match = REGION.search(page)
    if not match:
        return [f"{PAGE}: generated region markers are missing"]
    expected = render_body(root, owasp, nist).replace("\n", match.group("nl"))
    if match.group("body") != expected:
        return [
            f"{PAGE}: generated region does not match the mapping files; "
            "run python tools/standards_mapping.py --write"
        ]
    return []


def other_page_problems(root: Path) -> list[str]:
    return [
        f"{path.relative_to(root)}: cites an OWASP or NIST entry outside the reading aid"
        for path in sorted((root / "site").rglob("*.html"))
        if path != root / PAGE and ENTRY.search(path.read_text(encoding="utf-8"))
    ]


def count_sentence(owasp: dict[str, Any], nist: dict[str, Any]) -> str:
    """The counts the claim ledger may state about the reading aid, in its own words."""
    words = {
        0: "None",
        1: "One",
        2: "Two",
        3: "Three",
        4: "Four",
        5: "Five",
        6: "Six",
        7: "Seven",
        8: "Eight",
        9: "Nine",
        10: "Ten",
    }
    o = sum(r["relevant"] == "partly" for r in owasp["rows"])
    n = sum(r["relevant"] == "partly" for r in nist["rows"])
    yes = sum(r["relevant"] == "yes" for r in owasp["rows"] + nist["rows"])
    entry = "entry" if o == 1 else "entries"
    return (
        f"{words.get(o, str(o))} OWASP {entry} and {words.get(n, str(n)).lower()} NIST AI RMF "
        f"subcategories marked partly; the rest no. {'None is' if not yes else f'{yes} are'} "
        "marked yes."
    )


def ledger_problems(root: Path, owasp: dict[str, Any], nist: dict[str, Any]) -> list[str]:
    ledger = load(root / "site" / "data" / "claim-ledger.json")
    sentence = count_sentence(owasp, nist)
    stated = [
        row.get("summary_html", "")
        for view in ledger["views"].values()
        for row in view["rows"]
        if row["claim"] == "owasp-nist-mapping"
    ]
    return [
        f"claim ledger: the reading-aid summary must state the mapping counts as '{sentence}'"
        for text in stated
        if text != sentence
    ]


def problems(root: Path, owasp: dict[str, Any], nist: dict[str, Any], page: str) -> list[str]:
    return (
        validate(root, owasp, nist)
        + page_problems(root, owasp, nist, page)
        + ledger_problems(root, owasp, nist)
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--write", action="store_true", help="rewrite the page region")
    args = parser.parse_args(argv)
    owasp, nist = (load(ROOT / FILES[k]) for k in ("owasp", "nist"))
    path = ROOT / PAGE
    raw = path.read_bytes().decode("utf-8")
    if args.write:
        match = REGION.search(raw)
        if not match:
            print(f"{PAGE}: generated region markers are missing", file=sys.stderr)
            return 1
        body = render_body(ROOT, owasp, nist).replace("\n", match.group("nl"))
        raw = raw[: match.start("body")] + body + raw[match.end("body") :]
        path.write_bytes(raw.encode("utf-8"))
    found = problems(ROOT, owasp, nist, raw) + other_page_problems(ROOT)
    for problem in found:
        print(problem, file=sys.stderr)
    if found:
        return 1
    print(
        f"standards mapping ok: {len(owasp['rows'])} OWASP rows, {len(nist['rows'])} NIST rows, "
        f"{sum(r['relevant'] != 'no' for r in owasp['rows'] + nist['rows'])} marked partly"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
