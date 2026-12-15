"""Contract tests for the clean-room external consumer fixture (#22, part 1).

The consumer lives in ``integrations/external_consumer`` as a separately
packaged project. These tests prove two things:

* it imports only the public surface (``evidencebound.__all__`` plus the
  documented ``evidencebound.providers.sqlite.SQLiteStore`` provider) and owns
  its adapter rather than reusing ``evidencebound.adapters``;
* its end-to-end scenario passes when run as a subprocess whose cwd is outside
  the repository.

Building wheels and installing them into a fresh venv is done by
``tools/run_external_consumer.py`` (part 2), which CI runs as its own job.
"""
from __future__ import annotations

import ast
import importlib.util
import json
import os
import subprocess
import sys
import types
from pathlib import Path

import pytest

import evidencebound

REPO = Path(__file__).resolve().parents[1]
CONSUMER_ROOT = REPO / "integrations" / "external_consumer"
CONSUMER_SRC = CONSUMER_ROOT / "src"
CONSUMER_PKG = CONSUMER_SRC / "eb_external_consumer"
PACKAGE = "eb_external_consumer"

# Documented provider modules and the names a consumer may import from them.
DOCUMENTED_PROVIDERS: dict[str, frozenset[str]] = {
    "evidencebound.providers.sqlite": frozenset({"SQLiteStore"}),
}
PUBLIC_NAMES = frozenset(evidencebound.__all__)
EXPECTED_SUMMARY: dict[str, object] = {
    "recompute": ["analysis", "decision"],
    "reusable": ["source", "report"],
    "requires_verification": [],
    "blocked": ["decision"],
    "gates": {
        "report_reusable": "ALLOW",
        "decision_no_reverification": "BLOCK",
        "decision_only_analysis": "BLOCK",
        "decision_wrong_id_binding": "BLOCK",
        "decision_full_path": "ALLOW",
        "unknown_step": "BLOCK",
    },
}


def _consumer_modules() -> list[Path]:
    modules = sorted(CONSUMER_PKG.glob("*.py"))
    assert modules, "consumer package has no modules"
    return modules


def _import_violations(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    violations: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".")[0]
                if top == "evidencebound" and alias.name != "evidencebound":
                    violations.append(f"{path.name}: import {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                # Relative imports must stay inside the consumer package.
                continue
            module = node.module or ""
            if module.split(".")[0] != "evidencebound":
                continue
            names = {alias.name for alias in node.names}
            if module == "evidencebound":
                allowed: frozenset[str] = PUBLIC_NAMES
            else:
                allowed = DOCUMENTED_PROVIDERS.get(module, frozenset())
            for name in sorted(names):
                if name == "*" or name not in allowed:
                    violations.append(f"{path.name}: from {module} import {name}")
        elif isinstance(node, ast.Attribute):
            # Block reaching private state such as ``store._connection``.
            if node.attr.startswith("_") and not node.attr.startswith("__"):
                violations.append(f"{path.name}: private attribute access .{node.attr}")
    return violations


def test_consumer_is_separately_packaged() -> None:
    pyproject = (CONSUMER_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert 'name = "eb-external-consumer"' in pyproject
    assert '"evidencebound-core"' in pyproject
    assert (CONSUMER_PKG / "__init__.py").is_file()
    assert not (REPO / "src" / PACKAGE).exists()


def test_consumer_imports_only_public_api() -> None:
    violations = [v for module in _consumer_modules() for v in _import_violations(module)]
    assert violations == []


def test_consumer_owns_its_adapter() -> None:
    for module in _consumer_modules():
        tree = ast.parse(module.read_text(encoding="utf-8"), filename=str(module))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and not node.level:
                assert not (node.module or "").startswith("evidencebound.adapters"), module.name
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith("evidencebound.adapters"), module.name
            if isinstance(node, ast.Name):
                assert node.id not in {"run_guarded", "GuardedRun"}, module.name
    assert (CONSUMER_PKG / "adapter.py").is_file()


@pytest.mark.parametrize(
    "snippet",
    [
        "from evidencebound.recovery import plan_recovery\n",
        "from evidencebound.providers.sqlite import SQLiteCrashPoint\n",
        "from evidencebound.adapters.plain import run_guarded\n",
        "import evidencebound.verification\n",
        "from evidencebound import *\n",
        "from evidencebound import _private\n",
        "x = store._connection\n",
    ],
)
def test_import_guard_rejects_non_public_usage(tmp_path: Path, snippet: str) -> None:
    probe = tmp_path / "probe.py"
    probe.write_text(snippet, encoding="utf-8")
    assert _import_violations(probe), snippet


def _run_consumer(tmp_path: Path, *extra: str) -> subprocess.CompletedProcess[str]:
    workdir = tmp_path / "outside"
    workdir.mkdir()
    assert REPO not in workdir.resolve().parents
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    # Part 1: source checkouts on the path. Part 2 (T2) replaces this with a
    # wheel installed into a fresh venv and an empty PYTHONPATH.
    env["PYTHONPATH"] = os.pathsep.join([str(CONSUMER_SRC), str(REPO / "src")])
    return subprocess.run(
        [sys.executable, "-B", "-m", f"{PACKAGE}.scenario", *extra],
        cwd=workdir,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def test_scenario_passes_as_subprocess_outside_repo(tmp_path: Path) -> None:
    db = tmp_path / "consumer.sqlite3"
    proc = _run_consumer(tmp_path, "--db", str(db))
    assert proc.returncode == 0, proc.stdout + proc.stderr
    lines = proc.stdout.strip().splitlines()
    assert lines[-1] == "EXTERNAL_CONSUMER_SCENARIO_PASS"
    summary = json.loads(lines[-2])
    assert summary == EXPECTED_SUMMARY
    assert db.is_file()


def test_scenario_default_temp_db(tmp_path: Path) -> None:
    proc = _run_consumer(tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert proc.stdout.strip().splitlines()[-1] == "EXTERNAL_CONSUMER_SCENARIO_PASS"


def _load_wheel_runner() -> types.ModuleType:
    path = REPO / "tools" / "run_external_consumer.py"
    spec = importlib.util.spec_from_file_location("run_external_consumer", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_wheel_runner_refuses_workspace_inside_repo() -> None:
    runner = _load_wheel_runner()
    with pytest.raises(runner.RunnerError, match="outside the repository"):
        runner.run(REPO / "build" / "never-created")
    assert not (REPO / "build" / "never-created").exists()


def test_wheel_runner_expects_same_summary_as_contract() -> None:
    runner = _load_wheel_runner()
    assert runner.EXPECTED_SUMMARY == EXPECTED_SUMMARY
    assert runner.PASS_MARKER == "EXTERNAL_CONSUMER_PASS"
