"""Fail-closed guards in ``SQLiteStore`` that no other test drives (T24).

The T23/EXTEND census found these lines and branch directions never run:

- ``commit_bundle`` / ``apply_operation`` when the store connection already has an
  open transaction (``sqlite.py`` "connection already has an open transaction");
- ``load_verification`` when the stored verification row names another checkpoint,
  or the checkpoint payload names another ID, while the row keys match;
- ``load_recovery_state`` when a checkpoint vanishes between ``load_graph`` and
  ``load_verification``.

Every case must raise a documented ``PersistenceError`` subclass, write nothing, and
leave the store usable. ``tools/coverage_census.py`` checks that these stay covered.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from evidencebound import (
    ActionDecision,
    Checkpoint,
    EvidenceRecord,
    PersistenceError,
    PersistenceIntegrityError,
    PolicyBinding,
    ProvenanceRecord,
    ReplayStatus,
    VerificationResult,
    plan_recovery,
    verify_checkpoint,
)
from evidencebound.graph import DependencyGraph
from evidencebound.providers.sqlite import SQLiteCrashPoint, SQLiteStore

TABLES = ("eb_checkpoints", "eb_receipts", "eb_verifications", "eb_replay")


def checkpoint(
    checkpoint_id: str,
    *,
    depends_on: tuple[str, ...] = (),
    operation_id: str | None = None,
) -> Checkpoint:
    evidence = EvidenceRecord(
        f"e-{checkpoint_id}",
        {"value": checkpoint_id},
        ProvenanceRecord("test", f"urn:test:{checkpoint_id}"),
    )
    return Checkpoint(
        checkpoint_id,
        "agent",
        (evidence,),
        {"result": checkpoint_id},
        PolicyBinding("policy", "1", consequential=True),
        depends_on=depends_on,
        operation_id=operation_id,
    )


def allow(cp: Checkpoint) -> VerificationResult:
    result = verify_checkpoint(cp)
    assert result.action is ActionDecision.ALLOW
    return result


def table_rows(path: Path) -> dict[str, list[tuple[object, ...]]]:
    connection = sqlite3.connect(path)
    try:
        return {
            table: sorted(connection.execute(f"SELECT * FROM {table}").fetchall())
            for table in TABLES
        }
    finally:
        connection.close()


def raw_execute(path: Path, sql: str, params: tuple[object, ...] = ()) -> None:
    connection = sqlite3.connect(path)
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute(sql, params)
        connection.commit()
    finally:
        connection.close()


def rewrite_payload(path: Path, table: str, row_key: str, **changes: object) -> None:
    """Change fields inside one row's JSON payload; the row key stays as it was."""
    connection = sqlite3.connect(path)
    try:
        (text,) = connection.execute(
            f"SELECT payload FROM {table} WHERE checkpoint_id = ?", (row_key,)
        ).fetchone()
        data = json.loads(text)
        data.update(changes)
        connection.execute(
            f"UPDATE {table} SET payload = ? WHERE checkpoint_id = ?",
            (json.dumps(data, sort_keys=True, separators=(",", ":")), row_key),
        )
        connection.commit()
    finally:
        connection.close()


# ---------------------------------------------------------------------------
# Open-transaction guards (sqlite.py commit_bundle / apply_operation)
# ---------------------------------------------------------------------------


@pytest.fixture()
def store_path(tmp_path: Path) -> Path:
    return tmp_path / "store.sqlite"


def test_commit_bundle_refuses_a_connection_with_an_open_transaction(store_path: Path) -> None:
    cp = checkpoint("a", operation_id="op-a")
    result = allow(cp)
    with SQLiteStore(store_path) as store:
        before = table_rows(store_path)
        store._connection.execute("BEGIN")
        with pytest.raises(PersistenceError, match="already has an open transaction"):
            store.commit_bundle(cp, result, operation_id="op-a", operation_payload={"n": 1})
        # The guard runs before its own BEGIN/try, so the caller's transaction is untouched.
        assert store._connection.in_transaction
        store._connection.rollback()
        assert table_rows(store_path) == before
        # The same bundle and operation ID still apply once the transaction is gone.
        assert (
            store.commit_bundle(cp, result, operation_id="op-a", operation_payload={"n": 1})
            is ReplayStatus.APPLIED
        )
        assert store.load_verification("a") == result


def test_apply_operation_refuses_a_connection_with_an_open_transaction(store_path: Path) -> None:
    with SQLiteStore(store_path) as store:
        before = table_rows(store_path)
        store._connection.execute("BEGIN")
        with pytest.raises(PersistenceError, match="already has an open transaction"):
            store.apply_operation("op", {"n": 1})
        assert store._connection.in_transaction
        store._connection.rollback()
        assert table_rows(store_path) == before
        assert store.apply_operation("op", {"n": 1}) is ReplayStatus.APPLIED
        assert store.apply_operation("op", {"n": 1}) is ReplayStatus.ALREADY_APPLIED


@pytest.mark.parametrize(
    "point",
    [
        SQLiteCrashPoint.BEFORE_CHECKPOINT_WRITE,
        SQLiteCrashPoint.AFTER_RECEIPT_WRITE,
        SQLiteCrashPoint.AFTER_VERIFICATION_WRITE,
        SQLiteCrashPoint.BEFORE_REPLAY_WRITE,
    ],
)
@pytest.mark.parametrize("inner", ["commit_bundle", "apply_operation"])
def test_reentrant_write_inside_commit_bundle_fails_closed(
    store_path: Path, point: SQLiteCrashPoint, inner: str
) -> None:
    """A fault-injector hook that re-enters the store mid-bundle hits the guard.

    The inner call raises ``PersistenceError``; it propagates out of the outer
    ``commit_bundle``, which rolls back, so neither write lands.
    """
    outer_cp = checkpoint("outer", operation_id="op-outer")
    outer_result = allow(outer_cp)
    inner_cp = checkpoint("inner")
    inner_result = allow(inner_cp)
    calls: list[str] = []
    store_box: list[SQLiteStore] = []

    def reenter(reached: SQLiteCrashPoint) -> None:
        if reached is not point or calls:
            return
        calls.append(reached.value)
        if inner == "commit_bundle":
            store_box[0].commit_bundle(inner_cp, inner_result)
        else:
            store_box[0].apply_operation("op-inner", {"n": 2})

    store = SQLiteStore(store_path, fault_injector=reenter)
    store_box.append(store)
    try:
        before = table_rows(store_path)
        with pytest.raises(PersistenceError, match="already has an open transaction") as info:
            store.commit_bundle(
                outer_cp, outer_result, operation_id="op-outer", operation_payload={"n": 1}
            )
        assert type(info.value) is PersistenceError
        assert calls == [point.value]
        assert not store._connection.in_transaction
        assert table_rows(store_path) == before
        # Usable afterwards: the hook has fired, so both writes now succeed.
        assert (
            store.commit_bundle(
                outer_cp, outer_result, operation_id="op-outer", operation_payload={"n": 1}
            )
            is ReplayStatus.APPLIED
        )
        assert store.commit_bundle(inner_cp, inner_result) is None
        assert store.apply_operation("op-inner", {"n": 2}) is ReplayStatus.APPLIED
    finally:
        store.close()


@pytest.mark.parametrize("inner", ["commit_bundle", "apply_operation"])
def test_reentrant_write_inside_apply_operation_fails_closed(
    store_path: Path, inner: str
) -> None:
    inner_cp = checkpoint("inner")
    inner_result = allow(inner_cp)
    calls: list[str] = []
    store_box: list[SQLiteStore] = []

    def reenter(reached: SQLiteCrashPoint) -> None:
        if reached is not SQLiteCrashPoint.BEFORE_REPLAY_WRITE or calls:
            return
        calls.append(reached.value)
        if inner == "commit_bundle":
            store_box[0].commit_bundle(inner_cp, inner_result)
        else:
            store_box[0].apply_operation("op-inner", {"n": 2})

    store = SQLiteStore(store_path, fault_injector=reenter)
    store_box.append(store)
    try:
        before = table_rows(store_path)
        with pytest.raises(PersistenceError, match="already has an open transaction"):
            store.apply_operation("op-outer", {"n": 1})
        assert calls == [SQLiteCrashPoint.BEFORE_REPLAY_WRITE.value]
        assert not store._connection.in_transaction
        assert table_rows(store_path) == before
        assert store.apply_operation("op-outer", {"n": 1}) is ReplayStatus.APPLIED
    finally:
        store.close()


# ---------------------------------------------------------------------------
# Inconsistent checkpoint IDs inside matching rows (sqlite.py load_verification)
# ---------------------------------------------------------------------------


def _persist_pair(path: Path) -> None:
    with SQLiteStore(path) as store:
        root = checkpoint("root")
        store.commit_bundle(root, allow(root))
        child = checkpoint("child", depends_on=("root",))
        store.commit_bundle(child, allow(child))


MISMATCHES = [
    (target, foreign)
    for target in ("root", "child")
    for foreign in ("root", "child", "other", "")
    if foreign != target
]


def test_mismatch_matrix_size() -> None:
    assert len(MISMATCHES) == 6


@pytest.mark.parametrize(("target", "foreign_id"), MISMATCHES)
def test_verification_row_naming_another_checkpoint_fails_closed(
    store_path: Path, target: str, foreign_id: str
) -> None:
    _persist_pair(store_path)
    rewrite_payload(store_path, "eb_verifications", target, checkpoint_id=foreign_id)
    before = table_rows(store_path)
    with SQLiteStore(store_path) as store:
        # Checkpoint row and payload still agree, so only the verification ID differs.
        assert store.load_checkpoint(target) == checkpoint(
            target, depends_on=("root",) if target == "child" else ()
        )
        with pytest.raises(PersistenceIntegrityError, match="checkpoint IDs are inconsistent"):
            store.load_verification(target)
        with pytest.raises(PersistenceIntegrityError, match="checkpoint IDs are inconsistent"):
            store.load_recovery_state()
    assert table_rows(store_path) == before


@pytest.mark.parametrize("target", ["root", "child"])
def test_checkpoint_payload_naming_another_id_fails_closed(
    store_path: Path, target: str
) -> None:
    """The second clause of the ID check: row key matches, checkpoint payload does not."""
    _persist_pair(store_path)
    rewrite_payload(store_path, "eb_checkpoints", target, checkpoint_id="other")
    before = table_rows(store_path)
    with SQLiteStore(store_path) as store:
        with pytest.raises(PersistenceIntegrityError, match="checkpoint IDs are inconsistent"):
            store.load_verification(target)
        # load_graph checks the same row first, with its own message.
        with pytest.raises(PersistenceIntegrityError, match="row key differs"):
            store.load_recovery_state()
    assert table_rows(store_path) == before


# ---------------------------------------------------------------------------
# Deeply nested JSON in a row (sqlite.py _decode_json_object)
# ---------------------------------------------------------------------------

DEEP = "[" * 200_000 + "]" * 200_000


@pytest.mark.parametrize("table", ["eb_checkpoints", "eb_receipts", "eb_verifications"])
def test_deeply_nested_row_payload_raises_recursion_error(store_path: Path, table: str) -> None:
    """Pinned (T24 census): ``except (JSONDecodeError, TypeError, ValueError)`` does not
    catch ``RecursionError`` from ``json.loads``, so a row rewritten to deeply nested JSON
    raises a raw ``RecursionError``, not ``PersistenceIntegrityError``. It still fails
    closed: no result is returned and nothing is written. Semantics unchanged.
    """
    _persist_pair(store_path)
    connection = sqlite3.connect(store_path)
    try:
        connection.execute(f"UPDATE {table} SET payload = ? WHERE checkpoint_id = 'root'", (DEEP,))
        connection.commit()
    finally:
        connection.close()
    before = table_rows(store_path)
    with SQLiteStore(store_path) as store:
        with pytest.raises(RecursionError):
            store.load_verification("root")
        with pytest.raises(RecursionError):
            store.load_recovery_state()
        assert not issubclass(RecursionError, PersistenceError)
        # The other checkpoint's rows are untouched; the child still loads on its own.
        assert store.load_checkpoint("child") == checkpoint("child", depends_on=("root",))
    assert table_rows(store_path) == before


# ---------------------------------------------------------------------------
# Checkpoint that disappears during load_recovery_state
# ---------------------------------------------------------------------------


class VanishingVerificationStore(SQLiteStore):
    """``load_verification`` reports one checkpoint as absent, as after a concurrent delete."""

    vanish: str = ""

    def load_verification(self, checkpoint_id: str) -> VerificationResult | None:
        if checkpoint_id == self.vanish:
            return None
        return super().load_verification(checkpoint_id)


class ConcurrentDeleteStore(SQLiteStore):
    """Another connection deletes a checkpoint right after this store builds the graph."""

    vanish: str = ""

    def load_graph(self) -> DependencyGraph:
        graph = super().load_graph()
        raw_execute(Path(self.path), "DELETE FROM eb_checkpoints WHERE checkpoint_id = ?",
                    (self.vanish,))
        return graph


@pytest.mark.parametrize("vanish", ["root", "child"])
def test_checkpoint_missing_from_load_verification_fails_closed(
    store_path: Path, vanish: str
) -> None:
    _persist_pair(store_path)
    before = table_rows(store_path)
    store = VanishingVerificationStore(store_path)
    store.vanish = vanish
    try:
        with pytest.raises(PersistenceIntegrityError, match="disappeared while loading"):
            store.load_recovery_state()
    finally:
        store.close()
    assert table_rows(store_path) == before


@pytest.mark.parametrize("vanish", ["root", "child"])
def test_checkpoint_deleted_after_load_graph_fails_closed(store_path: Path, vanish: str) -> None:
    _persist_pair(store_path)
    store = ConcurrentDeleteStore(store_path)
    store.vanish = vanish
    try:
        with pytest.raises(PersistenceIntegrityError, match=f"{vanish!r} disappeared"):
            store.load_recovery_state()
        assert not store._connection.in_transaction
    finally:
        store.close()
    # The delete really happened (cascading to receipt/verification rows), and a fresh
    # load now sees a consistent smaller store or a dangling dependency, never the
    # vanished checkpoint as reusable.
    with SQLiteStore(store_path) as store:
        assert store.load_checkpoint(vanish) is None
        assert store.load_verification(vanish) is None
        if vanish == "child":
            graph, verification = store.load_recovery_state()
            assert set(verification) == {"root"}
            assert graph.topological_order() == ("root",)
            plan = plan_recovery(graph, {}, verification=verification)
            assert vanish not in plan.reusable
        else:
            with pytest.raises(PersistenceIntegrityError):
                store.load_recovery_state()
