"""Enforce docs/SECURITY_INVARIANT_COVERAGE.md against docs/SECURITY_REVIEW_SCOPE.md.

Every "Critical security invariant" must appear in the map, word for word and in order, and
must name at least one collected, non-skipped pytest node. Register IDs cited in the map must
exist in docs/findings/README.md; known gaps must be open or accepted rows, and the status
column must say ``known gap`` exactly when gaps are cited. Repository paths cited in the scope
document must exist.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from pathlib import Path

import pytest
from test_findings_register import REGISTER, parse_register
from test_threat_model_coverage import (
    collect,
    is_collected,
    node_ids,
    read_repo_source,
    skip_problems,
)

ROOT = Path(__file__).resolve().parents[1]
SCOPE = ROOT / "docs" / "SECURITY_REVIEW_SCOPE.md"
COVERAGE = ROOT / "docs" / "SECURITY_INVARIANT_COVERAGE.md"
SCOPE_HEADING = "## Critical security invariants"
COVERAGE_HEADING = "# Security invariant test coverage"
COLUMNS = ["#", "Invariant", "Tests", "Known gaps", "Related", "Status"]
NONE = "—"

Row = list[str]


def parse_invariants(text: str) -> list[tuple[str, str]]:
    """Return ``(number, text)`` for the numbered list under the invariants heading."""
    lines = text.splitlines()
    try:
        start = next(i for i, line in enumerate(lines) if line.strip() == SCOPE_HEADING)
    except StopIteration as exc:
        raise AssertionError(f"heading {SCOPE_HEADING!r} not found") from exc
    items: list[tuple[str, str]] = []
    for line in lines[start + 1 :]:
        if line.startswith("#"):
            break
        match = re.fullmatch(r"(\d+)\. (.+)", line.strip())
        if match:
            items.append((match.group(1), match.group(2).strip()))
    if not items:
        raise AssertionError(f"no numbered list under {SCOPE_HEADING!r}")
    return items


def parse_coverage(text: str) -> tuple[Row, list[Row]]:
    lines = text.splitlines()
    try:
        start = next(i for i, line in enumerate(lines) if line.strip() == COVERAGE_HEADING)
    except StopIteration as exc:
        raise AssertionError(f"heading {COVERAGE_HEADING!r} not found") from exc
    table: list[str] = []
    for line in lines[start + 1 :]:
        stripped = line.strip()
        if stripped.startswith("|"):
            table.append(stripped)
        elif table or stripped.startswith("## "):
            break
    if len(table) < 2 or not re.fullmatch(r"\|(\s*:?-+:?\s*\|)+", table[1]):
        raise AssertionError(f"no Markdown table under {COVERAGE_HEADING!r}")

    def split(row: str) -> Row:
        return [cell.strip() for cell in row.strip("|").split("|")]

    return split(table[0]), [split(row) for row in table[2:]]


def register_ids(cell: str) -> list[str]:
    if cell == NONE:
        return []
    return [part.strip() for part in cell.split(",")]


def scope_paths(text: str) -> list[str]:
    """Backticked tokens in the scope document that name repository paths."""
    tokens = re.findall(r"`([^`\s]+)`", text)
    return sorted(
        {t for t in tokens if "/" in t and "://" not in t and not t.startswith("'")}
    )


def coverage_problems(
    invariants: list[tuple[str, str]],
    header: Row,
    rows: list[Row],
    collected: set[str],
    read_source: Callable[[str], str | None],
    register: Mapping[str, str],
) -> list[str]:
    """Return every way the map breaks its contract (empty means valid).

    ``register`` maps register IDs to their status (``open``, ``accepted`` or ``fixed``).
    """
    if header != COLUMNS:
        return [f"coverage columns are {header}, expected {COLUMNS}"]
    bad = [r[0] if r else "?" for r in rows if len(r) != len(COLUMNS)]
    if bad:
        return [f"row {name!r} does not have {len(COLUMNS)} cells" for name in bad]

    problems: list[str] = []
    expected = [tuple(i) for i in invariants]
    actual = [(r[0], r[1]) for r in rows]
    for item in expected:
        if item not in actual:
            problems.append(f"invariant {item[0]} not in coverage map (or text differs)")
    for item in actual:
        if item not in expected:
            problems.append(f"coverage row {item[0]} not in scope document (or text differs)")
    if not problems and actual != expected:
        problems.append("coverage rows are not in scope-document order")

    for number, _text, tests, gaps, related, status in rows:
        tag = f"invariant {number}"
        ids = node_ids(tests)
        if not ids:
            problems.append(f"{tag}: no test node IDs")
        for node_id in ids:
            if not is_collected(node_id, collected):
                problems.append(f"{tag}: {node_id} is not a collected test")
                continue
            path, _, function = node_id.partition("::")
            source = read_source(path)
            if source is None:
                problems.append(f"{tag}: {path} not found")
                continue
            base = function.split("[", 1)[0]
            problems += [f"{tag}: {node_id}: {p}" for p in skip_problems(source, base)]

        gap_ids = register_ids(gaps)
        related_ids = register_ids(related)
        for column, cited in (("known gap", gap_ids), ("related", related_ids)):
            if len(set(cited)) != len(cited):
                problems.append(f"{tag}: duplicate {column} ID")
            for fid in cited:
                if fid not in register:
                    problems.append(f"{tag}: {column} {fid!r} is not a register row")
        for fid in set(gap_ids) & set(related_ids):
            problems.append(f"{tag}: {fid} is both a known gap and related")
        for fid in gap_ids:
            if register.get(fid, "open") not in ("open", "accepted"):
                problems.append(
                    f"{tag}: known gap {fid} is {register[fid]!r}, neither open nor accepted"
                )
        want = "known gap" if gap_ids else "covered"
        if status != want:
            problems.append(f"{tag}: status {status!r}, expected {want!r}")
    return problems


def register_statuses() -> dict[str, str]:
    _, rows = parse_register(REGISTER.read_text(encoding="utf-8"))
    return {row[0]: row[4] for row in rows}


def invariants() -> list[tuple[str, str]]:
    return parse_invariants(SCOPE.read_text(encoding="utf-8"))


def coverage() -> tuple[Row, list[Row]]:
    return parse_coverage(COVERAGE.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# The enforced checks
# ---------------------------------------------------------------------------


def test_every_invariant_maps_to_collected_unskipped_tests_and_register_rows() -> None:
    header, rows = coverage()
    referenced = sorted(
        {
            node.partition("::")[0]
            for row in rows
            if len(row) == len(COLUMNS)
            for node in node_ids(row[2])
        }
    )
    assert referenced, "coverage map references no test files"
    missing = [p for p in referenced if read_repo_source(p) is None]
    assert not missing, missing
    problems = coverage_problems(
        invariants(),
        header,
        rows,
        set(collect(tuple(referenced))),
        read_repo_source,
        register_statuses(),
    )
    assert not problems, "\n".join(problems)


def test_scope_document_invariant_list_is_the_one_documented() -> None:
    # Guard against the parser silently reading an empty or truncated list.
    items = invariants()
    assert [n for n, _ in items] == [str(i) for i in range(1, 13)]
    assert items[0][1].startswith("Protected checkpoint payload modification")
    assert items[-1][1].startswith("Framework/adaptor lifecycle failure")


def test_known_gaps_named_in_the_plan_are_stated() -> None:
    # The map must not mark these invariants plainly covered while the pinned gaps stay open.
    _, rows = coverage()
    gaps = {row[0]: set(register_ids(row[3])) for row in rows}
    related = {row[0]: set(register_ids(row[4])) for row in rows}
    # F3-A accepted the behaviour; it did not close the gap.
    assert "F3" in gaps["7"]
    assert register_statuses()["F3"] == "accepted"
    # A1 was fixed by owner decisions A1-A and A1-D (2026-12-25): invariant 12 must still cite
    # it, now as related, and must not list it as an open gap.
    assert "A1" not in gaps["12"]
    assert "A1" in related["12"]
    assert register_statuses()["A1"] == "fixed"
    # F1 was fixed by owner decision F1-C (night 2026-12-17): invariant 7 must still cite it,
    # now as related, and must not list it as an open gap.
    assert "F1" not in gaps["7"]
    assert "F1" in related["7"]
    assert register_statuses()["F1"] == "fixed"
    # F2 was fixed by owner decision F2-B (night 2026-12-17): invariant 6 must still cite it,
    # now as related, and must not list it as an open gap.
    assert "F2" not in gaps["6"]
    assert "F2" in related["6"]
    assert register_statuses()["F2"] == "fixed"


def test_every_repository_path_in_the_scope_document_exists() -> None:
    paths = scope_paths(SCOPE.read_text(encoding="utf-8"))
    assert "src/evidencebound/canonical.py" in paths
    assert "docs/SECURITY_INVARIANT_COVERAGE.md" in paths
    missing = [p for p in paths if not (ROOT / p).exists()]
    assert not missing, missing


# ---------------------------------------------------------------------------
# Self-tests: each check must be able to fail
# ---------------------------------------------------------------------------

INVARIANTS = [("1", "A holds."), ("2", "B holds.")]
SOURCE = """
import pytest

def test_a():
    assert True

@pytest.mark.parametrize("x", [1])
def test_p(x):
    assert x
"""
COLLECTED = {"tests/t.py::test_a", "tests/t.py::test_p[1]"}
REGISTER_STATUS = {"F1": "open", "V0": "fixed", "S2": "open"}


def good_rows() -> list[Row]:
    return [
        ["1", "A holds.", "`tests/t.py::test_a`", "F1", "S2", "known gap"],
        ["2", "B holds.", "`tests/t.py::test_p`", NONE, "V0", "covered"],
    ]


def run(rows: list[Row], source: str = SOURCE, header: Row | None = None) -> list[str]:
    return coverage_problems(
        INVARIANTS,
        COLUMNS if header is None else header,
        rows,
        COLLECTED,
        lambda p: source if p == "tests/t.py" else None,
        REGISTER_STATUS,
    )


def edit(row: int, column: int, value: str) -> Callable[[list[Row]], list[Row]]:
    def mutate(rows: list[Row]) -> list[Row]:
        rows[row][column] = value
        return rows

    return mutate


def test_self_check_accepts_valid_map() -> None:
    assert run(good_rows()) == []


@pytest.mark.parametrize(
    ("mutate", "expected"),
    [
        (lambda rows: rows[:1], "invariant 2 not in coverage map"),
        (edit(1, 1, "B usually holds."), "coverage row 2 not in scope document"),
        (lambda rows: [rows[1], rows[0]], "not in scope-document order"),
        (edit(0, 2, "none yet"), "invariant 1: no test node IDs"),
        (edit(0, 2, "`tests/t.py::test_gone`"), "test_gone is not a collected test"),
        (edit(1, 2, "`tests/t.py::test_p[2]`"), "test_p[2] is not a collected test"),
        (edit(0, 3, "Z9"), "known gap 'Z9' is not a register row"),
        (edit(1, 4, "Z9"), "related 'Z9' is not a register row"),
        (edit(0, 3, "F1, F1"), "duplicate known gap ID"),
        (edit(0, 4, "F1"), "F1 is both a known gap and related"),
        (edit(1, 3, "V0"), "known gap V0 is 'fixed', neither open nor accepted"),
        (edit(0, 5, "covered"), "status 'covered', expected 'known gap'"),
        (edit(1, 5, "known gap"), "status 'known gap', expected 'covered'"),
        (edit(0, 3, NONE), "status 'known gap', expected 'covered'"),
        (lambda rows: [rows[0][:5], rows[1]], "does not have 6 cells"),
    ],
)
def test_self_check_rejects_broken_map(
    mutate: Callable[[list[Row]], list[Row]], expected: str
) -> None:
    problems = run(mutate(good_rows()))
    assert any(expected in p for p in problems), problems


def test_self_check_rejects_wrong_columns_and_skipped_tests() -> None:
    problems = run(good_rows(), header=["#", "Invariant", "Tests", "Gaps", "Related", "Status"])
    assert problems and "coverage columns" in problems[0]
    skipped = SOURCE.replace("def test_a", "@pytest.mark.skip\ndef test_a")
    assert any("mark.skip" in p for p in run(good_rows(), skipped))
    renamed = SOURCE.replace("def test_a", "def test_renamed")
    assert any("function 'test_a' not found" in p for p in run(good_rows(), renamed))


def test_parsers_reject_missing_heading_list_and_table() -> None:
    with pytest.raises(AssertionError, match="not found"):
        parse_invariants("# Other\n")
    with pytest.raises(AssertionError, match="no numbered list"):
        parse_invariants(f"{SCOPE_HEADING}\n\ntext only\n\n## Next\n1. late item\n")
    with pytest.raises(AssertionError, match="not found"):
        parse_coverage("# Other\n")
    with pytest.raises(AssertionError, match="no Markdown table"):
        parse_coverage(f"{COVERAGE_HEADING}\n\ntext only\n\n## Notes\n| a |\n|---|\n")


def test_scope_path_extraction_ignores_urls_and_plain_tokens() -> None:
    text = "See `src/a.py`, `compat/`, `ALLOW`, `https://x.org/y` and `v0.3.0`."
    assert scope_paths(text) == ["compat/", "src/a.py"]
