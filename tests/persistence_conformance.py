"""Provider-neutral conformance checks for ``evidencebound.PersistenceStore``.

Every check talks to a store only through the ``PersistenceStore`` protocol and
the public ``evidencebound`` API. Nothing here reads provider tables, files or
private attributes, so a third-party provider can run the same checks.

A provider supplies a *harness* (see ``StoreHarness``): an object that opens
its one logical store, closes it, and says whether state survives a
close/reopen (``durable``). Checks marked ``durable_only`` are generated only
for durable harnesses; they are never skipped at run time.

Usage from pytest::

    from persistence_conformance import CHECKS, applicable_checks

    @pytest.mark.parametrize("name", applicable_checks(durable=True))
    def test_my_store_conforms(name, tmp_path):
        CHECKS[name].run(MyHarness(tmp_path))

Usage without pytest: ``run_conformance(make_harness)`` returns
``{check name: failure message}`` (empty when the provider conforms).

What this suite does NOT cover: corruption of stored bytes (provider-specific;
see ``tests/test_persistence_faults.py`` for SQLite), crash injection inside a
transaction, concurrency, and multi-process access.
"""

from __future__ import annotations

import traceback
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from typing import Any, Protocol

from evidencebound import (
    ActionDecision,
    CanonicalizationError,
    Checkpoint,
    DependencyGraph,
    EvidenceRecord,
    InvalidationReason,
    PersistenceError,
    PersistenceIntegrityError,
    PersistenceStore,
    PolicyBinding,
    ProvenanceRecord,
    ReplayConflict,
    ReplayStatus,
    UnsupportedPersistenceSchema,
    VerificationResult,
    plan_recovery,
    verify_checkpoint,
    verify_verification_receipt,
)


class StoreHarness(Protocol):
    """How the suite reaches one logical store of the provider under test."""

    @property
    def durable(self) -> bool:
        """True if committed state must survive ``close`` followed by ``open``."""
        ...

    def open(self) -> PersistenceStore:
        """Open (or reopen) the harness's single logical store."""
        ...

    def close(self, store: PersistenceStore) -> None:
        """Close a store returned by ``open``."""
        ...


class ConformanceFailure(AssertionError):
    """A provider violated a conformance requirement."""


@dataclass(frozen=True)
class ConformanceCheck:
    name: str
    requirement: str
    durable_only: bool
    run: Callable[[StoreHarness], None]


CHECKS: dict[str, ConformanceCheck] = {}


def _check(
    requirement: str, *, durable_only: bool = False
) -> Callable[[Callable[[StoreHarness], None]], Callable[[StoreHarness], None]]:
    def register(fn: Callable[[StoreHarness], None]) -> Callable[[StoreHarness], None]:
        name = fn.__name__.removeprefix("check_")
        if name in CHECKS:
            raise RuntimeError(f"duplicate conformance check {name!r}")
        CHECKS[name] = ConformanceCheck(name, requirement, durable_only, fn)
        return fn

    return register


def applicable_checks(*, durable: bool) -> list[str]:
    """Names of the checks that apply to a provider, in registration order."""
    return [name for name, check in CHECKS.items() if durable or not check.durable_only]


def run_conformance(
    make_harness: Callable[[], StoreHarness], *, durable: bool | None = None
) -> dict[str, str]:
    """Run every applicable check on a fresh harness; return failures by name."""
    if durable is None:
        durable = make_harness().durable
    failures: dict[str, str] = {}
    for name in applicable_checks(durable=durable):
        try:
            CHECKS[name].run(make_harness())
        except Exception as exc:  # noqa: BLE001 - report every failure, keep going
            failures[name] = "".join(traceback.format_exception_only(type(exc), exc)).strip()
    return failures


# --------------------------------------------------------------------------- fixtures


def make_checkpoint(
    checkpoint_id: str,
    *,
    depends_on: tuple[str, ...] = (),
    operation_id: str | None = None,
    output: Any = None,
    refuted: bool = False,
    schema_version: str = "1",
) -> Checkpoint:
    evidence = EvidenceRecord(
        f"e-{checkpoint_id}",
        {"value": checkpoint_id, "nested": {"b": [1, 2], "a": None}},
        ProvenanceRecord("conformance", f"urn:conformance:{checkpoint_id}", metadata={"k": "v"}),
        observed_at="2026-01-01T00:00:00Z",
        explicitly_refuted=refuted,
    )
    return Checkpoint(
        checkpoint_id,
        "conformance-agent",
        (evidence,),
        {"result": checkpoint_id} if output is None else output,
        PolicyBinding("conformance-policy", "1"),
        depends_on=depends_on,
        operation_id=operation_id,
        schema_version=schema_version,
    )


def verified(checkpoint: Checkpoint) -> VerificationResult:
    result = verify_checkpoint(checkpoint)
    _require(result.action is ActionDecision.ALLOW, f"fixture {checkpoint.checkpoint_id} not ALLOW")
    return result


# Diamond plus an independent node, committed in a deliberately non-topological order.
def _workflow() -> list[Checkpoint]:
    return [
        make_checkpoint("report", depends_on=("analysis", "source")),
        make_checkpoint("independent"),
        make_checkpoint("analysis", depends_on=("source",)),
        make_checkpoint("decision", depends_on=("analysis",)),
        make_checkpoint("source"),
    ]


# --------------------------------------------------------------------------- helpers


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ConformanceFailure(message)


@contextmanager
def opened(harness: StoreHarness) -> Iterator[PersistenceStore]:
    store = harness.open()
    try:
        yield store
    finally:
        harness.close(store)


def _raises(
    expected: type[BaseException] | tuple[type[BaseException], ...],
    fn: Callable[[], object],
    what: str,
) -> BaseException:
    try:
        value = fn()
    except expected as exc:
        return exc
    except Exception as exc:  # noqa: BLE001
        raise ConformanceFailure(
            f"{what}: expected {expected!r}, got {type(exc).__name__}: {exc}"
        ) from exc
    raise ConformanceFailure(f"{what}: expected {expected!r}, returned {value!r}")


def _snapshot(store: PersistenceStore) -> tuple[tuple[str, dict[str, Any], dict[str, Any]], ...]:
    """Everything observable through the protocol for the persisted checkpoints."""
    rows = []
    for checkpoint_id in store.load_graph().checkpoint_ids:
        checkpoint = store.load_checkpoint(checkpoint_id)
        result = store.load_verification(checkpoint_id)
        _require(checkpoint is not None and result is not None, f"{checkpoint_id} vanished")
        assert checkpoint is not None and result is not None
        rows.append((checkpoint_id, checkpoint.to_dict(), result.to_dict()))
    return tuple(rows)


def _require_bundle(
    store: PersistenceStore, checkpoint: Checkpoint, result: VerificationResult
) -> None:
    cid = checkpoint.checkpoint_id
    loaded_checkpoint = store.load_checkpoint(cid)
    _require(
        loaded_checkpoint == checkpoint,
        f"load_checkpoint({cid!r}) differs from the committed checkpoint: "
        f"{None if loaded_checkpoint is None else loaded_checkpoint.to_dict()!r}",
    )
    loaded_result = store.load_verification(cid)
    _require(
        loaded_result == result,
        f"load_verification({cid!r}) differs from the committed result: "
        f"{None if loaded_result is None else loaded_result.to_dict()!r}",
    )
    assert loaded_result is not None
    _require(
        verify_verification_receipt(loaded_result, checkpoint),
        f"loaded verification for {cid!r} is not receipt-bound",
    )


def _commit_workflow(store: PersistenceStore) -> dict[str, tuple[Checkpoint, VerificationResult]]:
    committed: dict[str, tuple[Checkpoint, VerificationResult]] = {}
    for checkpoint in _workflow():
        result = verified(checkpoint)
        status = store.commit_bundle(checkpoint, result)
        _require(status is None, f"commit_bundle without operation_id returned {status!r}")
        committed[checkpoint.checkpoint_id] = (checkpoint, result)
    return committed


def _require_workflow_state(
    store: PersistenceStore, committed: dict[str, tuple[Checkpoint, VerificationResult]]
) -> None:
    expected = DependencyGraph(cp for cp, _ in committed.values())
    graph, verification = store.load_recovery_state()
    _require(
        graph.checkpoint_ids == expected.checkpoint_ids,
        f"graph ids {graph.checkpoint_ids} != {expected.checkpoint_ids}",
    )
    _require(
        graph.topological_order() == expected.topological_order(),
        f"topological order {graph.topological_order()} != {expected.topological_order()}",
    )
    _require(
        tuple(verification) == expected.topological_order(),
        f"verification keys {tuple(verification)} are not in topological order",
    )
    for cid, (checkpoint, result) in committed.items():
        _require(graph.get(cid) == checkpoint, f"graph.get({cid!r}) differs")
        _require(verification[cid] == result, f"recovery verification for {cid!r} differs")
        _require_bundle(store, checkpoint, result)


def _recovery_plans(
    graph: DependencyGraph, verification: dict[str, VerificationResult]
) -> list[Any]:
    plans = []
    for invalidated in ("source", "analysis", "independent", "decision"):
        plans.append(
            plan_recovery(
                graph,
                {invalidated: InvalidationReason.EVIDENCE_CHANGED},
                verification=verification,
                consequential={"decision", "report"},
            )
        )
    return plans


# --------------------------------------------------------------------------- checks


@_check("A store opened by the harness satisfies the runtime-checkable PersistenceStore protocol.")
def check_protocol_runtime_check(harness: StoreHarness) -> None:
    with opened(harness) as store:
        _require(isinstance(store, PersistenceStore), f"{type(store)!r} is not a PersistenceStore")


@_check("An empty store loads an empty graph and empty recovery state; unknown IDs load None.")
def check_empty_store(harness: StoreHarness) -> None:
    with opened(harness) as store:
        _require(store.load_graph().checkpoint_ids == (), "empty store has checkpoints")
        graph, verification = store.load_recovery_state()
        _require(
            graph.checkpoint_ids == () and verification == {}, "empty recovery state not empty"
        )
        _require(store.load_checkpoint("missing") is None, "load_checkpoint(unknown) is not None")
        _require(
            store.load_verification("missing") is None, "load_verification(unknown) is not None"
        )


@_check("An ALLOW bundle round-trips exactly; commit_bundle without an operation returns None.")
def check_roundtrip_allow_bundle(harness: StoreHarness) -> None:
    checkpoint = make_checkpoint("cp", output={"z": [3, 2, 1], "a": {"t": True, "n": None}})
    result = verified(checkpoint)
    with opened(harness) as store:
        _require(
            store.commit_bundle(checkpoint, result) is None, "commit_bundle did not return None"
        )
        _require_bundle(store, checkpoint, result)


@_check("Non-ALLOW results (BLOCK, REVIEW_REQUIRED) round-trip unchanged and are never upgraded.")
def check_roundtrip_non_allow_bundle(harness: StoreHarness) -> None:
    blocked_cp = make_checkpoint("blocked", refuted=True)
    blocked = verify_checkpoint(blocked_cp)
    review_cp = make_checkpoint("review")
    review = verify_checkpoint(review_cp, expected_policy=PolicyBinding("other-policy", "9"))
    _require(blocked.action is ActionDecision.BLOCK, "fixture: refuted evidence is not BLOCK")
    _require(review.action is ActionDecision.REVIEW_REQUIRED, "fixture: review is not REVIEW")
    with opened(harness) as store:
        store.commit_bundle(blocked_cp, blocked)
        store.commit_bundle(review_cp, review)
        _require_bundle(store, blocked_cp, blocked)
        _require_bundle(store, review_cp, review)
        _, verification = store.load_recovery_state()
        _require(verification["blocked"].action is ActionDecision.BLOCK, "BLOCK not preserved")
        _require(
            verification["review"].action is ActionDecision.REVIEW_REQUIRED,
            "REVIEW_REQUIRED not preserved",
        )


@_check(
    "load_graph/load_recovery_state reconstruct the same graph, deterministic order and bound "
    "verification state, independent of commit order."
)
def check_recovery_state_matches_committed(harness: StoreHarness) -> None:
    with opened(harness) as store:
        committed = _commit_workflow(store)
        _require_workflow_state(store, committed)


@_check("plan_recovery over the loaded state equals plan_recovery over the in-memory state.")
def check_recovery_plan_matches_in_memory(harness: StoreHarness) -> None:
    with opened(harness) as store:
        committed = _commit_workflow(store)
        graph, verification = store.load_recovery_state()
    expected_graph = DependencyGraph(cp for cp, _ in committed.values())
    expected_verification = {cid: committed[cid][1] for cid in expected_graph.topological_order()}
    _require(
        _recovery_plans(graph, verification)
        == _recovery_plans(expected_graph, expected_verification),
        "recovery plan from loaded state differs from the in-memory plan",
    )


@_check(
    "A verification whose fields were altered after verification is rejected; nothing is written."
)
def check_rejects_unbound_verification(harness: StoreHarness) -> None:
    checkpoint = make_checkpoint("cp")
    honest = verified(checkpoint)
    blocked_cp = make_checkpoint("cp-b", refuted=True)
    blocked = verify_checkpoint(blocked_cp)
    forgeries = [
        (checkpoint, replace(honest, action=ActionDecision.BLOCK)),
        (checkpoint, replace(honest, reasons=("forged",))),
        (blocked_cp, replace(blocked, action=ActionDecision.ALLOW)),
        (
            checkpoint,
            replace(honest, receipt=replace(honest.receipt, verification_digest="0" * 64)),
        ),
    ]
    with opened(harness) as store:
        for cp, forged in forgeries:
            _raises(
                PersistenceIntegrityError,
                lambda cp=cp, forged=forged: store.commit_bundle(cp, forged),
                "commit_bundle(unbound verification)",
            )
        _require(_snapshot(store) == (), "a rejected bundle was persisted")


@_check(
    "A verification bound to a different checkpoint with the same ID is rejected; "
    "nothing is written."
)
def check_rejects_foreign_verification(harness: StoreHarness) -> None:
    checkpoint = make_checkpoint("cp")
    impostor = make_checkpoint("cp", output={"result": "something else"})
    with opened(harness) as store:
        _raises(
            PersistenceIntegrityError,
            lambda: store.commit_bundle(checkpoint, verified(impostor)),
            "commit_bundle(verification of another checkpoint with the same id)",
        )
        _raises(
            PersistenceIntegrityError,
            lambda: store.commit_bundle(checkpoint, verified(make_checkpoint("other"))),
            "commit_bundle(checkpoint and verification ids differ)",
        )
        _require(_snapshot(store) == (), "a rejected bundle was persisted")


@_check(
    "commit_bundle requires checkpoint.operation_id == operation_id and rejects a payload without "
    "an operation_id; nothing (including replay state) is written."
)
def check_rejects_operation_mismatch(harness: StoreHarness) -> None:
    with_op = make_checkpoint("with-op", operation_id="op-a")
    without_op = make_checkpoint("without-op")
    with opened(harness) as store:
        cases: list[tuple[Checkpoint, str | None]] = [
            (with_op, "op-b"),
            (with_op, None),
            (without_op, "op-a"),
        ]
        for cp, op in cases:
            _raises(
                PersistenceIntegrityError,
                lambda cp=cp, op=op: store.commit_bundle(
                    cp, verified(cp), operation_id=op, operation_payload={"p": 1}
                ),
                f"commit_bundle(checkpoint op {cp.operation_id!r}, operation_id {op!r})",
            )
        _raises(
            PersistenceError,
            lambda: store.commit_bundle(
                without_op, verified(without_op), operation_payload={"p": 1}
            ),
            "commit_bundle(operation_payload without operation_id)",
        )
        _require(_snapshot(store) == (), "a rejected bundle was persisted")
        for op in ("op-a", "op-b"):
            _require(
                store.apply_operation(op, {"fresh": op}) is ReplayStatus.APPLIED,
                f"rejected bundle left replay state for {op!r}",
            )


@_check(
    "A checkpoint with an unsupported schema_version is rejected with UnsupportedPersistenceSchema."
)
def check_rejects_unsupported_checkpoint_schema(harness: StoreHarness) -> None:
    future = make_checkpoint("future", schema_version="2")
    with opened(harness) as store:
        _raises(
            UnsupportedPersistenceSchema,
            lambda: store.commit_bundle(future, verify_checkpoint(future)),
            "commit_bundle(schema_version '2')",
        )
        _require(_snapshot(store) == (), "an unsupported checkpoint was persisted")


@_check(
    "A checkpoint whose dependency was never persisted fails closed with "
    "PersistenceIntegrityError, at commit time or at load_graph/load_recovery_state."
)
def check_missing_dependency_fails_closed(harness: StoreHarness) -> None:
    orphan = make_checkpoint("orphan", depends_on=("never-committed",))
    with opened(harness) as store:
        try:
            store.commit_bundle(orphan, verified(orphan))
        except PersistenceIntegrityError:
            _require(store.load_graph().checkpoint_ids == (), "rejected orphan was persisted")
            return
        _raises(PersistenceIntegrityError, store.load_graph, "load_graph(missing dependency)")
        _raises(
            PersistenceIntegrityError,
            store.load_recovery_state,
            "load_recovery_state(missing dependency)",
        )


@_check("Re-committing a checkpoint ID without an operation replaces the bundle; the latest wins.")
def check_overwrite_latest_bundle_wins(harness: StoreHarness) -> None:
    first = make_checkpoint("cp", output={"version": 1})
    second = make_checkpoint("cp", output={"version": 2})
    second_result = verified(second)
    with opened(harness) as store:
        store.commit_bundle(first, verified(first))
        store.commit_bundle(second, second_result)
        _require_bundle(store, second, second_result)
        _require(
            store.load_graph().checkpoint_ids == ("cp",), "overwrite duplicated the checkpoint"
        )


@_check(
    "A bundle with an operation returns APPLIED, then ALREADY_APPLIED for the same payload, and "
    "ReplayConflict for a different payload without changing persisted state."
)
def check_bundle_replay_semantics(harness: StoreHarness) -> None:
    checkpoint = make_checkpoint("cp", operation_id="op")
    result = verified(checkpoint)
    with opened(harness) as store:
        _require(
            store.commit_bundle(
                checkpoint, result, operation_id="op", operation_payload={"a": 1, "b": 2}
            )
            is ReplayStatus.APPLIED,
            "first bundle commit is not APPLIED",
        )
        before = _snapshot(store)
        _require(
            store.commit_bundle(
                checkpoint, result, operation_id="op", operation_payload={"b": 2, "a": 1}
            )
            is ReplayStatus.ALREADY_APPLIED,
            "same bundle + canonically equal payload is not ALREADY_APPLIED",
        )
        _raises(
            ReplayConflict,
            lambda: store.commit_bundle(
                checkpoint, result, operation_id="op", operation_payload={"a": 1, "b": 3}
            ),
            "commit_bundle(same operation, different payload)",
        )
        _require(_snapshot(store) == before, "a duplicate or conflicting bundle changed state")
        _require_bundle(store, checkpoint, result)


@_check(
    "Replaying an applied operation with a different bundle (same payload) fails closed with "
    "PersistenceIntegrityError; the original bundle stays."
)
def check_bundle_replay_requires_identical_bundle(harness: StoreHarness) -> None:
    original = make_checkpoint("cp", operation_id="op")
    original_result = verified(original)
    changed = make_checkpoint("cp", operation_id="op", output={"result": "changed"})
    with opened(harness) as store:
        store.commit_bundle(
            original, original_result, operation_id="op", operation_payload={"p": 1}
        )
        _raises(
            PersistenceIntegrityError,
            lambda: store.commit_bundle(
                changed, verified(changed), operation_id="op", operation_payload={"p": 1}
            ),
            "commit_bundle(applied operation, different bundle)",
        )
        _require_bundle(store, original, original_result)


@_check(
    "apply_operation follows ReplayGuard: APPLIED, ALREADY_APPLIED for a canonically equal "
    "payload, ReplayConflict for a different one, and a conflict never overwrites the original."
)
def check_apply_operation_semantics(harness: StoreHarness) -> None:
    with opened(harness) as store:
        _require(
            store.apply_operation("op", {"x": [1, 2], "y": True}) is ReplayStatus.APPLIED,
            "not APPLIED",
        )
        _require(
            store.apply_operation("op", {"y": True, "x": [1, 2]}) is ReplayStatus.ALREADY_APPLIED,
            "key-order-equal payload is not ALREADY_APPLIED",
        )
        for different in ({"x": [2, 1], "y": True}, {"x": [1, 2], "y": 1}, None):
            _raises(
                ReplayConflict,
                lambda different=different: store.apply_operation("op", different),
                f"apply_operation(op, {different!r})",
            )
        _require(
            store.apply_operation("op", {"x": [1, 2], "y": True}) is ReplayStatus.ALREADY_APPLIED,
            "a conflict overwrote the original operation digest",
        )
        _require(
            store.apply_operation("other", None) is ReplayStatus.APPLIED,
            "independent op not APPLIED",
        )


@_check(
    "A payload outside EBCJ-1 (a float) raises CanonicalizationError and leaves no replay or "
    "bundle state."
)
def check_rejected_payload_leaves_no_state(harness: StoreHarness) -> None:
    checkpoint = make_checkpoint("cp", operation_id="op-bundle")
    with opened(harness) as store:
        _raises(
            CanonicalizationError,
            lambda: store.apply_operation("op", {"x": 1.5}),
            "apply_operation(float)",
        )
        _raises(
            CanonicalizationError,
            lambda: store.commit_bundle(
                checkpoint, verified(checkpoint), operation_id="op-bundle", operation_payload=0.5
            ),
            "commit_bundle(float operation payload)",
        )
        _require(_snapshot(store) == (), "a rejected bundle was persisted")
        _require(
            store.apply_operation("op", {"x": 1}) is ReplayStatus.APPLIED, "rejected op left state"
        )
        _require(
            store.commit_bundle(
                checkpoint, verified(checkpoint), operation_id="op-bundle", operation_payload=1
            )
            is ReplayStatus.APPLIED,
            "rejected bundle operation left replay state",
        )


@_check("Committed bundles, graph and verification state survive close/reopen.", durable_only=True)
def check_restart_preserves_recovery_state(harness: StoreHarness) -> None:
    with opened(harness) as store:
        committed = _commit_workflow(store)
    with opened(harness) as reopened:
        _require_workflow_state(reopened, committed)
        graph, verification = reopened.load_recovery_state()
    expected_graph = DependencyGraph(cp for cp, _ in committed.values())
    expected_verification = {cid: committed[cid][1] for cid in expected_graph.topological_order()}
    _require(
        _recovery_plans(graph, verification)
        == _recovery_plans(expected_graph, expected_verification),
        "recovery plan after restart differs from the in-memory plan",
    )


@_check(
    "Replay state from apply_operation and from bundles survives close/reopen "
    "(ALREADY_APPLIED / ReplayConflict).",
    durable_only=True,
)
def check_restart_preserves_replay_state(harness: StoreHarness) -> None:
    checkpoint = make_checkpoint("cp", operation_id="op-bundle")
    result = verified(checkpoint)
    with opened(harness) as store:
        store.apply_operation("op-plain", {"v": 1})
        store.commit_bundle(
            checkpoint, result, operation_id="op-bundle", operation_payload={"v": 2}
        )
    with opened(harness) as reopened:
        _require(
            reopened.apply_operation("op-plain", {"v": 1}) is ReplayStatus.ALREADY_APPLIED,
            "plain operation not ALREADY_APPLIED after restart",
        )
        _raises(
            ReplayConflict, lambda: reopened.apply_operation("op-plain", {"v": 9}), "plain conflict"
        )
        _require(
            reopened.commit_bundle(
                checkpoint, result, operation_id="op-bundle", operation_payload={"v": 2}
            )
            is ReplayStatus.ALREADY_APPLIED,
            "bundle operation not ALREADY_APPLIED after restart",
        )
        _raises(
            ReplayConflict,
            lambda: reopened.commit_bundle(
                checkpoint, result, operation_id="op-bundle", operation_payload={"v": 9}
            ),
            "bundle conflict after restart",
        )
        _require_bundle(reopened, checkpoint, result)


@_check("A rejected commit leaves nothing behind after close/reopen.", durable_only=True)
def check_restart_after_rejected_commit_is_clean(harness: StoreHarness) -> None:
    checkpoint = make_checkpoint("cp", operation_id="op")
    forged = replace(verified(checkpoint), action=ActionDecision.BLOCK)
    with opened(harness) as store:
        _raises(
            PersistenceIntegrityError,
            lambda: store.commit_bundle(checkpoint, forged, operation_id="op", operation_payload=1),
            "commit_bundle(unbound verification)",
        )
    with opened(harness) as reopened:
        _require(_snapshot(reopened) == (), "rejected bundle visible after restart")
        _require(
            reopened.apply_operation("op", 2) is ReplayStatus.APPLIED,
            "rejected op visible after restart",
        )
