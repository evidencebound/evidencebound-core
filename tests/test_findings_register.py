"""Enforce docs/findings/README.md, the owner decision register.

Each register row must:

* have a unique ID, a known severity and status, and at least two options;
* give a reply syntax whose choices are exactly the row's options, in order;
* cite at least one existing source path. A finding doc cited as source must have a
  ``## <ID>`` heading, and the options it names must be the row's options;
* name at least one collected pytest node that is not skip/xfail-marked.

Every ``## <ID>`` heading in ``docs/findings/*.md`` must have a row that cites that doc.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from pathlib import Path

import pytest
from test_threat_model_coverage import (
    collect,
    is_collected,
    node_ids,
    read_repo_source,
    skip_problems,
)

ROOT = Path(__file__).resolve().parents[1]
FINDINGS = ROOT / "docs" / "findings"
REGISTER = FINDINGS / "README.md"
HEADING = "## Register"
COLUMNS = ["ID", "Item", "Source", "Severity", "Status", "Options", "Reply", "Pinned by"]
SEVERITIES = frozenset({"medium", "low", "info"})
STATUSES = frozenset({"open", "fixed", "accepted"})
FINDING_HEADING = re.compile(r"^## ([A-Z]\d+)\b", re.MULTILINE)

Row = list[str]


def split_row(line: str) -> Row:
    """Split a Markdown table row on unescaped pipes and unescape ``\\|``."""
    cells = re.split(r"(?<!\\)\|", line.strip().strip("|"))
    return [cell.strip().replace("\\|", "|") for cell in cells]


def parse_register(text: str) -> tuple[Row, list[Row]]:
    lines = text.splitlines()
    try:
        start = next(i for i, line in enumerate(lines) if line.strip() == HEADING)
    except StopIteration as exc:
        raise AssertionError(f"heading {HEADING!r} not found") from exc
    table: list[str] = []
    for line in lines[start + 1 :]:
        stripped = line.strip()
        if stripped.startswith("|"):
            table.append(stripped)
        elif table or stripped.startswith("#"):
            break
    if len(table) < 2 or not re.fullmatch(r"\|(\s*:?-+:?\s*\|)+", table[1]):
        raise AssertionError(f"no Markdown table under {HEADING!r}")
    return split_row(table[0]), [split_row(line) for line in table[2:]]


def doc_finding_ids(text: str) -> list[str]:
    return FINDING_HEADING.findall(text)


def register_problems(
    header: Row,
    rows: list[Row],
    collected: set[str],
    read_source: Callable[[str], str | None],
    finding_docs: Mapping[str, str],
) -> list[str]:
    """Return every way the register breaks its contract (empty means valid).

    ``finding_docs`` maps repo-relative finding-doc paths to their text.
    """
    if header != COLUMNS:
        return [f"register columns are {header}, expected {COLUMNS}"]
    problems: list[str] = []
    bad = [r[0] if r else "?" for r in rows if len(r) != len(COLUMNS)]
    if bad:
        return [f"row {name!r} does not have {len(COLUMNS)} cells" for name in bad]

    seen: set[str] = set()
    cited: set[tuple[str, str]] = set()
    for fid, _item, source, severity, status, options, reply, pinned in rows:
        tag = f"{fid!r}"
        if not re.fullmatch(r"[A-Z]\d+", fid):
            problems.append(f"{tag}: ID must look like F1")
        if fid in seen:
            problems.append(f"{tag}: duplicate ID")
        seen.add(fid)
        if severity not in SEVERITIES:
            problems.append(f"{tag}: severity {severity!r} not in {sorted(SEVERITIES)}")
        if status not in STATUSES:
            problems.append(f"{tag}: status {status!r} not in {sorted(STATUSES)}")

        bold = re.findall(r"\*\*([^*]+)\*\*", options)
        choices = []
        for token in bold:
            if token.startswith(f"{fid}-") and len(token) > len(fid) + 1:
                choices.append(token[len(fid) + 1 :])
            else:
                problems.append(f"{tag}: option {token!r} is not named {fid}-<choice>")
        if len(choices) < 2:
            problems.append(f"{tag}: needs at least two options")
        if len(set(choices)) != len(choices):
            problems.append(f"{tag}: duplicate option")
        expected_reply = f"`OWNER: {fid}-<{'|'.join(choices)}>`"
        if reply != expected_reply:
            problems.append(f"{tag}: reply {reply!r} does not match options {expected_reply!r}")

        paths = node_ids(source)
        if not paths:
            problems.append(f"{tag}: source cites no path")
        for path in paths:
            if path in finding_docs:
                cited.add((path, fid))
                text = finding_docs[path]
                if fid not in doc_finding_ids(text):
                    problems.append(f"{tag}: {path} has no '## {fid}' heading")
                named = sorted(set(re.findall(rf"\b{re.escape(fid)}-([A-Z])\b", text)))
                if named and named != sorted(choices):
                    problems.append(f"{tag}: options {choices} differ from {path}: {named}")
            elif read_source(path) is None:
                problems.append(f"{tag}: source {path} not found")

        ids = node_ids(pinned)
        if not ids:
            problems.append(f"{tag}: no pinning test node IDs")
        for node_id in ids:
            if not is_collected(node_id, collected):
                problems.append(f"{tag}: {node_id} is not a collected test")
                continue
            path, _, function = node_id.partition("::")
            text_or_none = read_source(path)
            if text_or_none is None:
                problems.append(f"{tag}: {path} not found")
                continue
            base = function.split("[", 1)[0]
            problems += [f"{tag}: {node_id}: {p}" for p in skip_problems(text_or_none, base)]

    for path, text in sorted(finding_docs.items()):
        for fid in doc_finding_ids(text):
            if (path, fid) not in cited:
                problems.append(f"{path}: finding {fid} has no register row citing it")
    return problems


def finding_docs() -> dict[str, str]:
    return {
        path.relative_to(ROOT).as_posix(): path.read_text(encoding="utf-8")
        for path in sorted(FINDINGS.glob("*.md"))
        if path.name != "README.md"
    }


# ---------------------------------------------------------------------------
# The enforced check
# ---------------------------------------------------------------------------


def test_register_rows_are_complete_and_pinned_by_collected_unskipped_tests() -> None:
    header, rows = parse_register(REGISTER.read_text(encoding="utf-8"))
    referenced = sorted(
        {
            node.partition("::")[0]
            for row in rows
            if len(row) == len(COLUMNS)
            for node in node_ids(row[7])
        }
    )
    assert referenced, "register references no test files"
    missing = [p for p in referenced if read_repo_source(p) is None]
    assert not missing, missing
    problems = register_problems(
        header, rows, set(collect(tuple(referenced))), read_repo_source, finding_docs()
    )
    assert not problems, "\n".join(problems)


def test_register_covers_the_known_night_run_findings() -> None:
    # Guard against the parser silently reading an empty or truncated table.
    _, rows = parse_register(REGISTER.read_text(encoding="utf-8"))
    ids = {row[0] for row in rows}
    from_docs = {fid for text in finding_docs().values() for fid in doc_finding_ids(text)}
    assert from_docs == {
        *("F1", "F2", "F3", "S1", "S2"),
        *("V0", "V1", "V2", "V3", "V4"),
        *("A1", "A2", "A3", "A4"),
        *("P1", "P2", "P3"),
        *("G1", "G2", "G3"),
        *("K1", "K2"),
        *("I1", "I2", "I3", "I4", "I5"),
        *("B1", "B2", "B3", "B4"),
    }
    assert ids == from_docs | {
        *("C1", "W1", "D1", "D2", "N1", "E1", "E2", "E3", "R1", "R2", "O1", "M1"),
    }


# ---------------------------------------------------------------------------
# Self-tests: each check must be able to fail
# ---------------------------------------------------------------------------

SOURCE = """
import pytest

def test_a():
    assert True

@pytest.mark.parametrize("x", [1])
def test_p(x):
    assert x
"""
COLLECTED = {"tests/t.py::test_a", "tests/t.py::test_p[1]"}
DOC_PATH = "docs/findings/x.md"
DOC = "# X\n\n## X1 - thing\n\n**X1-A** fix. **X1-B** keep.\n"


def good_rows() -> list[Row]:
    return [
        [
            "X1",
            "thing",
            f"`{DOC_PATH}`",
            "low",
            "open",
            "**X1-A** fix; **X1-B** keep",
            "`OWNER: X1-<A|B>`",
            "`tests/t.py::test_a`<br>`tests/t.py::test_p`",
        ],
        [
            "Y1",
            "other",
            "T5, `tests/t.py`",
            "info",
            "fixed",
            "**Y1-keep** keep; **Y1-revert** revert",
            "`OWNER: Y1-<keep|revert>`",
            "`tests/t.py::test_p[1]`",
        ],
    ]


def run(
    rows: list[Row],
    source: str = SOURCE,
    docs: Mapping[str, str] | None = None,
    header: Row | None = None,
) -> list[str]:
    return register_problems(
        COLUMNS if header is None else header,
        rows,
        COLLECTED,
        lambda p: source if p == "tests/t.py" else None,
        {DOC_PATH: DOC} if docs is None else docs,
    )


def edit(row: int, column: int, value: str) -> Callable[[list[Row]], list[Row]]:
    def apply(rows: list[Row]) -> list[Row]:
        rows[row][column] = value
        return rows

    return apply


def test_self_check_accepts_valid_register() -> None:
    assert run(good_rows()) == []


@pytest.mark.parametrize(
    ("mutate", "expected"),
    [
        (lambda rows: rows[1:], "finding X1 has no register row"),
        (lambda rows: [rows[0], rows[0]], "duplicate ID"),
        (edit(0, 0, "x1"), "ID must look like"),
        (edit(0, 3, "critical"), "severity 'critical'"),
        (edit(0, 4, "done"), "status 'done'"),
        (edit(0, 5, "**X1-A** fix"), "at least two options"),
        (edit(0, 5, "**X1-A** fix; **Z-B** keep"), "is not named X1-<choice>"),
        (edit(0, 5, "**X1-A** fix; **X1-A** again"), "duplicate option"),
        (edit(0, 6, "`OWNER: X1-<A|B|C>`"), "does not match options"),
        (edit(0, 5, "**X1-A** fix; **X1-C** keep"), "differ from docs/findings/x.md"),
        (edit(0, 2, "none"), "source cites no path"),
        (edit(1, 2, "`tests/gone.py`"), "source tests/gone.py not found"),
        (edit(0, 7, "none yet"), "no pinning test node IDs"),
        (edit(0, 7, "`tests/t.py::test_gone`"), "test_gone is not a collected test"),
        (edit(1, 7, "`tests/t.py::test_p[2]`"), "test_p[2] is not a collected test"),
        (lambda rows: [rows[0][:7], rows[1]], "does not have 8 cells"),
    ],
)
def test_self_check_rejects_broken_register(
    mutate: Callable[[list[Row]], list[Row]], expected: str
) -> None:
    problems = run(mutate(good_rows()))
    assert any(expected in p for p in problems), problems


def test_self_check_rejects_doc_without_heading_and_wrong_columns() -> None:
    problems = run(good_rows(), docs={DOC_PATH: "# X\n\nno heading\n"})
    assert any("has no '## X1' heading" in p for p in problems), problems
    assert run(good_rows(), header=COLUMNS[:-1])[0].startswith("register columns are")


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (SOURCE.replace("def test_a", "@pytest.mark.skip\ndef test_a"), "mark.skip"),
        (SOURCE.replace("def test_a", "@pytest.mark.xfail\ndef test_a"), "mark.xfail"),
        (SOURCE.replace("    assert True\n", "    pytest.skip('x')\n", 1), "pytest.skip()"),
        (SOURCE + "\npytestmark = pytest.mark.skip\n", "module sets pytestmark"),
    ],
)
def test_self_check_rejects_skipped_pinning_tests(source: str, expected: str) -> None:
    problems = run(good_rows(), source)
    assert any(expected in p for p in problems), problems


def test_parser_handles_escaped_pipes_and_rejects_missing_table() -> None:
    header, rows = parse_register(f"{HEADING}\n\n| a | b |\n|---|---|\n| `x<A\\|B>` | y |\n")
    assert header == ["a", "b"] and rows == [["`x<A|B>`", "y"]]
    with pytest.raises(AssertionError, match="not found"):
        parse_register("# Other\n")
    with pytest.raises(AssertionError, match="no Markdown table"):
        parse_register(f"{HEADING}\n\ntext only\n")
