"""Schema-version-1 golden database fixture and migration-boundary conformance (SPEC §9.4).

``conformance/persistence-v1/store-v1.sql`` is a frozen SQLite dump written by the
version-1 provider. ``manifest.json`` records the digests, actions, replay state and
recovery plans that the fixture must reproduce when loaded. The manifest, not the
current code, is the source of truth: a future release must keep loading this
fixture with identical results, and versions it does not know must fail closed.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import sqlite3
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from evidencebound import (
    CANONICALIZATION_VERSION,
    PERSISTED_RECORD_VERSION,
    PERSISTENCE_SCHEMA_VERSION,
    InvalidationReason,
    ReplayConflict,
    ReplayStatus,
    UnsupportedPersistenceSchema,
    canonical_bytes,
    checkpoint_digest,
    digest,
    plan_recovery,
    verify_verification_receipt,
)
from evidencebound.providers.sqlite import SQLiteStore

FIXTURE_DIR = Path(__file__).resolve().parents[1] / "conformance" / "persistence-v1"
SQL_PATH = FIXTURE_DIR / "store-v1.sql"
MANIFEST_PATH = FIXTURE_DIR / "manifest.json"
RECORD_TABLES = ("eb_checkpoints", "eb_receipts", "eb_verifications")
ALL_TABLES = ("eb_metadata", *RECORD_TABLES, "eb_replay")


def _load_builder() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "persistence_v1_build_fixture", FIXTURE_DIR / "build_fixture.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


builder = _load_builder()
MANIFEST: dict[str, Any] = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
SQL_TEXT = SQL_PATH.read_bytes().decode("utf-8")
CHECKPOINT_IDS = sorted(MANIFEST["checkpoints"])


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@pytest.fixture
def fixture_db(tmp_path: Path) -> Path:
    path = tmp_path / "v1.sqlite3"
    builder.load_sql(SQL_TEXT, path)
    return path


@pytest.fixture
def store(fixture_db: Path) -> Iterator[SQLiteStore]:
    with SQLiteStore(fixture_db) as opened:
        yield opened


def _dump(path: Path) -> str:
    connection = sqlite3.connect(path)
    try:
        return str(builder.dump_sql(connection))
    finally:
        connection.close()


def _mutate(path: Path, *statements: tuple[str, tuple[Any, ...]]) -> None:
    connection = sqlite3.connect(path)
    try:
        with connection:
            for sql, params in statements:
                cursor = connection.execute(sql, params)
                assert cursor.rowcount != 0 or sql.startswith("DROP"), sql
    finally:
        connection.close()


# --------------------------------------------------------------------------- fixture identity


def test_fixture_bytes_are_pinned_by_manifest() -> None:
    assert MANIFEST["fixture"] == SQL_PATH.name
    assert _sha256(SQL_PATH.read_bytes()) == MANIFEST["fixture_sha256"]
    assert b"\r\n" not in SQL_PATH.read_bytes()
    assert MANIFEST["persistence_schema_version"] == "1"
    assert MANIFEST["record_version"] == "1"
    assert MANIFEST["canonicalization_version"] == "EBCJ-1"


def test_fixture_targets_the_supported_versions() -> None:
    # If these move, the v1 fixture must still load (or the change needs an explicit,
    # tested migration); this test is the reminder, not permission to regenerate.
    assert PERSISTENCE_SCHEMA_VERSION == MANIFEST["persistence_schema_version"]
    assert PERSISTED_RECORD_VERSION == MANIFEST["record_version"]
    assert CANONICALIZATION_VERSION == MANIFEST["canonicalization_version"]


def test_fixture_covers_every_action_and_both_replay_paths() -> None:
    actions = {entry["action"] for entry in MANIFEST["checkpoints"].values()}
    assert actions == {"ALLOW", "BLOCK", "REVIEW_REQUIRED"}
    bundle_ops = {e["operation_id"] for e in MANIFEST["checkpoints"].values()} - {None}
    assert bundle_ops and set(MANIFEST["replay"]) - bundle_ops  # bundle and plain replay rows


def test_current_code_reproduces_the_frozen_fixture(tmp_path: Path) -> None:
    sql_text, manifest = builder.build(tmp_path)
    assert sql_text == SQL_TEXT
    assert builder.manifest_text(manifest) == MANIFEST_PATH.read_bytes().decode("utf-8")


def test_dump_roundtrip_is_byte_identical(fixture_db: Path) -> None:
    assert _dump(fixture_db) == SQL_TEXT


# --------------------------------------------------------------------------- v1 loads identically


def test_v1_fixture_loads_with_identical_digests(store: SQLiteStore) -> None:
    assert store.load_graph().checkpoint_ids == tuple(CHECKPOINT_IDS)
    for checkpoint_id in CHECKPOINT_IDS:
        expected = MANIFEST["checkpoints"][checkpoint_id]
        checkpoint = store.load_checkpoint(checkpoint_id)
        result = store.load_verification(checkpoint_id)
        assert checkpoint is not None and result is not None

        assert checkpoint_digest(checkpoint) == expected["checkpoint_digest"]
        assert _sha256(canonical_bytes(checkpoint.to_dict())) == expected["checkpoint_sha256"]
        assert checkpoint.operation_id == expected["operation_id"]

        assert result.receipt.to_dict() == expected["receipt"]
        assert result.receipt.checkpoint_digest == expected["checkpoint_digest"]
        assert result.receipt.verification_digest == expected["verification_digest"]
        assert _sha256(canonical_bytes(result.to_dict())) == expected["verification_sha256"]
        assert result.action.value == expected["action"]
        assert result.integrity.value == expected["integrity"]
        assert result.applicability.value == expected["applicability"]
        assert verify_verification_receipt(result, checkpoint)


def test_v1_fixture_recovery_state_and_plans_match_manifest(store: SQLiteStore) -> None:
    graph, verification = store.load_recovery_state()
    assert list(graph.topological_order()) == MANIFEST["topological_order"]
    assert sorted(verification) == CHECKPOINT_IDS
    assert len(MANIFEST["recovery_cases"]) >= 3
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


def test_v1_fixture_replay_state_survives(store: SQLiteStore) -> None:
    for operation_id, entry in MANIFEST["replay"].items():
        assert digest(entry["payload"], domain="operation") == entry["payload_digest"]
        assert store.apply_operation(operation_id, entry["payload"]) is ReplayStatus.ALREADY_APPLIED
        with pytest.raises(ReplayConflict):
            store.apply_operation(operation_id, {"different": operation_id})

    # Re-committing a persisted bundle with its original operation is a replay, not a rewrite.
    for checkpoint_id, expected in MANIFEST["checkpoints"].items():
        operation_id = expected["operation_id"]
        if operation_id is None:
            continue
        checkpoint = store.load_checkpoint(checkpoint_id)
        result = store.load_verification(checkpoint_id)
        assert checkpoint is not None and result is not None
        status = store.commit_bundle(
            checkpoint,
            result,
            operation_id=operation_id,
            operation_payload=MANIFEST["replay"][operation_id]["payload"],
        )
        assert status is ReplayStatus.ALREADY_APPLIED


def test_opening_and_loading_v1_does_not_rewrite_it(fixture_db: Path) -> None:
    with SQLiteStore(fixture_db) as opened:
        opened.load_recovery_state()
        for operation_id, entry in MANIFEST["replay"].items():
            opened.apply_operation(operation_id, entry["payload"])
    assert _dump(fixture_db) == SQL_TEXT


# --------------------------------------------------------------------------- unknown versions

Mutation = Callable[[Path], None]


def _set_metadata(value: str) -> Mutation:
    def apply(path: Path) -> None:
        _mutate(path, ("UPDATE eb_metadata SET value = ? WHERE key = 'schema_version'", (value,)))

    return apply


def _drop_table(table: str) -> Mutation:
    def apply(path: Path) -> None:
        _mutate(path, (f"DROP TABLE {table}", ()))

    return apply


OPEN_FAILURES: dict[str, Mutation] = {
    **{
        f"schema_version={value!r}": _set_metadata(value)
        for value in ("2", "0", "", "1.0", " 1", "01", "v1")
    },
    "schema_version row missing": lambda path: _mutate(
        path, ("DELETE FROM eb_metadata WHERE key = 'schema_version'", ())
    ),
    **{f"table {table} missing": _drop_table(table) for table in ALL_TABLES},
}


def _logical_content(path: Path) -> list[str]:
    connection = sqlite3.connect(path)
    try:
        return list(connection.iterdump())
    finally:
        connection.close()


def _journal_mode(path: Path) -> str:
    connection = sqlite3.connect(path)
    try:
        return str(connection.execute("PRAGMA journal_mode").fetchone()[0])
    finally:
        connection.close()


@pytest.mark.parametrize("name", sorted(OPEN_FAILURES))
def test_unknown_or_incomplete_schema_fails_closed_on_open(fixture_db: Path, name: str) -> None:
    OPEN_FAILURES[name](fixture_db)
    before = _logical_content(fixture_db)
    with pytest.raises(UnsupportedPersistenceSchema):
        SQLiteStore(fixture_db)
    # Refusal changes no schema or row: nothing is created, migrated or "repaired".
    assert _logical_content(fixture_db) == before


def test_pinned_refused_open_still_switches_journal_mode(fixture_db: Path) -> None:
    """PINNED current behaviour, not a requirement.

    ``SQLiteStore.__init__`` sets ``PRAGMA journal_mode = WAL`` before it checks the
    schema version, so a refused store file is left in WAL mode (file header bytes
    18-19 change) even though no table or row changes. Fixing this means checking the
    schema before the pragma; that is a provider change left to the owner.
    """
    _set_metadata("2")(fixture_db)
    assert _journal_mode(fixture_db) == "delete"
    with pytest.raises(UnsupportedPersistenceSchema):
        SQLiteStore(fixture_db)
    assert _journal_mode(fixture_db) == "wal"


@pytest.mark.parametrize("version", ["2", "0", "", "1.0"])
@pytest.mark.parametrize("table", RECORD_TABLES)
@pytest.mark.parametrize("checkpoint_id", CHECKPOINT_IDS)
def test_unknown_record_version_fails_closed_on_load(
    fixture_db: Path, table: str, checkpoint_id: str, version: str
) -> None:
    _mutate(
        fixture_db,
        (
            f"UPDATE {table} SET record_version = ? WHERE checkpoint_id = ?",
            (version, checkpoint_id),
        ),
    )
    with SQLiteStore(fixture_db) as opened:
        with pytest.raises(UnsupportedPersistenceSchema):
            opened.load_verification(checkpoint_id)
        with pytest.raises(UnsupportedPersistenceSchema):
            opened.load_recovery_state()
        if table == "eb_checkpoints":
            with pytest.raises(UnsupportedPersistenceSchema):
                opened.load_checkpoint(checkpoint_id)
            with pytest.raises(UnsupportedPersistenceSchema):
                opened.load_graph()
        else:
            # Only the affected record is refused; untouched records still load as pinned.
            for other in CHECKPOINT_IDS:
                if other == checkpoint_id:
                    continue
                result = opened.load_verification(other)
                assert result is not None
                assert result.action.value == MANIFEST["checkpoints"][other]["action"]


@pytest.mark.parametrize("checkpoint_id", CHECKPOINT_IDS)
def test_unknown_checkpoint_schema_version_fails_closed(
    fixture_db: Path, checkpoint_id: str
) -> None:
    connection = sqlite3.connect(fixture_db)
    try:
        (payload,) = connection.execute(
            "SELECT payload FROM eb_checkpoints WHERE checkpoint_id = ?", (checkpoint_id,)
        ).fetchone()
    finally:
        connection.close()
    assert payload.count('"schema_version":"1"') == 1
    _mutate(
        fixture_db,
        (
            "UPDATE eb_checkpoints SET payload = ? WHERE checkpoint_id = ?",
            (payload.replace('"schema_version":"1"', '"schema_version":"2"'), checkpoint_id),
        ),
    )
    with SQLiteStore(fixture_db) as opened:
        for load in (
            lambda: opened.load_checkpoint(checkpoint_id),
            lambda: opened.load_verification(checkpoint_id),
            opened.load_graph,
            opened.load_recovery_state,
        ):
            with pytest.raises(UnsupportedPersistenceSchema):
                load()


def test_v2_variant_of_whole_fixture_fails_closed(tmp_path: Path) -> None:
    """A store that is entirely "version 2" (metadata and every record) is refused."""
    path = tmp_path / "v2.sqlite3"
    v2_sql = SQL_TEXT.replace("VALUES('schema_version', '1')", "VALUES('schema_version', '2')")
    assert v2_sql != SQL_TEXT
    builder.load_sql(v2_sql, path)
    _mutate(path, *((f"UPDATE {table} SET record_version = '2'", ()) for table in RECORD_TABLES))
    with pytest.raises(UnsupportedPersistenceSchema, match="'2'"):
        SQLiteStore(path)
