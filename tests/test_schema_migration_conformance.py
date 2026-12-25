"""Provider migration conformance for the frozen schema-version-1 store (ROADMAP, SPEC §9.4).

``tests/test_persistence_schema_v1.py`` shows that the current SQLite reader loads the frozen
``conformance/persistence-v1/store-v1.sql`` with identical digests. This module takes the next
step: it *migrates* that store into another ``PersistenceStore`` through the public protocol
only (``load_recovery_state``/``load_checkpoint`` on the source, ``commit_bundle``/
``apply_operation`` on the target). It then checks the target against the same manifest:
checkpoint and verification digests, receipts, actions, topological order, recovery plans and
replay semantics stay byte-stable.

Targets: a fresh SQLite file (whose dump must equal the frozen fixture byte for byte) and the
dict-backed reference provider from ``tests/test_persistence_conformance.py``, which shares no
code with SQLite.

Pinned limitation (semantics unchanged): the protocol has no way to export replay state, and
SQLite stores only payload *digests*. A migration that uses only the protocol therefore needs
the original operation payloads from the caller. Without them, a source-applied operation is
reported ``APPLIED`` again on the target. Register row M1.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

import pytest
from test_persistence_conformance import DictHarness
from test_persistence_schema_v1 import CHECKPOINT_IDS, MANIFEST, SQL_TEXT, builder

from evidencebound import (
    InvalidationReason,
    PersistenceIntegrityError,
    PersistenceStore,
    ReplayConflict,
    ReplayStatus,
    canonical_bytes,
    checkpoint_digest,
    plan_recovery,
    verify_verification_receipt,
)
from evidencebound.providers.sqlite import SQLiteStore

REPLAY_PAYLOADS: dict[str, Any] = {
    operation_id: entry["payload"] for operation_id, entry in MANIFEST["replay"].items()
}


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def migrate(
    source: PersistenceStore,
    target: PersistenceStore,
    replay_payloads: Mapping[str, Any] | None,
) -> dict[str, ReplayStatus | None]:
    """Copy every bundle (and, given payloads, every replay record) from source to target.

    Everything is loaded and binding-checked before the first write, so a source that fails
    closed leaves the target untouched. Bundles go in topological order, parents first.
    """
    graph, verification = source.load_recovery_state()
    bundles = []
    for checkpoint_id in graph.topological_order():
        checkpoint = source.load_checkpoint(checkpoint_id)
        if checkpoint is None:
            raise PersistenceIntegrityError(checkpoint_id)
        bundles.append((checkpoint, verification[checkpoint_id]))

    statuses: dict[str, ReplayStatus | None] = {}
    bundle_ops = set()
    for checkpoint, result in bundles:
        operation_id = checkpoint.operation_id
        payload = None
        if operation_id is not None:
            bundle_ops.add(operation_id)
            if replay_payloads is not None:
                payload = replay_payloads[operation_id]
        statuses[checkpoint.checkpoint_id] = target.commit_bundle(
            checkpoint, result, operation_id=operation_id, operation_payload=payload
        )
    if replay_payloads is not None:
        for operation_id in sorted(set(replay_payloads) - bundle_ops):
            statuses[operation_id] = target.apply_operation(
                operation_id, replay_payloads[operation_id]
            )
    return statuses


@pytest.fixture
def source(tmp_path: Path) -> Iterator[SQLiteStore]:
    path = tmp_path / "source-v1.sqlite3"
    builder.load_sql(SQL_TEXT, path)
    with SQLiteStore(path) as opened:
        yield opened


def _dump(path: Path) -> str:
    connection = sqlite3.connect(path)
    try:
        return str(builder.dump_sql(connection))
    finally:
        connection.close()


def _assert_matches_manifest(store: PersistenceStore) -> None:
    graph, verification = store.load_recovery_state()
    assert graph.checkpoint_ids == tuple(CHECKPOINT_IDS)
    assert list(graph.topological_order()) == MANIFEST["topological_order"]
    assert sorted(verification) == CHECKPOINT_IDS
    for checkpoint_id in CHECKPOINT_IDS:
        expected = MANIFEST["checkpoints"][checkpoint_id]
        checkpoint = store.load_checkpoint(checkpoint_id)
        result = store.load_verification(checkpoint_id)
        assert checkpoint is not None and result is not None
        assert checkpoint_digest(checkpoint) == expected["checkpoint_digest"]
        assert _sha256(canonical_bytes(checkpoint.to_dict())) == expected["checkpoint_sha256"]
        assert checkpoint.operation_id == expected["operation_id"]
        assert result.receipt.to_dict() == expected["receipt"]
        assert result.receipt.verification_digest == expected["verification_digest"]
        assert _sha256(canonical_bytes(result.to_dict())) == expected["verification_sha256"]
        assert result.action.value == expected["action"]
        assert result.integrity.value == expected["integrity"]
        assert result.applicability.value == expected["applicability"]
        assert verify_verification_receipt(result, checkpoint)
    for case in MANIFEST["recovery_cases"]:
        invalidations = {
            key: InvalidationReason(value) for key, value in case["invalidations"].items()
        }
        plan = plan_recovery(
            graph,
            invalidations,
            verification=verification,
            consequential=set(case["consequential"]),
        )
        assert json.loads(json.dumps(plan.to_dict())) == case["plan"], case["invalidations"]


def _assert_replay_preserved(store: PersistenceStore) -> None:
    for operation_id, payload in REPLAY_PAYLOADS.items():
        assert store.apply_operation(operation_id, payload) is ReplayStatus.ALREADY_APPLIED
        with pytest.raises(ReplayConflict):
            store.apply_operation(operation_id, {"different": operation_id})


# --------------------------------------------------------------------------- SQLite -> SQLite


def test_sqlite_to_fresh_sqlite_migration_is_byte_identical(
    source: SQLiteStore, tmp_path: Path
) -> None:
    target_path = tmp_path / "target.sqlite3"
    with SQLiteStore(target_path) as target:
        statuses = migrate(source, target, REPLAY_PAYLOADS)
    assert statuses == {
        **{
            cid: None
            for cid in CHECKPOINT_IDS
            if MANIFEST["checkpoints"][cid]["operation_id"] is None
        },
        "decision": ReplayStatus.APPLIED,
        "source": ReplayStatus.APPLIED,
        "op-plain": ReplayStatus.APPLIED,
    }
    assert _dump(target_path) == SQL_TEXT


def test_migrated_sqlite_store_matches_manifest_after_reopen(
    source: SQLiteStore, tmp_path: Path
) -> None:
    target_path = tmp_path / "target.sqlite3"
    with SQLiteStore(target_path) as target:
        migrate(source, target, REPLAY_PAYLOADS)
    with SQLiteStore(target_path) as reopened:
        _assert_matches_manifest(reopened)
        _assert_replay_preserved(reopened)


def test_migration_does_not_modify_the_source(source: SQLiteStore, tmp_path: Path) -> None:
    with SQLiteStore(tmp_path / "target.sqlite3") as target:
        migrate(source, target, REPLAY_PAYLOADS)
    source.close()
    assert _dump(tmp_path / "source-v1.sqlite3") == SQL_TEXT


def test_repeating_the_migration_is_a_replay_not_a_rewrite(
    source: SQLiteStore, tmp_path: Path
) -> None:
    target_path = tmp_path / "target.sqlite3"
    with SQLiteStore(target_path) as target:
        migrate(source, target, REPLAY_PAYLOADS)
        again = migrate(source, target, REPLAY_PAYLOADS)
    assert {key for key, status in again.items() if status is not None} == {
        "decision",
        "source",
        "op-plain",
    }
    assert all(
        status is ReplayStatus.ALREADY_APPLIED for status in again.values() if status is not None
    )
    assert _dump(target_path) == SQL_TEXT


# --------------------------------------------------------------------------- SQLite -> dict


def test_sqlite_to_reference_provider_migration_matches_manifest(source: SQLiteStore) -> None:
    harness = DictHarness()
    target = harness.open()
    migrate(source, target, REPLAY_PAYLOADS)
    harness.close(target)
    reopened = harness.open()
    _assert_matches_manifest(reopened)
    _assert_replay_preserved(reopened)


def test_round_trip_sqlite_to_reference_and_back_is_byte_identical(
    source: SQLiteStore, tmp_path: Path
) -> None:
    harness = DictHarness()
    middle = harness.open()
    migrate(source, middle, REPLAY_PAYLOADS)
    back_path = tmp_path / "back.sqlite3"
    with SQLiteStore(back_path) as back:
        migrate(middle, back, REPLAY_PAYLOADS)
    assert _dump(back_path) == SQL_TEXT


# --------------------------------------------------------------------------- fail closed


def test_tampered_source_fails_closed_before_any_write(tmp_path: Path) -> None:
    path = tmp_path / "tampered.sqlite3"
    builder.load_sql(SQL_TEXT, path)
    connection = sqlite3.connect(path)
    try:
        with connection:
            row = connection.execute(
                "SELECT payload FROM eb_verifications WHERE checkpoint_id = 'review'"
            ).fetchone()
            assert row is not None and '"REVIEW_REQUIRED"' in row[0]
            connection.execute(
                "UPDATE eb_verifications SET payload = ? WHERE checkpoint_id = 'review'",
                (row[0].replace('"REVIEW_REQUIRED"', '"ALLOW"'),),
            )
    finally:
        connection.close()

    harness = DictHarness()
    target = harness.open()
    with SQLiteStore(path) as tampered, pytest.raises(PersistenceIntegrityError):
        migrate(tampered, target, REPLAY_PAYLOADS)
    assert harness.open().load_graph().checkpoint_ids == ()


def test_migration_with_a_wrong_replay_payload_is_rejected_by_the_target(
    source: SQLiteStore, tmp_path: Path
) -> None:
    """A wrong payload is not detectable on the source (it keeps only digests).

    The target records the wrong digest, so a later honest retry of that operation conflicts.
    """
    wrong = {**REPLAY_PAYLOADS, "op-plain": {"forged": True}}
    with SQLiteStore(tmp_path / "target.sqlite3") as target:
        migrate(source, target, wrong)
        with pytest.raises(ReplayConflict):
            target.apply_operation("op-plain", REPLAY_PAYLOADS["op-plain"])


# --------------------------------------------------------------------------- M1 (pinned)


@pytest.mark.parametrize("target_kind", ["sqlite", "reference"])
def test_pinned_m1_protocol_only_migration_loses_plain_replay_state(
    source: SQLiteStore, tmp_path: Path, target_kind: str
) -> None:
    """Without the caller's payloads, a plain operation applied on the source is new again.

    Bundle operations cannot be migrated without their payloads either: ``commit_bundle``
    with an ``operation_id`` and no payload records the digest of ``None``, so the honest
    payload then conflicts. The checkpoints and verification results still migrate intact.
    """
    if target_kind == "sqlite":
        target: PersistenceStore = SQLiteStore(tmp_path / "target.sqlite3")
    else:
        target = DictHarness().open()
    migrate(source, target, None)
    _assert_matches_manifest(target)

    # Source: the plain operation is known.
    assert source.apply_operation("op-plain", REPLAY_PAYLOADS["op-plain"]) is (
        ReplayStatus.ALREADY_APPLIED
    )
    # Target: it is applied a second time.
    assert target.apply_operation("op-plain", REPLAY_PAYLOADS["op-plain"]) is ReplayStatus.APPLIED
    # Bundle operations were recorded with the digest of ``None``: the honest payload conflicts.
    for operation_id in ("op-decision", "op-source"):
        with pytest.raises(ReplayConflict):
            target.apply_operation(operation_id, REPLAY_PAYLOADS[operation_id])
    if isinstance(target, SQLiteStore):
        target.close()
