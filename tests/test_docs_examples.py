"""Executable documentation: run the Python code blocks in README.md and docs/INTEGRATION.md.

Every ```python block in those two files must be registered below. A block that is
self-contained runs as written. A block that is a fragment (it uses names it does not
define, such as ``checkpoint`` or ``session``) runs as written against a namespace that
supplies only those names, built through the public API. The surrounding prose claims
about each block are then checked against the resulting state.

Also checked: every public API name that the prose of these two documents points users
to resolves to a real object in the installed package.
"""

from __future__ import annotations

import ast
import importlib
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

import evidencebound
from evidencebound import (
    ActionDecision,
    EvidenceBound,
    EvidenceRecord,
    PolicyBinding,
    ProvenanceRecord,
    verify_receipt,
)

ROOT = Path(__file__).resolve().parents[1]
README = ROOT / "README.md"
INTEGRATION = ROOT / "docs" / "INTEGRATION.md"

_FENCE = re.compile(r"^```python[ \t]*\n(.*?)^```[ \t]*$", re.MULTILINE | re.DOTALL)


def python_blocks(path: Path) -> list[str]:
    return _FENCE.findall(path.read_text(encoding="utf-8"))


def run_block(path: Path, index: int, namespace: dict[str, Any]) -> dict[str, Any]:
    source = python_blocks(path)[index]
    label = f"{path.relative_to(ROOT).as_posix()}#python-block-{index}"
    exec(compile(source, label, "exec"), namespace)  # noqa: S102 - running our own docs
    return namespace


# --- registry --------------------------------------------------------------------------

# Number of ```python blocks per document. A new block must be added here and given a
# test below, so documentation code cannot silently go unexecuted.
EXPECTED_BLOCKS = {README: 2, INTEGRATION: 1}


@pytest.mark.parametrize("path", sorted(EXPECTED_BLOCKS), ids=lambda p: p.name)
def test_every_python_block_is_registered(path: Path) -> None:
    assert len(python_blocks(path)) == EXPECTED_BLOCKS[path]


@pytest.mark.parametrize("path", sorted(EXPECTED_BLOCKS), ids=lambda p: p.name)
def test_every_python_block_compiles(path: Path) -> None:
    for index, source in enumerate(python_blocks(path)):
        compile(source, f"{path.name}#python-block-{index}", "exec")


def test_fence_extractor_finds_python_blocks_only() -> None:
    sample = "```bash\nls\n```\n```python\nx = 1\n```\n```mermaid\ngraph TD\n```\n"
    assert _FENCE.findall(sample) == ["x = 1\n"]


# --- README.md block 0: 5-minute quickstart -----------------------------------------------


def test_readme_quickstart_runs_as_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    ns = run_block(README, 0, {"__name__": "__docs__"})
    out = capsys.readouterr().out

    research = ns["research"]
    decision = ns["decision"]
    plan = ns["plan"]

    # "print(decision.action)  # ALLOW for this complete/current snapshot"
    assert decision.action is ActionDecision.ALLOW
    assert out.splitlines()[0] == str(decision.action)

    # "print(decision.receipt)  # tamper-evident binding receipt"
    assert decision.receipt is not None
    assert verify_receipt(decision.receipt, research)

    # Single-node graph: invalidating it puts it in the recompute set and nothing else.
    assert plan.recompute == (research.checkpoint_id,)
    assert plan.reusable == ()
    assert plan.requires_verification == ()
    assert out.splitlines()[-3:] == ["()", "()", repr(plan.recompute)]

    # The quickstart writes no files.
    assert list(tmp_path.iterdir()) == []


# --- README.md block 1: durable persistence and restart --------------------------------


def _persistence_fragment_namespace() -> dict[str, Any]:
    """Names the README persistence fragment uses but does not define."""
    eb = EvidenceBound(policy=PolicyBinding("docs-policy", "1"))
    checkpoint = eb.checkpoint(
        agent="researcher",
        evidence=[
            EvidenceRecord(
                evidence_id="paper-1",
                payload={"claim": "observed"},
                provenance=ProvenanceRecord("paper", "doi:10.0000/example"),
            )
        ],
        output={"summary": "supported"},
    )
    return {
        "__name__": "__docs__",
        "checkpoint": checkpoint,
        "verification_result": eb.verify(checkpoint),
    }


def test_readme_persistence_fragment_runs_and_survives_reopen(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    ns = run_block(README, 1, _persistence_fragment_namespace())

    checkpoint = ns["checkpoint"]
    original = ns["verification_result"]
    graph = ns["graph"]
    verification_by_id = ns["verification_by_id"]

    assert (tmp_path / "agent-state.sqlite3").is_file()
    assert graph.topological_order() == (checkpoint.checkpoint_id,)
    reloaded = verification_by_id[checkpoint.checkpoint_id]
    assert reloaded.action is ActionDecision.ALLOW
    assert reloaded.to_dict() == original.to_dict()


def test_readme_persistence_fragment_needs_only_the_two_documented_names() -> None:
    tree = ast.parse(python_blocks(README)[1])
    bound: set[str] = set()
    loaded: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            (bound if isinstance(node.ctx, ast.Store) else loaded).add(node.id)
        elif isinstance(node, ast.alias):
            bound.add(node.asname or node.name.split(".")[0])
    assert loaded - bound == {"checkpoint", "verification_result"}


# --- docs/INTEGRATION.md block 0: ADK consequential-action gate ---------------------------


class _Session:
    def __init__(self, state: object) -> None:
        self.state = state


def _allow_state() -> dict[str, object]:
    ns = _persistence_fragment_namespace()
    result = ns["verification_result"]
    assert result.action is ActionDecision.ALLOW
    return {"evidencebound.verification": result.to_dict()}


def _gated_side_effect(state: object) -> bool:
    """Run the INTEGRATION.md block with its ``...`` body replaced by a recorded flag.

    The block is executed as written; the documented contract is that its ``if`` body
    (the fail-closed branch) runs exactly when the consequential action must not happen.
    """
    source = python_blocks(INTEGRATION)[0]
    assert source.rstrip().endswith("...")
    instrumented = source.rstrip()[: -len("...")] + "blocked.append(True)\n"
    blocked: list[bool] = []
    ns: dict[str, Any] = {"__name__": "__docs__", "session": _Session(state), "blocked": blocked}
    exec(compile(instrumented, "docs/INTEGRATION.md#python-block-0", "exec"), ns)  # noqa: S102
    return not blocked


def test_integration_gate_block_runs_as_written() -> None:
    ns: dict[str, Any] = {"__name__": "__docs__", "session": _Session({})}
    run_block(INTEGRATION, 0, ns)
    assert callable(ns["adk_consequential_action_allowed"])


def test_integration_gate_allows_only_explicit_serialized_allow() -> None:
    assert _gated_side_effect(_allow_state()) is True


def _with_action(action: object) -> dict[str, object]:
    state = _allow_state()
    payload = dict(state["evidencebound.verification"])  # type: ignore[call-overload]
    payload["action"] = action
    return {"evidencebound.verification": payload}


_BLOCKED_STATES: dict[str, Callable[[], object]] = {
    "missing-key": dict,
    "state-not-mapping": lambda: "ALLOW",
    "state-none": lambda: None,
    "result-not-mapping": lambda: {"evidencebound.verification": "ALLOW"},
    "result-without-action": lambda: {"evidencebound.verification": {}},
    "review-required": lambda: _with_action(ActionDecision.REVIEW_REQUIRED.value),
    "block": lambda: _with_action(ActionDecision.BLOCK.value),
    "lowercase-allow": lambda: _with_action("allow"),
    "enum-not-serialized": lambda: _with_action(ActionDecision.BLOCK),
}


@pytest.mark.parametrize("name", sorted(_BLOCKED_STATES))
def test_integration_gate_fails_closed(name: str) -> None:
    # "Missing, malformed, REVIEW_REQUIRED, or BLOCK state returns False."
    assert _gated_side_effect(_BLOCKED_STATES[name]()) is False


# --- public names the prose points to --------------------------------------------------

# (document, dotted name as written in the prose). The test checks that the name really
# appears in that document, so the list cannot drift from the docs unnoticed.
DOCUMENTED_NAMES: list[tuple[Path, str]] = [
    (README, "verify_receipt"),
    (README, "verify_verification_receipt"),
    (README, "ReceiptSigner"),
    (README, "ReceiptVerifier"),
    (README, "SignedProofReceipt"),
    (README, "sign_receipt"),
    (README, "verify_signed_receipt"),
    (README, "evidencebound.providers.ed25519"),
    (README, "PersistenceStore"),
    (README, "evidencebound.providers.sqlite.SQLiteStore"),
    (README, "SQLiteReplayGuard"),
    (README, "DependencyGraph"),
    (README, "plan_recovery"),
    (README, "ReplayGuard"),
    (README, "evidencebound.adapters.run_guarded"),
    (README, "evidencebound.adapters.google_adk.AdkCallbackAdapter"),
    (README, "adk_consequential_action_allowed"),
    (INTEGRATION, "run_guarded"),
    (INTEGRATION, "AdkCallbackAdapter"),
    (INTEGRATION, "PersistenceStore"),
    (INTEGRATION, "evidencebound.providers.sqlite.SQLiteStore"),
    (INTEGRATION, "evidencebound.__all__"),
]

# Short names that live outside the top-level package, mapped to their module.
_HOME = {
    "SQLiteReplayGuard": "evidencebound.providers.sqlite",
    "run_guarded": "evidencebound.adapters",
    "AdkCallbackAdapter": "evidencebound.adapters.google_adk",
    "adk_consequential_action_allowed": "evidencebound.adapters.google_adk",
}


def _resolve(name: str) -> object:
    if not name.startswith("evidencebound"):
        module = importlib.import_module(_HOME.get(name, "evidencebound"))
        if module is evidencebound:
            assert name in evidencebound.__all__, f"{name} is documented but not exported"
        return getattr(module, name)
    parts = name.split(".")
    for split in range(len(parts), 0, -1):
        try:
            obj: object = importlib.import_module(".".join(parts[:split]))
        except ModuleNotFoundError:
            continue
        for attr in parts[split:]:
            obj = getattr(obj, attr)
        return obj
    raise AssertionError(f"cannot resolve {name}")


@pytest.mark.parametrize(
    ("path", "name"),
    DOCUMENTED_NAMES,
    ids=[f"{p.name}:{n}" for p, n in DOCUMENTED_NAMES],
)
def test_documented_name_resolves(path: Path, name: str) -> None:
    assert f"`{name}" in path.read_text(encoding="utf-8"), f"{name} no longer in {path.name}"
    assert _resolve(name) is not None


def test_readme_verify_commands_reference_existing_paths() -> None:
    text = README.read_text(encoding="utf-8")
    for rel in (
        "examples/golden_acceptance.py",
        "benchmarks/selective_recovery.py",
        "tools/run_external_consumer.py",
        "src/evidencebound",
        "docs/SIGNED_RECEIPTS.md",
        "docs/PERSISTENCE.md",
        "docs/INTEGRATION.md",
        "SPEC.md",
        "RELEASE_READINESS.md",
        ".github/workflows/ci.yml",
    ):
        assert rel in text
        assert (ROOT / rel).exists(), f"README refers to missing {rel}"
