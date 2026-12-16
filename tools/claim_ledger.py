"""Render every status on the site from one claim ledger, and check for drift.

The ledger is site/data/claim-ledger.json. It is also served publicly at
/data/claim-ledger.json, so a reader or an agent can check a status without
parsing the pages.

Two kinds of binding connect a page to the ledger:

* A view region renders a whole list of claims:
      <!-- claim-ledger:home-ledger -->
      ...rows rendered from the ledger...
      <!-- /claim-ledger:home-ledger -->
* A chip marker binds one status chip to one claim:
      <!--claim:rab1--><span class="h-status s-benchmark">Benchmark</span>

Usage:
    python tools/claim_ledger.py           check, exit 1 on any problem
    python tools/claim_ledger.py --write   rewrite the bound parts of each page

The check fails when a page differs from what the ledger renders, when a status
chip is not bound to the ledger, or when a page states a count, version or
price that the ledger's facts do not allow.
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
SITE = ROOT / "site"
LEDGER = SITE / "data" / "claim-ledger.json"

VOCABULARY = (
    "Available",
    "Benchmark",
    "Released",
    "Published",
    "Demonstration",
    "In development",
    "Research",
    "Research concept",
    "Planned",
)

REGION = re.compile(
    r"<!-- claim-ledger:(?P<view>[a-z0-9-]+) -->(?P<nl>\r?\n)"
    r"(?P<body>.*?)"
    r"(?P=nl)<!-- /claim-ledger:(?P=view) -->",
    re.S,
)
MARKED_CHIP = re.compile(
    r"<!--claim:(?P<id>[a-z0-9-]+)-->"
    r'(?P<chip><span class="h-status [^"]*">[^<]*</span>)'
)
ANY_CHIP = re.compile(r'<span class="h-status[\s"]')
CLAIM_ID = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")


def load(path: Path = LEDGER) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(path.read_bytes().decode("utf-8"))
    return data


def site_pages(site: Path = SITE) -> list[Path]:
    return sorted(site.rglob("*.html"))


def _claims(ledger: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {claim["id"]: claim for claim in ledger["claims"]}


def _status_classes(ledger: dict[str, Any]) -> dict[str, str]:
    return {entry["status"]: entry["class"] for entry in ledger["statuses"]}


def validate(ledger: dict[str, Any], root: Path = ROOT) -> list[str]:
    """Problems with the ledger itself, before any page is read."""
    problems: list[str] = []
    statuses = [entry["status"] for entry in ledger["statuses"]]
    if tuple(statuses) != VOCABULARY:
        problems.append(f"status vocabulary must be exactly {list(VOCABULARY)}")
    classes = _status_classes(ledger)
    for status, css in classes.items():
        if not re.fullmatch(r"s-[a-z]+", css):
            problems.append(f"status {status!r} has an invalid class {css!r}")

    seen: set[str] = set()
    for claim in ledger["claims"]:
        cid = claim.get("id", "")
        where = f"claim {cid!r}"
        if not CLAIM_ID.fullmatch(cid):
            problems.append(f"{where}: id must be lowercase words joined by '-'")
        if cid in seen:
            problems.append(f"{where}: duplicate id")
        seen.add(cid)
        for field in ("name", "href", "status", "summary_html"):
            if not claim.get(field):
                problems.append(f"{where}: missing {field}")
        if claim.get("status") not in classes:
            problems.append(f"{where}: status {claim.get('status')!r} is not in the vocabulary")
        href = claim.get("href", "")
        if href.startswith("/"):
            target = root / "site" / href.lstrip("/")
            if href.endswith("/"):
                target = target / "index.html"
            if not target.is_file():
                problems.append(f"{where}: href {href} does not resolve to a site page")
        elif not href.startswith("https://"):
            problems.append(f"{where}: href must be a site path or an https URL")
        evidence = claim.get("evidence") or []
        if not evidence:
            problems.append(f"{where}: no evidence listed")
        for path in evidence:
            if not (root / path).exists():
                problems.append(f"{where}: evidence {path} does not exist in the repository")

    claims = _claims(ledger)
    for name, view in ledger["views"].items():
        if not (root / "site" / view["page"]).is_file():
            problems.append(f"view {name!r}: page {view['page']} does not exist")
        for row in view["rows"]:
            if row["claim"] not in claims:
                problems.append(f"view {name!r}: unknown claim {row['claim']!r}")

    for fact in ledger.get("facts", []):
        try:
            pattern = re.compile(fact["pattern"])
        except re.error as error:
            problems.append(f"fact {fact['id']!r}: bad pattern ({error})")
            continue
        if fact.get("claim") not in claims:
            problems.append(f"fact {fact['id']!r}: unknown claim {fact.get('claim')!r}")
        for value in fact.get("allowed", []):
            if not pattern.fullmatch(value):
                problems.append(
                    f"fact {fact['id']!r}: allowed value {value!r} does not match its pattern"
                )
    return problems


def chip(ledger: dict[str, Any], claim_id: str) -> str:
    status = _claims(ledger)[claim_id]["status"]
    css = _status_classes(ledger)[status]
    return f'<span class="h-status {css}">{html.escape(status)}</span>'


def render_view(ledger: dict[str, Any], view_name: str, newline: str = "\n") -> str:
    claims = _claims(ledger)
    rows = []
    for row in ledger["views"][view_name]["rows"]:
        claim = claims[row["claim"]]
        anchor = f' id="{row["anchor"]}"' if row.get("anchor") else ""
        summary = row.get("summary_html", claim["summary_html"])
        href = html.escape(claim["href"])
        name = html.escape(claim["name"], quote=False)
        rows.append(
            f'<li{anchor}><a href="{href}">{name}</a>'
            f"{chip(ledger, claim['id'])}<p>{summary}</p></li>"
        )
    return newline.join(rows)


def render_page(ledger: dict[str, Any], text: str) -> str:
    """The page with every bound region and chip rendered from the ledger."""
    claims = _claims(ledger)

    def region(match: re.Match[str]) -> str:
        view, nl = match["view"], match["nl"]
        if view not in ledger["views"]:
            return match[0]
        return (
            f"<!-- claim-ledger:{view} -->{nl}"
            f"{render_view(ledger, view, nl)}{nl}"
            f"<!-- /claim-ledger:{view} -->"
        )

    def marked(match: re.Match[str]) -> str:
        if match["id"] not in claims:
            return match[0]
        return f"<!--claim:{match['id']}-->{chip(ledger, match['id'])}"

    return MARKED_CHIP.sub(marked, REGION.sub(region, text))


def binding_problems(ledger: dict[str, Any], text: str) -> list[str]:
    """Chips that no binding covers, and bindings that name nothing in the ledger."""
    problems: list[str] = []
    claims = _claims(ledger)
    regions = [(m.start(), m.end()) for m in REGION.finditer(text)]
    for m in REGION.finditer(text):
        if m["view"] not in ledger["views"]:
            problems.append(f"region names unknown view {m['view']!r}")
    marked = set()
    for m in MARKED_CHIP.finditer(text):
        marked.add(m.start("chip"))
        if m["id"] not in claims:
            problems.append(f"chip marker names unknown claim {m['id']!r}")
    for m in ANY_CHIP.finditer(text):
        pos = m.start()
        if pos in marked or any(start <= pos < end for start, end in regions):
            continue
        line = text.count("\n", 0, pos) + 1
        problems.append(f"line {line}: status chip is not bound to the claim ledger")
    return problems


def visible_text(page_html: str) -> str:
    text = re.sub(r"<(script|style)\b.*?</\1>", " ", page_html, flags=re.S | re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", html.unescape(text))


def fact_problems(ledger: dict[str, Any], page_html: str) -> list[str]:
    """Counts, versions and prices on a page that the ledger does not allow."""
    text = visible_text(page_html)
    problems = []
    for fact in ledger.get("facts", []):
        allowed = set(fact["allowed"])
        for found in sorted(set(re.findall(fact["pattern"], text))):
            if found not in allowed:
                problems.append(
                    f"states {found!r}; ledger fact {fact['id']!r} allows {sorted(allowed)}"
                )
    return problems


def view_placement_problems(ledger: dict[str, Any], pages: dict[str, str]) -> list[str]:
    problems = []
    for name, view in ledger["views"].items():
        text = pages.get(view["page"], "")
        count = sum(1 for m in REGION.finditer(text) if m["view"] == name)
        if count != 1:
            problems.append(
                f"view {name!r} must appear exactly once in {view['page']}, found {count}"
            )
    return problems


def check(ledger: dict[str, Any], pages: dict[str, str], root: Path = ROOT) -> list[str]:
    """Every problem, as 'where: what' lines. An empty list means the site matches."""
    problems = [f"ledger: {p}" for p in validate(ledger, root)]
    if problems:
        return problems
    problems += [f"ledger: {p}" for p in view_placement_problems(ledger, pages)]
    for rel, text in sorted(pages.items()):
        problems += [f"{rel}: {p}" for p in binding_problems(ledger, text)]
        if render_page(ledger, text) != text:
            problems.append(
                f"{rel}: differs from the claim ledger (run tools/claim_ledger.py --write)"
            )
        problems += [f"{rel}: {p}" for p in fact_problems(ledger, text)]
    return problems


def read_pages(site: Path = SITE) -> dict[str, str]:
    return {
        path.relative_to(site).as_posix(): path.read_bytes().decode("utf-8")
        for path in site_pages(site)
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--write", action="store_true", help="rewrite bound regions and chips from the ledger"
    )
    args = parser.parse_args(argv)

    ledger = load()
    pages = read_pages()
    if args.write:
        problems = validate(ledger)
        if problems:
            print("\n".join(f"ledger: {p}" for p in problems), file=sys.stderr)
            return 1
        for rel, text in pages.items():
            rendered = render_page(ledger, text)
            if rendered != text:
                (SITE / rel).write_bytes(rendered.encode("utf-8"))
                pages[rel] = rendered
                print(f"rewrote {rel}")

    problems = check(ledger, pages)
    if problems:
        print("\n".join(problems), file=sys.stderr)
        return 1
    bound = sum(len(MARKED_CHIP.findall(t)) for t in pages.values())
    rows = sum(len(v["rows"]) for v in ledger["views"].values())
    print(
        f"claim ledger ok: {len(ledger['claims'])} claims, {rows} rendered rows, "
        f"{bound} bound chips, {len(pages)} pages checked"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
