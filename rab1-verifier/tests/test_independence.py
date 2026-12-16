"""The verifier uses the standard library only and imports nothing from RAB-1."""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

PACKAGE = Path(__file__).resolve().parent.parent / "rab1_verifier"
ALLOWED = {"__future__", "argparse", "hashlib", "json", "os", "re", "sys", "pathlib", "typing"}


def imported_modules(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names.add(node.module.split(".")[0])
    return names


def test_only_standard_library_imports() -> None:
    sources = sorted(PACKAGE.rglob("*.py"))
    assert sources
    for path in sources:
        extra = imported_modules(path) - ALLOWED
        assert not extra, f"{path.name} imports {sorted(extra)}"


def test_command_line_runs_in_isolated_mode(tmp_path: Path) -> None:
    script = PACKAGE.parent / "rab1_verify.py"
    result = subprocess.run(
        [sys.executable, "-I", str(script), "--run-dir", str(tmp_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 2, result.stderr
    assert "verdict: UNVERIFIED" in result.stdout
