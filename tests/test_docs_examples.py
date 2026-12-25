"""Executable documentation: run the Python code blocks in README.md, docs/INTEGRATION.md,
docs/PERSISTENCE.md and docs/SIGNED_RECEIPTS.md.

Every ```python block in those files must be registered below. A block that is
self-contained runs as written. A block that is a fragment (it uses names it does not
define, such as ``checkpoint`` or ``session``) runs as written against a namespace that
supplies only those names, built through the public API. The surrounding prose claims
about each block are then checked against the resulting state.

Also checked: every public API name that the prose of these documents points users
to resolves to a real object in the installed package.
"""

from __future__ import annotations

import ast
import builtins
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
from evidencebound.adapters.google_adk import AdkCallbackAdapter

ROOT = Path(__file__).resolve().parents[1]
README = ROOT / "README.md"
INTEGRATION = ROOT / "docs" / "INTEGRATION.md"
PERSISTENCE = ROOT / "docs" / "PERSISTENCE.md"
SIGNED_RECEIPTS = ROOT / "docs" / "SIGNED_RECEIPTS.md"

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
EXPECTED_BLOCKS = {README: 2, INTEGRATION: 2, PERSISTENCE: 3, SIGNED_RECEIPTS: 2}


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


# --- docs/INTEGRATION.md block 1: both ADK callbacks registered ---------------------------


def test_integration_callbacks_block_resets_an_earlier_allow() -> None:
    # The real-ADK check is compat/google_adk_v2_7.py::before_agent_reset_closes_a1.
    adapter = AdkCallbackAdapter(
        evidencebound=EvidenceBound(policy=PolicyBinding("p", "1")),
        evidence_factory=lambda _ctx: [],
        output_factory=lambda _ctx: {},
        agent_name="agent",
    )
    ns = run_block(INTEGRATION, 1, {"__name__": "__docs__", "adapter": adapter})
    callbacks = ns["agent_callbacks"]
    assert callbacks["after_agent_callback"] == adapter.after_agent
    session = _Session(_allow_state())
    assert _gated_side_effect(session.state) is True
    callbacks["before_agent_callback"](callback_context=session)
    assert _gated_side_effect(session.state) is False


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
    (PERSISTENCE, "PersistenceStore"),
    (PERSISTENCE, "evidencebound.providers.sqlite.SQLiteStore"),
    (PERSISTENCE, "verify_verification_receipt"),
    (PERSISTENCE, "DependencyGraph"),
    (PERSISTENCE, "SQLiteReplayGuard"),
    (PERSISTENCE, "ReplayConflict"),
    (PERSISTENCE, "UnsupportedPersistenceSchema"),
    (SIGNED_RECEIPTS, "ProofReceipt"),
    (SIGNED_RECEIPTS, "ReceiptSigner"),
    (SIGNED_RECEIPTS, "ReceiptVerifier"),
    (SIGNED_RECEIPTS, "SignatureCheck"),
    (SIGNED_RECEIPTS, "verify_signed_receipt"),
]

# Prose tokens written without their owner (`load_graph()`, `ACTIVE`), with the qualified
# object each one refers to. The token must appear in backticks in the document.
_STORE = "evidencebound.providers.sqlite.SQLiteStore"
_SRV = "evidencebound.SignedReceiptVerification"
_SRS = "evidencebound.SignedReceiptStatus"

DOCUMENTED_MEMBERS: list[tuple[Path, str, str]] = [
    (PERSISTENCE, "SQLiteStore.load_verification()", f"{_STORE}.load_verification"),
    (PERSISTENCE, "load_checkpoint()", f"{_STORE}.load_checkpoint"),
    (PERSISTENCE, "commit_bundle()", f"{_STORE}.commit_bundle"),
    (PERSISTENCE, "load_graph()", f"{_STORE}.load_graph"),
    (PERSISTENCE, "load_recovery_state()", f"{_STORE}.load_recovery_state"),
    (PERSISTENCE, "verify_verification_receipt()", "evidencebound.verify_verification_receipt"),
    (PERSISTENCE, "ALREADY_APPLIED", "evidencebound.ReplayStatus.ALREADY_APPLIED"),
    (PERSISTENCE, "run_conformance(make_harness)", "persistence_conformance.run_conformance"),
    (PERSISTENCE, 'SQLiteStore(":memory:")', _STORE),
    (SIGNED_RECEIPTS, "verify_signed_receipt()", "evidencebound.verify_signed_receipt"),
    (SIGNED_RECEIPTS, "ACTIVE", "evidencebound.KeyState.ACTIVE"),
    (SIGNED_RECEIPTS, "RETIRED", "evidencebound.KeyState.RETIRED"),
    (SIGNED_RECEIPTS, "REVOKED", "evidencebound.KeyState.REVOKED"),
    (SIGNED_RECEIPTS, "UNKNOWN", "evidencebound.KeyState.UNKNOWN"),
    (
        SIGNED_RECEIPTS,
        "UNSUPPORTED_ALGORITHM",
        "evidencebound.SignatureCheckStatus.UNSUPPORTED_ALGORITHM",
    ),
    (SIGNED_RECEIPTS, "PROVIDER_ERROR", f"{_SRS}.PROVIDER_ERROR"),
    (SIGNED_RECEIPTS, "INVALID_BINDING", f"{_SRS}.INVALID_BINDING"),
    (SIGNED_RECEIPTS, "status=UNSIGNED", f"{_SRS}.UNSIGNED"),
    (SIGNED_RECEIPTS, "binding_valid=True", f"{_SRV}.binding_valid"),
    (SIGNED_RECEIPTS, "verified=False", f"{_SRV}.verified"),
    (SIGNED_RECEIPTS, "signature_valid=False", f"{_SRV}.signature_valid"),
]


def _resolve_qualified(name: str) -> object:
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
    ("path", "written", "qualified"),
    DOCUMENTED_MEMBERS,
    ids=[f"{p.name}:{w}" for p, w, _ in DOCUMENTED_MEMBERS],
)
def test_documented_member_resolves(path: Path, written: str, qualified: str) -> None:
    assert f"`{written}`" in path.read_text(encoding="utf-8"), f"{written} not in {path.name}"
    assert _resolve_qualified(qualified) is not None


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


def _free_names(source: str) -> set[str]:
    tree = ast.parse(source)
    bound: set[str] = set()
    loaded: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            (bound if isinstance(node.ctx, ast.Store) else loaded).add(node.id)
        elif isinstance(node, ast.alias):
            bound.add(node.asname or node.name.split(".")[0])
        elif isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            bound.add(node.name)
        elif isinstance(node, ast.arg):
            bound.add(node.arg)
    return loaded - bound - set(dir(builtins))


def test_free_name_helper_reports_only_undefined_names() -> None:
    sample = "import os\ndef f(a):\n    return a + b + len(os.sep)\nclass C: pass\nC(); x = y\n"
    assert _free_names(sample) == {"b", "y"}


# --- docs/PERSISTENCE.md block 0: restart and recovery -----------------------------------


def _two_step_workflow() -> tuple[EvidenceBound, Any, Any]:
    eb = EvidenceBound(policy=PolicyBinding("docs-policy", "1"))
    parent = eb.checkpoint(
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
    child = eb.checkpoint(
        agent="writer",
        evidence=[
            EvidenceRecord(
                evidence_id="draft-1",
                payload={"draft": "uses paper-1"},
                provenance=ProvenanceRecord("draft", "internal:draft-1"),
            )
        ],
        output={"report": "final"},
        depends_on=[parent.checkpoint_id],
    )
    return eb, parent, child


def test_persistence_restart_block_needs_only_documented_inputs() -> None:
    assert _free_names(python_blocks(PERSISTENCE)[0]) == {
        "checkpoint",
        "verification",
        "invalidations",
        "consequential_checkpoint_ids",
    }


def test_persistence_restart_block_reconstructs_and_plans_like_in_memory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from evidencebound import InvalidationReason, plan_recovery
    from evidencebound.providers.sqlite import SQLiteStore

    monkeypatch.chdir(tmp_path)
    eb, parent, child = _two_step_workflow()
    parent_result = eb.verify(parent)
    child_result = eb.verify(child)
    assert parent_result.action is ActionDecision.ALLOW
    assert child_result.action is ActionDecision.ALLOW
    # An earlier process persisted the parent; the documented block commits the child.
    with SQLiteStore("agent-state.sqlite3") as store:
        store.commit_bundle(parent, parent_result)

    invalidations = {parent.checkpoint_id: InvalidationReason.EVIDENCE_CHANGED}
    consequential = {child.checkpoint_id}
    ns = run_block(
        PERSISTENCE,
        0,
        {
            "__name__": "__docs__",
            "checkpoint": child,
            "verification": child_result,
            "invalidations": invalidations,
            "consequential_checkpoint_ids": consequential,
        },
    )

    graph = ns["graph"]
    verification_by_id = ns["verification_by_id"]
    assert graph.topological_order() == (parent.checkpoint_id, child.checkpoint_id)
    assert {k: v.to_dict() for k, v in verification_by_id.items()} == {
        parent.checkpoint_id: parent_result.to_dict(),
        child.checkpoint_id: child_result.to_dict(),
    }
    expected = plan_recovery(
        eb.graph(),
        invalidations,
        verification={parent.checkpoint_id: parent_result, child.checkpoint_id: child_result},
        consequential=consequential,
    )
    assert ns["plan"].to_dict() == expected.to_dict()
    # The invalidated parent's consequential descendant is not reusable after restart.
    assert child.checkpoint_id not in ns["plan"].reusable
    assert parent.checkpoint_id in ns["plan"].recompute


def test_persistence_restart_block_reuses_only_through_the_reloaded_verification(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # T21: a scratch doc mutant that passed ``verification={}`` to plan_recovery survived,
    # because with the parent invalidated nothing is reusable either way. With no
    # invalidation, reuse depends on the reloaded verification results, so the block
    # must feed them to plan_recovery for both checkpoints to be reusable.
    from evidencebound import plan_recovery
    from evidencebound.providers.sqlite import SQLiteStore

    monkeypatch.chdir(tmp_path)
    eb, parent, child = _two_step_workflow()
    parent_result = eb.verify(parent)
    child_result = eb.verify(child)
    with SQLiteStore("agent-state.sqlite3") as store:
        store.commit_bundle(parent, parent_result)

    consequential = {child.checkpoint_id}
    ns = run_block(
        PERSISTENCE,
        0,
        {
            "__name__": "__docs__",
            "checkpoint": child,
            "verification": child_result,
            "invalidations": {},
            "consequential_checkpoint_ids": consequential,
        },
    )
    plan = ns["plan"]
    assert set(plan.reusable) == {parent.checkpoint_id, child.checkpoint_id}
    assert not plan.requires_verification and not plan.recompute
    # Without the reloaded results the same graph would not be reusable.
    unverified = plan_recovery(ns["graph"], {}, verification={}, consequential=consequential)
    assert not unverified.reusable


# --- docs/PERSISTENCE.md block 1: replay after restart -----------------------------------


def test_persistence_replay_block_runs_as_written_and_holds_after_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from evidencebound import ReplayConflict, ReplayStatus
    from evidencebound.providers.sqlite import SQLiteReplayGuard, SQLiteStore

    monkeypatch.chdir(tmp_path)
    source = python_blocks(PERSISTENCE)[1]
    assert _free_names(source) == set()
    ns = run_block(PERSISTENCE, 1, {"__name__": "__docs__"})
    assert ns["store"].__class__ is SQLiteStore

    # "After restart: same operation ID + same payload → ALREADY_APPLIED"
    with SQLiteStore("agent-state.sqlite3") as store:
        guard = SQLiteReplayGuard(store)
        assert guard.apply("operation-42", {"request": "payload"}) is ReplayStatus.ALREADY_APPLIED
    # "same operation ID + different payload → ReplayConflict"
    with SQLiteStore("agent-state.sqlite3") as store:
        guard = SQLiteReplayGuard(store)
        with pytest.raises(ReplayConflict):
            guard.apply("operation-42", {"request": "other"})


def test_persistence_replay_block_first_apply_is_applied(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from evidencebound import ReplayStatus

    monkeypatch.chdir(tmp_path)
    source = python_blocks(PERSISTENCE)[1]
    last = source.rstrip().splitlines()[-1]
    assert last.strip() == 'guard.apply("operation-42", {"request": "payload"})'
    instrumented = source.replace(last, last.replace("guard.apply", "status = guard.apply"))
    ns: dict[str, Any] = {"__name__": "__docs__"}
    exec(compile(instrumented, "docs/PERSISTENCE.md#python-block-1", "exec"), ns)  # noqa: S102
    assert ns["status"] is ReplayStatus.APPLIED


# --- docs/PERSISTENCE.md block 2: third-party conformance harness ------------------------


def test_persistence_harness_block_needs_only_the_provider_class() -> None:
    assert _free_names(python_blocks(PERSISTENCE)[2]) == {"MyStore"}


def test_persistence_harness_block_runs_the_suite_against_sqlite(tmp_path: Path) -> None:
    from persistence_conformance import applicable_checks

    from evidencebound.providers.sqlite import SQLiteStore

    ns = run_block(PERSISTENCE, 2, {"__name__": "__docs__", "MyStore": SQLiteStore})
    test_fn = ns["test_my_store_conforms"]
    marks = [m for m in getattr(test_fn, "pytestmark", []) if m.name == "parametrize"]
    assert len(marks) == 1
    names = list(marks[0].args[1])
    assert names == applicable_checks(durable=True)
    assert ns["MyHarness"].durable is True
    for index, name in enumerate(names):
        case = tmp_path / f"case-{index}"
        case.mkdir()
        test_fn(name, case)


def test_persistence_harness_block_detects_a_broken_store(tmp_path: Path) -> None:
    from evidencebound.providers.sqlite import SQLiteStore

    class ForgetfulStore(SQLiteStore):
        """Loses every committed bundle: a durable-provider defect the suite must catch."""

        def __init__(self, path: Path) -> None:
            super().__init__(":memory:")

    ns = run_block(PERSISTENCE, 2, {"__name__": "__docs__", "MyStore": ForgetfulStore})
    with pytest.raises(AssertionError):
        ns["test_my_store_conforms"]("restart_preserves_recovery_state", tmp_path)


def test_persistence_run_conformance_prose_holds(tmp_path: Path) -> None:
    # "Without pytest, run_conformance(make_harness) returns {check name: failure message}.
    # An empty dict means every applicable check passed."
    from persistence_conformance import run_conformance

    from evidencebound.providers.sqlite import SQLiteStore

    ns = run_block(PERSISTENCE, 2, {"__name__": "__docs__", "MyStore": SQLiteStore})
    counter = iter(range(1000))

    def make_harness() -> Any:
        case = tmp_path / f"h-{next(counter)}"
        case.mkdir()
        return ns["MyHarness"](case)

    assert run_conformance(make_harness) == {}


# --- docs/SIGNED_RECEIPTS.md block 0: core contract imports ------------------------------


def test_signed_receipts_contract_block_runs_as_written() -> None:
    ns = run_block(SIGNED_RECEIPTS, 0, {"__name__": "__docs__"})
    for name in (
        "KeyState",
        "ReceiptSigner",
        "ReceiptVerifier",
        "SignatureCheck",
        "SignatureCheckStatus",
        "sign_receipt",
        "verify_signed_receipt",
    ):
        assert ns[name] is getattr(evidencebound, name)
        assert name in evidencebound.__all__


def test_signed_receipts_documented_signer_members_exist() -> None:
    # "A signer exposes: algorithm, key_id, key_state, sign(message: bytes) -> bytes"
    from evidencebound import ReceiptSigner, ReceiptVerifier

    assert {"algorithm", "key_id", "key_state"} <= set(ReceiptSigner.__annotations__)
    assert callable(ReceiptSigner.sign)
    # "A verifier accepts algorithm, key ID, exact message bytes and detached signature"
    import inspect

    params = inspect.signature(ReceiptVerifier.verify).parameters
    assert [p for p in params if p != "self"] == ["algorithm", "key_id", "message", "signature"]


# --- docs/SIGNED_RECEIPTS.md block 1: Ed25519 example ------------------------------------


def test_signed_receipts_ed25519_block_needs_only_two_documented_names() -> None:
    assert _free_names(python_blocks(SIGNED_RECEIPTS)[1]) == {
        "verification_result",
        "checkpoint",
    }


def test_signed_receipts_ed25519_block_runs_and_verifies() -> None:
    from evidencebound import SignedProofReceipt, SignedReceiptStatus

    base = _persistence_fragment_namespace()
    ns = run_block(
        SIGNED_RECEIPTS,
        1,
        {
            "__name__": "__docs__",
            "checkpoint": base["checkpoint"],
            "verification_result": base["verification_result"],
        },
    )
    signed = ns["signed"]
    checked = ns["checked"]
    assert isinstance(signed, SignedProofReceipt)
    assert signed.receipt == base["verification_result"].receipt
    assert signed.key_id == "issuer-2026-08"
    assert checked.verified is True
    assert checked.status is SignedReceiptStatus.VERIFIED
    assert checked.signature_valid and checked.binding_valid


def test_signed_receipts_ed25519_block_passes_the_verification_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # T21: a scratch doc mutant that dropped ``verification_result=`` from the
    # verify_signed_receipt call survived, because the call still reports VERIFIED.
    # Per finding S2, the signed decision is only authenticated when the caller
    # passes the result, so the documented example must pass it.
    real = evidencebound.verify_signed_receipt
    calls: list[dict[str, Any]] = []

    def spy(*args: Any, **kwargs: Any) -> Any:
        calls.append(kwargs)
        return real(*args, **kwargs)

    monkeypatch.setattr(evidencebound, "verify_signed_receipt", spy)
    base = _persistence_fragment_namespace()
    run_block(
        SIGNED_RECEIPTS,
        1,
        {
            "__name__": "__docs__",
            "checkpoint": base["checkpoint"],
            "verification_result": base["verification_result"],
        },
    )
    assert len(calls) == 1
    assert calls[0].get("verification_result") is base["verification_result"]


def _signed_example() -> dict[str, Any]:
    base = _persistence_fragment_namespace()
    return run_block(
        SIGNED_RECEIPTS,
        1,
        {
            "__name__": "__docs__",
            "checkpoint": base["checkpoint"],
            "verification_result": base["verification_result"],
        },
    )


def test_signed_receipts_prose_changed_checkpoint_is_invalid_binding() -> None:
    # "Changing the checkpoint while leaving a signed receipt untouched ... INVALID_BINDING
    # and verified=False."
    from evidencebound import SignedReceiptStatus, verify_signed_receipt

    ns = _signed_example()
    other = EvidenceBound(policy=PolicyBinding("docs-policy", "1")).checkpoint(
        agent="researcher",
        evidence=[
            EvidenceRecord(
                evidence_id="paper-1",
                payload={"claim": "changed"},
                provenance=ProvenanceRecord("paper", "doi:10.0000/example"),
            )
        ],
        output={"summary": "supported"},
    )
    result = verify_signed_receipt(ns["signed"], other, ns["verifier"])
    assert result.status is SignedReceiptStatus.INVALID_BINDING
    assert result.verified is False


def test_signed_receipts_prose_changed_key_id_invalidates_signature() -> None:
    # "Changing algorithm, key ID, receipt digest ... invalidates the original signature."
    from dataclasses import replace

    from evidencebound import SignedReceiptStatus, verify_signed_receipt
    from evidencebound.providers.ed25519 import Ed25519VerificationKey

    ns = _signed_example()
    # Register the same public key under a second ID so only the signed key_id differs.
    key = ns["private_key"].public_key()
    verifier = ns["Ed25519Verifier"](
        {
            "issuer-2026-08": Ed25519VerificationKey(key, ns["KeyState"].ACTIVE),
            "issuer-other": Ed25519VerificationKey(key, ns["KeyState"].ACTIVE),
        }
    )
    moved = replace(ns["signed"], key_id="issuer-other")
    result = verify_signed_receipt(moved, ns["checkpoint"], verifier)
    assert result.status is SignedReceiptStatus.INVALID_SIGNATURE
    assert result.verified is False


@pytest.mark.parametrize(
    ("state", "verified", "status"),
    [
        ("ACTIVE", True, "VERIFIED"),
        ("RETIRED", True, "VERIFIED_RETIRED_KEY"),
        ("REVOKED", False, "REVOKED_KEY"),
        ("UNKNOWN", False, "UNKNOWN_KEY"),
    ],
)
def test_signed_receipts_key_lifecycle_table_verification_column(
    state: str, verified: bool, status: str
) -> None:
    from evidencebound import KeyState, verify_signed_receipt
    from evidencebound.providers.ed25519 import Ed25519VerificationKey, Ed25519Verifier

    ns = _signed_example()
    verifier = Ed25519Verifier(
        {"issuer-2026-08": Ed25519VerificationKey(ns["private_key"].public_key(), KeyState(state))}
    )
    result = verify_signed_receipt(
        ns["signed"],
        ns["checkpoint"],
        verifier,
        verification_result=ns["verification_result"],
    )
    assert result.verified is verified
    assert result.status.value == status


@pytest.mark.parametrize("state", ["RETIRED", "REVOKED", "UNKNOWN"])
def test_signed_receipts_key_lifecycle_table_signing_column(state: str) -> None:
    # "New signing: rejected" for every non-ACTIVE state.
    from evidencebound import KeyState, sign_receipt
    from evidencebound.providers.ed25519 import Ed25519Signer

    ns = _signed_example()
    signer = Ed25519Signer(ns["private_key"], key_id="issuer-2026-08", key_state=KeyState(state))
    with pytest.raises(ValueError):
        sign_receipt(ns["verification_result"].receipt, signer)


def test_signed_receipts_legacy_migration_prose_holds() -> None:
    # "Passing a legacy receipt to verify_signed_receipt() returns binding_valid=True,
    # status=UNSIGNED, verified=False, signature_valid=False."
    from evidencebound import SignedReceiptStatus, verify_signed_receipt

    ns = _signed_example()
    result = verify_signed_receipt(
        ns["verification_result"].receipt, ns["checkpoint"], ns["verifier"]
    )
    assert result.binding_valid is True
    assert result.status is SignedReceiptStatus.UNSIGNED
    assert result.verified is False
    assert result.signature_valid is False


def test_signed_receipts_install_extra_exists() -> None:
    # "python -m pip install '.[crypto]'" installs `cryptography`.
    try:
        import tomllib  # Python 3.11+
    except ModuleNotFoundError:  # Python 3.10: check the installed metadata instead
        from importlib.metadata import requires

        reqs = [r.replace(" ", "") for r in (requires("evidencebound-core") or [])]
        crypto_reqs = [r for r in reqs if r.startswith("cryptography")]
        assert any('extra=="crypto"' in r for r in crypto_reqs)
        assert all("extra==" in r for r in crypto_reqs)
        return

    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    crypto = project["optional-dependencies"]["crypto"]
    assert any(req.startswith("cryptography") for req in crypto)
    assert not any(req.startswith("cryptography") for req in project.get("dependencies", []))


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


@pytest.mark.parametrize(
    ("path", "rel"),
    [
        (PERSISTENCE, "conformance/persistence-v1/"),
        (PERSISTENCE, "tests/test_persistence_schema_v1.py"),
        (PERSISTENCE, "tests/persistence_conformance.py"),
        (PERSISTENCE, "tests/test_persistence_conformance.py"),
        (PERSISTENCE, "tests/test_persistence_faults.py"),
        (PERSISTENCE, "THREAT_MODEL.md"),
        (PERSISTENCE, "SPEC.md"),
        (PERSISTENCE, "docs/SIGNED_RECEIPTS.md"),
        (SIGNED_RECEIPTS, "THREAT_MODEL.md"),
        (SIGNED_RECEIPTS, "SPEC.md"),
    ],
    ids=lambda v: v.name if isinstance(v, Path) else v,
)
def test_persistence_and_signing_docs_reference_existing_paths(path: Path, rel: str) -> None:
    assert f"`{rel}`" in path.read_text(encoding="utf-8")
    assert (ROOT / rel).exists(), f"{path.name} refers to missing {rel}"
