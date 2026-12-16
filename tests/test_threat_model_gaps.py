"""Direct tests for THREAT_MODEL "Main attacker/error cases" rows that had no exact test.

Each test names the row it covers. ``docs/THREAT_COVERAGE.md`` maps every row to
test node IDs, and ``tests/test_threat_model_coverage.py`` enforces that mapping.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from evidencebound import (
    ActionDecision,
    Checkpoint,
    EvidenceRecord,
    PersistenceIntegrityError,
    PolicyBinding,
    ProvenanceRecord,
    ReplayStatus,
    plan_recovery,
    verify_checkpoint,
)
from evidencebound.providers.sqlite import SQLiteStore

BUNDLE_TABLES = ("eb_verifications", "eb_receipts", "eb_checkpoints")


def checkpoint(
    checkpoint_id: str,
    *,
    depends_on: tuple[str, ...] = (),
    operation_id: str | None = None,
    output: object = None,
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
        {"result": checkpoint_id} if output is None else output,
        PolicyBinding("policy", "1", consequential=True),
        depends_on=depends_on,
        operation_id=operation_id,
    )


def commit(store: SQLiteStore, cp: Checkpoint, **kwargs: object) -> ReplayStatus | None:
    result = verify_checkpoint(cp)
    assert result.action is ActionDecision.ALLOW
    return store.commit_bundle(cp, result, **kwargs)  # type: ignore[arg-type]


def raw_execute(path: Path, sql: str, params: tuple[object, ...] = ()) -> None:
    """Edit the database outside SQLiteStore, as an attacker or a broken tool would."""
    connection = sqlite3.connect(path)
    try:
        connection.execute(sql, params)
        connection.commit()
    finally:
        connection.close()


def row_count(path: Path, table: str) -> int:
    connection = sqlite3.connect(path)
    try:
        return int(connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
    finally:
        connection.close()


# Row: "Receipt/verification row missing | recovery-state load fails closed; state is not
# reusable". tests/test_persistence.py deletes only the verification row; this covers the
# receipt row.
def test_missing_receipt_row_fails_closed_and_is_not_reusable(tmp_path: Path) -> None:
    path = tmp_path / "missing-receipt.db"
    with SQLiteStore(path) as store:
        commit(store, checkpoint("cp"))

    raw_execute(path, "DELETE FROM eb_receipts WHERE checkpoint_id = 'cp'")
    assert row_count(path, "eb_receipts") == 0
    assert row_count(path, "eb_verifications") == 1

    with SQLiteStore(path) as reopened:
        graph = reopened.load_graph()
        assert graph.checkpoint_ids == ("cp",)
        with pytest.raises(PersistenceIntegrityError, match="missing receipt or verification"):
            reopened.load_verification("cp")
        with pytest.raises(PersistenceIntegrityError, match="missing receipt or verification"):
            reopened.load_recovery_state()

    plan = plan_recovery(graph, {}, verification={}, consequential={"cp"})
    assert plan.reusable == ()
    assert plan.requires_verification == ("cp",)
    assert plan.blocked == ("cp",)


# Row: "Replay record survives restart, but the matching bundle is missing/different |
# bundle replay fails with persistence integrity error". Existing tests cover a replay id
# written by plain apply_operation (never had a bundle) and a different bundle without a
# restart; this covers a committed bundle whose rows are later deleted, across a restart.
def test_replay_record_with_deleted_bundle_fails_closed_after_restart(tmp_path: Path) -> None:
    path = tmp_path / "replay-bundle-missing.db"
    cp = checkpoint("cp", operation_id="op")
    with SQLiteStore(path) as store:
        assert commit(store, cp, operation_id="op", operation_payload={"p": 1}) is (
            ReplayStatus.APPLIED
        )

    for table in BUNDLE_TABLES:
        raw_execute(path, f"DELETE FROM {table} WHERE checkpoint_id = 'cp'")
    assert row_count(path, "eb_replay") == 1

    with SQLiteStore(path) as reopened:
        with pytest.raises(PersistenceIntegrityError, match="bundle is missing or different"):
            commit(reopened, cp, operation_id="op", operation_payload={"p": 1})
        # The failed replay must not silently re-create the bundle.
        assert reopened.load_checkpoint("cp") is None
        assert reopened.load_graph().checkpoint_ids == ()
    assert row_count(path, "eb_replay") == 1


def test_replay_record_with_different_bundle_fails_closed_after_restart(tmp_path: Path) -> None:
    path = tmp_path / "replay-bundle-different.db"
    original = checkpoint("cp", operation_id="op")
    changed = checkpoint("cp", operation_id="op", output={"result": "changed"})
    original_result = verify_checkpoint(original)
    with SQLiteStore(path) as store:
        store.commit_bundle(original, original_result, operation_id="op", operation_payload={})

    with SQLiteStore(path) as reopened:
        with pytest.raises(PersistenceIntegrityError, match="bundle is missing or different"):
            commit(reopened, changed, operation_id="op", operation_payload={})
        assert reopened.load_checkpoint("cp") == original
        assert reopened.load_verification("cp") == original_result


# Row: "Graph cycle | construction/reconstruction fails". tests/test_graph_recovery.py covers
# in-memory construction. SQLiteStore accepts a bundle whose dependency is not yet persisted
# (each bundle here is individually well bound), so two such bundles can form a cycle; this
# covers reconstruction of that state after a restart.
def test_persisted_dependency_cycle_fails_reconstruction(tmp_path: Path) -> None:
    path = tmp_path / "cycle.db"
    with SQLiteStore(path) as store:
        commit(store, checkpoint("a", depends_on=("b",)))
        commit(store, checkpoint("b", depends_on=("a",)))
        # Each bundle still verifies on its own; only the graph is invalid.
        assert store.load_verification("a") is not None
        assert store.load_verification("b") is not None

    with SQLiteStore(path) as reopened:
        with pytest.raises(PersistenceIntegrityError, match="dependency graph is invalid"):
            reopened.load_graph()
        with pytest.raises(PersistenceIntegrityError, match="dependency graph is invalid"):
            reopened.load_recovery_state()


def test_persisted_self_dependency_fails_reconstruction(tmp_path: Path) -> None:
    path = tmp_path / "self-cycle.db"
    with SQLiteStore(path) as store:
        commit(store, checkpoint("a", depends_on=("a",)))

    with SQLiteStore(path) as reopened:
        with pytest.raises(PersistenceIntegrityError, match="dependency graph is invalid"):
            reopened.load_recovery_state()
