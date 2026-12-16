"""Durable replay/idempotency model test across restarts (night plan T6, refs #80).

SPEC §8 says a persistence provider MAY implement ``ReplayGuard`` semantics
durably, and that ``SQLiteReplayGuard`` keeps duplicate/conflict behaviour
across process restarts. This module checks that claim against the in-memory
``ReplayGuard`` used as the reference model:

* A Hypothesis ``RuleBasedStateMachine`` interleaves ``apply_operation``,
  ``SQLiteReplayGuard.apply``, ``commit_bundle`` with a replay operation,
  injected crashes at every reachable ``SQLiteCrashPoint``, and store
  close/reopen. Every step's outcome (``APPLIED`` / ``ALREADY_APPLIED`` /
  ``ReplayConflict`` / other documented error) must equal the model's, and
  after every step the durable ``eb_replay`` table must equal the model's
  operation -> digest map exactly.
* Bundle operations share the replay namespace with plain operations. For
  them the reference provider is stricter than the bare guard: a replay of
  an already-recorded operation is ``ALREADY_APPLIED`` only when the exact
  same bundle is persisted, and otherwise fails closed with
  ``PersistenceIntegrityError``. The model encodes that rule explicitly and the
  cross-namespace cases are pinned by dedicated tests below.

Limits: single process, single connection at a time; injected exceptions model
crashes inside the transaction, not an OS-level kill. This is an idempotency
primitive, not an exactly-once guarantee (SPEC §8).
"""
from __future__ import annotations

import copy
import shutil
import sqlite3
import tempfile
from functools import partial
from pathlib import Path
from typing import Any

import pytest
from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, precondition, rule

from evidencebound import (
    CanonicalizationError,
    Checkpoint,
    EvidenceRecord,
    PersistenceIntegrityError,
    PolicyBinding,
    ProvenanceRecord,
    ReplayConflict,
    ReplayGuard,
    ReplayStatus,
    VerificationResult,
    digest,
    verify_checkpoint,
)
from evidencebound.providers.sqlite import SQLiteCrashPoint, SQLiteReplayGuard, SQLiteStore

OPERATION_IDS = ("op-a", "op-b", "op-c")
# Includes canonically equal payloads (key order), order-sensitive lists, a
# bool/int pair and a float that EBCJ-1 rejects before any state is touched.
PAYLOADS: tuple[Any, ...] = (
    {"a": 1, "b": 2},
    {"b": 2, "a": 1},
    {"a": 1},
    [1, 2],
    [2, 1],
    "x",
    1,
    True,
    None,
    1.5,
)
VARIANTS = ("v1", "v2")
REPLAY_CRASH_POINTS = (
    SQLiteCrashPoint.BEFORE_REPLAY_WRITE,
    SQLiteCrashPoint.AFTER_REPLAY_WRITE,
    SQLiteCrashPoint.AFTER_COMMIT,
)
BUNDLE_CRASH_POINTS = tuple(SQLiteCrashPoint)


class InjectedCrash(RuntimeError):
    pass


def bundle_checkpoint(operation_id: str, variant: str) -> Checkpoint:
    checkpoint_id = f"cp-{operation_id}"
    evidence = EvidenceRecord(
        f"e-{checkpoint_id}",
        {"value": checkpoint_id},
        ProvenanceRecord("test", f"urn:test:{checkpoint_id}"),
    )
    return Checkpoint(
        checkpoint_id,
        "agent",
        (evidence,),
        {"result": variant},
        PolicyBinding("policy", "1"),
        operation_id=operation_id,
    )


_VERIFIED: dict[tuple[str, str], tuple[Checkpoint, VerificationResult]] = {}


def verified_bundle(operation_id: str, variant: str) -> tuple[Checkpoint, VerificationResult]:
    """Return one fixed verification per bundle so an honest retry is byte-identical."""
    key = (operation_id, variant)
    if key not in _VERIFIED:
        checkpoint = bundle_checkpoint(operation_id, variant)
        _VERIFIED[key] = (checkpoint, verify_checkpoint(checkpoint))
    return _VERIFIED[key]


def outcome(call: Any) -> object:
    """Normalise a call into a comparable outcome: a status or an exception class."""
    try:
        return call()
    except (ReplayConflict, PersistenceIntegrityError, CanonicalizationError, InjectedCrash) as e:
        return type(e)


def durable_replay_rows(path: Path) -> dict[str, str]:
    connection = sqlite3.connect(path)
    try:
        return dict(connection.execute("SELECT operation_id, payload_digest FROM eb_replay"))
    finally:
        connection.close()


def durable_checkpoint_ids(path: Path) -> set[str]:
    connection = sqlite3.connect(path)
    try:
        return {row[0] for row in connection.execute("SELECT checkpoint_id FROM eb_checkpoints")}
    finally:
        connection.close()


class DurableReplayMachine(RuleBasedStateMachine):
    def __init__(self) -> None:
        super().__init__()
        self.directory = Path(tempfile.mkdtemp(prefix="eb-replay-model-"))
        self.path = self.directory / "replay.db"
        self.crash_at: SQLiteCrashPoint | None = None
        self.store = self._open()
        # Reference model: the in-memory guard, plus the digests it holds (the
        # guard keeps them private) and which bundle variant each bundle
        # operation committed.
        self.guard = ReplayGuard()
        self.digests: dict[str, str] = {}
        self.bundles: dict[str, str] = {}
        self.restarts = 0

    # -- plumbing ---------------------------------------------------------

    def _inject(self, point: SQLiteCrashPoint) -> None:
        if point is self.crash_at:
            raise InjectedCrash(point.value)

    def _open(self) -> SQLiteStore:
        return SQLiteStore(self.path, fault_injector=self._inject)

    def teardown(self) -> None:
        self.store.close()
        shutil.rmtree(self.directory, ignore_errors=True)

    def _model_apply(self, operation_id: str, payload: Any) -> tuple[object, ReplayGuard]:
        """Run the reference guard on a copy; return (outcome, guard-after)."""
        guard = copy.deepcopy(self.guard)
        return outcome(lambda: guard.apply(operation_id, payload)), guard

    def _commit_model(self, guard: ReplayGuard, operation_id: str, payload: Any) -> None:
        self.guard = guard
        self.digests[operation_id] = digest(payload, domain="operation")

    # -- rules ------------------------------------------------------------

    @rule(
        operation_id=st.sampled_from(OPERATION_IDS),
        payload=st.sampled_from(PAYLOADS),
        via_guard=st.booleans(),
        crash=st.none() | st.sampled_from(REPLAY_CRASH_POINTS),
    )
    def apply(
        self,
        operation_id: str,
        payload: Any,
        via_guard: bool,
        crash: SQLiteCrashPoint | None,
    ) -> None:
        expected, guard_after = self._model_apply(operation_id, payload)
        self.crash_at = crash
        try:
            if via_guard:
                got = outcome(lambda: SQLiteReplayGuard(self.store).apply(operation_id, payload))
            else:
                got = outcome(lambda: self.store.apply_operation(operation_id, payload))
        finally:
            self.crash_at = None

        if expected is ReplayStatus.APPLIED and crash is not None:
            # Fault points are reached only on the first-write path.
            assert got is InjectedCrash
            if crash is SQLiteCrashPoint.AFTER_COMMIT:
                self._commit_model(guard_after, operation_id, payload)
            return
        assert got == expected
        if expected is ReplayStatus.APPLIED:
            self._commit_model(guard_after, operation_id, payload)

    @rule(
        operation_id=st.sampled_from(OPERATION_IDS),
        payload=st.sampled_from(PAYLOADS),
        variant=st.sampled_from(VARIANTS),
        crash=st.none() | st.sampled_from(BUNDLE_CRASH_POINTS),
    )
    def commit_bundle(
        self,
        operation_id: str,
        payload: Any,
        variant: str,
        crash: SQLiteCrashPoint | None,
    ) -> None:
        replay_expected, guard_after = self._model_apply(operation_id, payload)
        expected: object = replay_expected
        if replay_expected is ReplayStatus.ALREADY_APPLIED and (
            self.bundles.get(operation_id) != variant
        ):
            # Stricter than the bare guard: the persisted bundle must be identical.
            expected = PersistenceIntegrityError

        checkpoint, result = verified_bundle(operation_id, variant)
        self.crash_at = crash
        try:
            got = outcome(
                lambda: self.store.commit_bundle(
                    checkpoint,
                    result,
                    operation_id=operation_id,
                    operation_payload=payload,
                )
            )
        finally:
            self.crash_at = None

        if expected is ReplayStatus.APPLIED and crash is not None:
            assert got is InjectedCrash
            if crash is SQLiteCrashPoint.AFTER_COMMIT:
                self._commit_model(guard_after, operation_id, payload)
                self.bundles[operation_id] = variant
            return
        assert got == expected
        if expected is ReplayStatus.APPLIED:
            self._commit_model(guard_after, operation_id, payload)
            self.bundles[operation_id] = variant

    @rule()
    def restart(self) -> None:
        self.store.close()
        self.store = self._open()
        self.restarts += 1

    @precondition(lambda self: bool(self.digests))
    @rule(data=st.data())
    def replay_recorded_payload_after_restart(self, data: st.DataObject) -> None:
        """A recorded operation replayed with its equal payload is ALREADY_APPLIED after reopen."""
        operation_id = data.draw(st.sampled_from(sorted(self.digests)))
        payload = data.draw(
            st.sampled_from(
                [
                    p
                    for p in PAYLOADS
                    if not isinstance(p, float)
                    and digest(p, domain="operation") == self.digests[operation_id]
                ]
            )
        )
        self.restart()
        assert self.store.apply_operation(operation_id, payload) is ReplayStatus.ALREADY_APPLIED
        assert self.guard.apply(operation_id, payload) is ReplayStatus.ALREADY_APPLIED

    # -- invariants -------------------------------------------------------

    @invariant()
    def durable_replay_state_equals_model(self) -> None:
        assert durable_replay_rows(self.path) == self.digests

    @invariant()
    def durable_bundles_equal_model(self) -> None:
        assert durable_checkpoint_ids(self.path) == {f"cp-{op}" for op in self.bundles}
        for operation_id, variant in self.bundles.items():
            checkpoint, _ = verified_bundle(operation_id, variant)
            assert self.store.load_checkpoint(checkpoint.checkpoint_id) == checkpoint
            loaded = self.store.load_verification(checkpoint.checkpoint_id)
            assert loaded is not None
            assert loaded.action is verified_bundle(operation_id, variant)[1].action


TestDurableReplayMachine = DurableReplayMachine.TestCase
TestDurableReplayMachine.settings = settings(
    max_examples=120, stateful_step_count=25, deadline=None, derandomize=True
)


# ---------------------------------------------------------------------------
# Exhaustive small-alphabet check: every sequence of up to 4 steps over one
# operation id, two conflicting payloads and a restart, against the model.
# ---------------------------------------------------------------------------

STEPS = ("p", "q", "restart")
STEP_PAYLOAD = {"p": {"value": 1}, "q": {"value": 2}}


def _sequences(length: int) -> list[tuple[str, ...]]:
    if length == 0:
        return [()]
    return [(*prefix, step) for prefix in _sequences(length - 1) for step in STEPS]


ALL_SEQUENCES = [seq for n in range(1, 5) for seq in _sequences(n)]


@pytest.mark.parametrize("sequence", ALL_SEQUENCES, ids=lambda s: "-".join(s))
def test_every_short_sequence_matches_in_memory_guard(
    tmp_path: Path, sequence: tuple[str, ...]
) -> None:
    path = tmp_path / "replay.db"
    model = ReplayGuard()
    store = SQLiteStore(path)
    try:
        for step in sequence:
            if step == "restart":
                store.close()
                store = SQLiteStore(path)
                continue
            payload = STEP_PAYLOAD[step]
            expected = outcome(partial(model.apply, "op", payload))
            got = outcome(partial(SQLiteReplayGuard(store).apply, "op", payload))
            assert got == expected, (sequence, step)
    finally:
        store.close()


# ---------------------------------------------------------------------------
# Pinned cross-namespace behaviour (plain operations and bundle operations
# share eb_replay).
# ---------------------------------------------------------------------------


def test_bundle_after_plain_operation_with_same_id_fails_closed(tmp_path: Path) -> None:
    """PINNED: the bare guard would say ALREADY_APPLIED; the store refuses instead.

    A plain ``apply_operation`` records the id without any bundle. A later
    ``commit_bundle`` for the same id and equal payload finds no persisted
    bundle to compare and fails closed rather than reporting success for a
    bundle that was never written.
    """
    path = tmp_path / "cross.db"
    checkpoint, result = verified_bundle("op-x", "v1")
    with SQLiteStore(path) as store:
        assert store.apply_operation("op-x", {"r": 1}) is ReplayStatus.APPLIED
    with SQLiteStore(path) as reopened:
        with pytest.raises(PersistenceIntegrityError):
            reopened.commit_bundle(
                checkpoint, result, operation_id="op-x", operation_payload={"r": 1}
            )
        assert reopened.load_checkpoint(checkpoint.checkpoint_id) is None
    assert durable_replay_rows(path) == {"op-x": digest({"r": 1}, domain="operation")}


def test_plain_operation_after_bundle_with_same_id_matches_guard(tmp_path: Path) -> None:
    path = tmp_path / "cross.db"
    checkpoint, result = verified_bundle("op-y", "v1")
    with SQLiteStore(path) as store:
        assert (
            store.commit_bundle(
                checkpoint, result, operation_id="op-y", operation_payload={"r": 1}
            )
            is ReplayStatus.APPLIED
        )
    with SQLiteStore(path) as reopened:
        assert reopened.apply_operation("op-y", {"r": 1}) is ReplayStatus.ALREADY_APPLIED
        with pytest.raises(ReplayConflict):
            reopened.apply_operation("op-y", {"r": 2})


def test_rejected_payload_leaves_no_durable_state(tmp_path: Path) -> None:
    path = tmp_path / "float.db"
    with SQLiteStore(path) as store:
        with pytest.raises(CanonicalizationError):
            store.apply_operation("op-f", 1.5)
    with pytest.raises(CanonicalizationError):
        ReplayGuard().apply("op-f", 1.5)
    assert durable_replay_rows(path) == {}
