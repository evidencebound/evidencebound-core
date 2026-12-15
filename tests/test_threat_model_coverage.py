"""Enforce docs/THREAT_COVERAGE.md against the THREAT_MODEL.md attacker/error-case table.

Every row of "Main attacker/error cases" must appear in the coverage map, in order and with
identical text, and must name at least one collected, non-skipped pytest node.
"""

from __future__ import annotations

import ast
import re
import subprocess
import sys
from collections.abc import Callable
from functools import cache
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
THREAT_MODEL = ROOT / "THREAT_MODEL.md"
COVERAGE = ROOT / "docs" / "THREAT_COVERAGE.md"
THREAT_HEADING = "## Main attacker/error cases"
COVERAGE_HEADING = "# Threat-model test coverage"
SKIP_MARKS = frozenset({"skip", "skipif", "xfail"})
SKIP_CALLS = frozenset({"skip", "xfail", "importorskip"})

Row = list[str]


def parse_table(text: str, heading: str) -> list[Row]:
    """Return the body rows of the first Markdown table after ``heading``."""
    lines = text.splitlines()
    try:
        start = next(i for i, line in enumerate(lines) if line.strip() == heading)
    except StopIteration as exc:
        raise AssertionError(f"heading {heading!r} not found") from exc
    table: list[str] = []
    for line in lines[start + 1 :]:
        stripped = line.strip()
        if stripped.startswith("|"):
            table.append(stripped)
        elif table:
            break
        elif stripped.startswith("#"):
            break
    if len(table) < 2 or not re.fullmatch(r"\|(\s*:?-+:?\s*\|)+", table[1]):
        raise AssertionError(f"no Markdown table under {heading!r}")
    return [[cell.strip() for cell in row.strip("|").split("|")] for row in table[2:]]


def node_ids(cell: str) -> list[str]:
    return re.findall(r"`([^`]+)`", cell)


def is_collected(node_id: str, collected: set[str]) -> bool:
    if node_id in collected:
        return True
    return "[" not in node_id and any(c.startswith(node_id + "[") for c in collected)


def skip_problems(source: str, function: str) -> list[str]:
    """Report skip/xfail marks on ``function`` (``name`` or ``Class::name``) in ``source``."""
    tree = ast.parse(source)
    problems: list[str] = []
    for statement in tree.body:
        if isinstance(statement, ast.Assign | ast.AnnAssign):
            targets = statement.targets if isinstance(statement, ast.Assign) else [statement.target]
            if any(isinstance(t, ast.Name) and t.id == "pytestmark" for t in targets):
                problems.append("module sets pytestmark")

    *classes, name = function.split("::")
    scope: list[ast.stmt] = tree.body
    for class_name in classes:
        found = next(
            (s for s in scope if isinstance(s, ast.ClassDef) and s.name == class_name), None
        )
        if found is None:
            return [*problems, f"class {class_name!r} not found"]
        problems += [f"class {class_name!r} is skip/xfail-marked" for _ in _marks(found)]
        scope = found.body
    target = next(
        (
            s
            for s in scope
            if isinstance(s, ast.FunctionDef | ast.AsyncFunctionDef) and s.name == name
        ),
        None,
    )
    if target is None:
        return [*problems, f"function {name!r} not found"]
    problems += [f"decorated with pytest.mark.{mark}" for mark in _marks(target)]
    for node in ast.walk(target):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "pytest"
            and node.func.attr in SKIP_CALLS
        ):
            problems.append(f"calls pytest.{node.func.attr}()")
    return problems


def _marks(node: ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef) -> list[str]:
    found: list[str] = []
    for decorator in node.decorator_list:
        expr = decorator.func if isinstance(decorator, ast.Call) else decorator
        if isinstance(expr, ast.Attribute) and expr.attr in SKIP_MARKS:
            found.append(expr.attr)
    return found


def coverage_problems(
    threat_rows: list[Row],
    coverage_rows: list[Row],
    collected: set[str],
    read_source: Callable[[str], str | None],
) -> list[str]:
    problems: list[str] = []
    if [len(r) for r in threat_rows] != [2] * len(threat_rows):
        problems.append("threat-model table rows must have exactly 2 cells")
    if [len(r) for r in coverage_rows] != [3] * len(coverage_rows):
        problems.append("coverage table rows must have exactly 3 cells")
        return problems
    expected = [tuple(r[:2]) for r in threat_rows]
    actual = [tuple(r[:2]) for r in coverage_rows]
    for row in expected:
        if row not in actual:
            problems.append(f"threat-model row not in coverage map: {row[0]!r}")
    for row in actual:
        if row not in expected:
            problems.append(f"coverage row not in threat model (or text differs): {row[0]!r}")
    if not problems and actual != expected:
        problems.append("coverage rows are not in threat-model order")

    for case, _, cell in coverage_rows:
        ids = node_ids(cell)
        if not ids:
            problems.append(f"{case!r}: no test node IDs")
        for node_id in ids:
            if not is_collected(node_id, collected):
                problems.append(f"{case!r}: {node_id} is not a collected test")
                continue
            path, _, function = node_id.partition("::")
            source = read_source(path)
            if source is None:
                problems.append(f"{case!r}: {path} not found")
                continue
            base = function.split("[", 1)[0]
            problems += [f"{case!r}: {node_id}: {p}" for p in skip_problems(source, base)]
    return problems


def read_repo_source(relative: str) -> str | None:
    path = ROOT / relative
    if not path.is_file() or ROOT not in path.resolve().parents:
        return None
    return path.read_text(encoding="utf-8")


@cache
def collect(paths: tuple[str, ...]) -> frozenset[str]:
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "--collect-only",
            "-q",
            "-o",
            "addopts=",
            "-p",
            "no:cacheprovider",
            *paths,
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=300,
        check=False,
    )
    assert completed.returncode == 0, completed.stdout[-2000:] + completed.stderr[-2000:]
    return frozenset(
        line.strip() for line in completed.stdout.splitlines() if "::" in line
    )


def threat_rows() -> list[Row]:
    return parse_table(THREAT_MODEL.read_text(encoding="utf-8"), THREAT_HEADING)


def coverage_rows() -> list[Row]:
    return parse_table(COVERAGE.read_text(encoding="utf-8"), COVERAGE_HEADING)


# ---------------------------------------------------------------------------
# The enforced check
# ---------------------------------------------------------------------------


def test_every_threat_model_row_maps_to_collected_unskipped_tests() -> None:
    coverage = coverage_rows()
    referenced = sorted(
        {node.partition("::")[0] for row in coverage if len(row) == 3 for node in node_ids(row[2])}
    )
    assert referenced, "coverage map references no test files"
    missing_files = [p for p in referenced if read_repo_source(p) is None]
    assert not missing_files, missing_files
    problems = coverage_problems(
        threat_rows(), coverage, set(collect(tuple(referenced))), read_repo_source
    )
    assert not problems, "\n".join(problems)


def test_threat_model_table_is_the_one_documented() -> None:
    rows = threat_rows()
    # Guard against the parser silently reading an empty or wrong table.
    assert len(rows) >= 25
    assert rows[0] == ["Protected output modified", "prior receipt mismatch → BLOCK"]
    assert rows[-1] == ["Graph cycle", "construction/reconstruction fails"]


# ---------------------------------------------------------------------------
# Self-tests: each check must be able to fail
# ---------------------------------------------------------------------------

THREAT = [["A", "a → BLOCK"], ["B", "b → BLOCK"]]
SOURCE = """
import pytest

def test_a():
    assert True

def test_b():
    assert True

@pytest.mark.parametrize("x", [1])
def test_p(x):
    assert x

class TestGroup:
    def test_m(self):
        assert True
"""
COLLECTED = {
    "tests/t.py::test_a",
    "tests/t.py::test_b",
    "tests/t.py::test_p[1]",
    "tests/t.py::TestGroup::test_m",
}


def run(coverage: list[Row], source: str = SOURCE) -> list[str]:
    return coverage_problems(
        THREAT, coverage, COLLECTED, lambda p: source if p == "tests/t.py" else None
    )


def good() -> list[Row]:
    return [
        ["A", "a → BLOCK", "`tests/t.py::test_a`<br>`tests/t.py::test_p`"],
        ["B", "b → BLOCK", "`tests/t.py::TestGroup::test_m`"],
    ]


def test_self_check_accepts_valid_map() -> None:
    assert run(good()) == []


@pytest.mark.parametrize(
    ("mutate", "expected"),
    [
        (lambda rows: rows[:1], "threat-model row not in coverage map: 'B'"),
        (lambda rows: rows + [["C", "c", "`tests/t.py::test_a`"]], "not in threat model"),
        (lambda rows: [rows[0], ["B", "b → ALLOW", rows[1][2]]], "text differs"),
        (lambda rows: [rows[1], rows[0]], "not in threat-model order"),
        (lambda rows: [rows[0], ["B", "b → BLOCK", "none yet"]], "'B': no test node IDs"),
        (
            lambda rows: [rows[0], ["B", "b → BLOCK", "`tests/t.py::test_gone`"]],
            "tests/t.py::test_gone is not a collected test",
        ),
        (
            lambda rows: [rows[0], ["B", "b → BLOCK", "`tests/t.py::test_p[2]`"]],
            "test_p[2] is not a collected test",
        ),
        (
            lambda rows: [rows[0], ["B", "b → BLOCK", "`tests/missing.py::test_a`"]],
            "is not a collected test",
        ),
        (lambda rows: [rows[0], ["B", "b → BLOCK"]], "exactly 3 cells"),
    ],
)
def test_self_check_rejects_broken_map(
    mutate: Callable[[list[Row]], list[Row]], expected: str
) -> None:
    problems = run(mutate(good()))
    assert any(expected in p for p in problems), problems


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (SOURCE.replace("def test_a", "@pytest.mark.skip\ndef test_a"), "mark.skip"),
        (
            SOURCE.replace("def test_a", "@pytest.mark.skipif(True, reason='x')\ndef test_a"),
            "mark.skipif",
        ),
        (SOURCE.replace("def test_a", "@pytest.mark.xfail\ndef test_a"), "mark.xfail"),
        (SOURCE.replace("    assert True\n", "    pytest.skip('x')\n", 1), "pytest.skip()"),
        (SOURCE + "\npytestmark = pytest.mark.skip\n", "module sets pytestmark"),
        (SOURCE.replace("class TestGroup:", "@pytest.mark.xfail\nclass TestGroup:"), "class"),
        (SOURCE.replace("def test_a", "def test_renamed"), "function 'test_a' not found"),
    ],
)
def test_self_check_rejects_skipped_or_missing_tests(source: str, expected: str) -> None:
    problems = run(good(), source)
    assert any(expected in p for p in problems), problems


def test_parser_rejects_missing_heading_and_missing_table() -> None:
    with pytest.raises(AssertionError, match="not found"):
        parse_table("# Other\n", THREAT_HEADING)
    with pytest.raises(AssertionError, match="no Markdown table"):
        parse_table(f"{THREAT_HEADING}\n\ntext only\n\n## Next\n| a |\n|---|\n", THREAT_HEADING)
