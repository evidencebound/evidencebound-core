"""SQLite fault-injection matrix (night plan T5, refs #80).

Two families of checks against the reference ``SQLiteStore``:

1. Crash matrix: every ``SQLiteCrashPoint`` x every bundle shape. A crash
   before commit must leave every table byte-identical to its pre-call state
   (zero new rows on a fresh store, prior rows untouched otherwise), the same
   connection must stay usable, and a reopened store must accept the bundle.
   A crash after commit must leave the complete bundle and replay state.
2. Corruption matrix: after a clean commit, every trust-bearing column of
   every row is corrupted one field at a time (each JSON leaf value, each JSON
   key removal, raw text damage, row keys, record versions, schema metadata).
   A reopened store must then fail closed with a documented persistence error,
   or yield a non-ALLOW result, or yield records identical to the originals
   (the corruption had no semantic effect). It must never yield an ALLOW for
   content that differs from what was verified.

Scope limit: these are single-field corruptions. Receipts in the SQLite store
are unsigned, so a writer who rewrites checkpoint, receipt and verification
rows consistently is out of scope here (see docs/SIGNED_RECEIPTS.md).
"""
from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from evidencebound import (
    ActionDecision,
    Checkpoint,
    EvidenceRecord,
    PersistenceIntegrityError,
    PolicyBinding,
    ProvenanceRecord,
    ReplayConflict,
    ReplayStatus,
    UnsupportedPersistenceSchema,
    VerificationResult,
    plan_recovery,
    verify_checkpoint,
)
from evidencebound.providers.sqlite import SQLiteCrashPoint, SQLiteStore

TABLES = ("eb_metadata", "eb_checkpoints", "eb_receipts", "eb_verifications", "eb_replay")
OPERATION_PAYLOAD = {"request": "cp"}


class InjectedCrash(RuntimeError):
    pass


def make_checkpoint(
    checkpoint_id: str,
    *,
    depends_on: tuple[str, ...] = (),
    operation_id: str | None = None,
    output: str | None = None,
    refuted: bool = False,
) -> Checkpoint:
    evidence = EvidenceRecord(
        f"e-{checkpoint_id}",
        {"value": checkpoint_id},
        ProvenanceRecord("test", f"urn:test:{checkpoint_id}"),
        explicitly_refuted=refuted,
    )
    return Checkpoint(
        checkpoint_id,
        "agent",
        (evidence,),
        {"result": output or checkpoint_id},
        PolicyBinding("policy", "1"),
        depends_on=depends_on,
        operation_id=operation_id,
    )


def snapshot(path: Path) -> dict[str, list[tuple[Any, ...]]]:
    connection = sqlite3.connect(path)
    try:
        return {
            table: sorted(connection.execute(f"SELECT * FROM {table}").fetchall())
            for table in TABLES
        }
    finally:
        connection.close()


# ---------------------------------------------------------------------------
# 1. Crash matrix
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Shape:
    name: str
    prerequisites: tuple[Checkpoint, ...]
    target: Checkpoint
    with_replay: bool


SHAPES = (
    Shape("standalone", (), make_checkpoint("cp"), with_replay=False),
    Shape("replay", (), make_checkpoint("cp", operation_id="op-cp"), with_replay=True),
    Shape(
        "dependent",
        (make_checkpoint("root"),),
        make_checkpoint("cp", depends_on=("root",)),
        with_replay=False,
    ),
    Shape(
        "dependent_replay",
        (make_checkpoint("root"),),
        make_checkpoint("cp", depends_on=("root",), operation_id="op-cp"),
        with_replay=True,
    ),
    Shape(
        "overwrite",
        (make_checkpoint("cp", output="v1"),),
        make_checkpoint("cp", output="v2"),
        with_replay=False,
    ),
)

BUNDLE_ORDER = (
    SQLiteCrashPoint.BEFORE_CHECKPOINT_WRITE,
    SQLiteCrashPoint.AFTER_CHECKPOINT_WRITE,
    SQLiteCrashPoint.BEFORE_RECEIPT_WRITE,
    SQLiteCrashPoint.AFTER_RECEIPT_WRITE,
    SQLiteCrashPoint.AFTER_VERIFICATION_WRITE,
)
REPLAY_ORDER = (SQLiteCrashPoint.BEFORE_REPLAY_WRITE, SQLiteCrashPoint.AFTER_REPLAY_WRITE)


def expected_fired(shape: Shape) -> tuple[SQLiteCrashPoint, ...]:
    replay = REPLAY_ORDER if shape.with_replay else ()
    return BUNDLE_ORDER + replay + (SQLiteCrashPoint.AFTER_COMMIT,)


def commit_target(store: SQLiteStore, shape: Shape) -> ReplayStatus | None:
    result = verify_checkpoint(shape.target)
    assert result.action is ActionDecision.ALLOW
    if shape.with_replay:
        return store.commit_bundle(
            shape.target,
            result,
            operation_id=shape.target.operation_id,
            operation_payload=OPERATION_PAYLOAD,
        )
    return store.commit_bundle(shape.target, result)


def prepare(path: Path, shape: Shape) -> None:
    with SQLiteStore(path) as store:
        for prerequisite in shape.prerequisites:
            store.commit_bundle(prerequisite, verify_checkpoint(prerequisite))


def assert_target_loaded(store: SQLiteStore, shape: Shape) -> None:
    graph, verification = store.load_recovery_state()
    assert graph.get(shape.target.checkpoint_id) == shape.target
    assert verification[shape.target.checkpoint_id] == verify_checkpoint(shape.target)
    for prerequisite in shape.prerequisites:
        if prerequisite.checkpoint_id != shape.target.checkpoint_id:
            assert graph.get(prerequisite.checkpoint_id) == prerequisite


def test_every_crash_point_is_reachable_in_some_shape() -> None:
    fired = {point for shape in SHAPES for point in expected_fired(shape)}
    assert fired == set(SQLiteCrashPoint)


@pytest.mark.parametrize("shape", SHAPES, ids=lambda shape: shape.name)
def test_fault_points_fire_in_documented_order(tmp_path: Path, shape: Shape) -> None:
    path = tmp_path / "order.db"
    prepare(path, shape)
    fired: list[SQLiteCrashPoint] = []
    with SQLiteStore(path, fault_injector=fired.append) as store:
        commit_target(store, shape)
    assert tuple(fired) == expected_fired(shape)


@pytest.mark.parametrize("point", list(SQLiteCrashPoint), ids=lambda point: point.value)
@pytest.mark.parametrize("shape", SHAPES, ids=lambda shape: shape.name)
def test_crash_matrix(tmp_path: Path, shape: Shape, point: SQLiteCrashPoint) -> None:
    path = tmp_path / "crash.db"
    prepare(path, shape)
    before = snapshot(path)

    fired: list[SQLiteCrashPoint] = []

    def inject(current: SQLiteCrashPoint) -> None:
        fired.append(current)
        if current is point:
            raise InjectedCrash(current.value)

    reachable = point in expected_fired(shape)
    store = SQLiteStore(path, fault_injector=inject)
    try:
        if reachable:
            with pytest.raises(InjectedCrash):
                commit_target(store, shape)
            assert fired[-1] is point
        else:
            commit_target(store, shape)
            assert point not in fired
    finally:
        store.close()

    after = snapshot(path)
    if reachable and point is not SQLiteCrashPoint.AFTER_COMMIT:
        # Pre-commit crash: no table changed at all.
        assert after == before
        if not shape.prerequisites:
            assert all(rows == [] for table, rows in after.items() if table != "eb_metadata")
        with SQLiteStore(path) as reopened:
            graph, _ = reopened.load_recovery_state()
            assert graph.checkpoint_ids == tuple(
                sorted(cp.checkpoint_id for cp in shape.prerequisites)
            )
            for prerequisite in shape.prerequisites:
                assert graph.get(prerequisite.checkpoint_id) == prerequisite
            # The interrupted bundle can be committed cleanly after restart.
            status = commit_target(reopened, shape)
            assert status is (ReplayStatus.APPLIED if shape.with_replay else None)
            assert_target_loaded(reopened, shape)
    else:
        # Committed (crash after commit, or crash point not on this path).
        assert after != before
        with SQLiteStore(path) as reopened:
            assert_target_loaded(reopened, shape)
            status = commit_target(reopened, shape)
            assert status is (ReplayStatus.ALREADY_APPLIED if shape.with_replay else None)
            assert snapshot(path) == after


PRE_COMMIT_CASES = [
    pytest.param(shape, point, id=f"{shape.name}-{point.value}")
    for shape in SHAPES
    for point in expected_fired(shape)
    if point is not SQLiteCrashPoint.AFTER_COMMIT
]


@pytest.mark.parametrize(("shape", "point"), PRE_COMMIT_CASES)
def test_same_connection_is_usable_after_pre_commit_crash(
    tmp_path: Path, shape: Shape, point: SQLiteCrashPoint
) -> None:
    path = tmp_path / "same-connection.db"
    prepare(path, shape)
    armed = [True]

    def inject(current: SQLiteCrashPoint) -> None:
        if armed[0] and current is point:
            armed[0] = False
            raise InjectedCrash(current.value)

    with SQLiteStore(path, fault_injector=inject) as store:
        with pytest.raises(InjectedCrash):
            commit_target(store, shape)
        status = commit_target(store, shape)
        assert status is (ReplayStatus.APPLIED if shape.with_replay else None)
        assert_target_loaded(store, shape)


@pytest.mark.parametrize("point", list(SQLiteCrashPoint), ids=lambda point: point.value)
def test_apply_operation_crash_matrix(tmp_path: Path, point: SQLiteCrashPoint) -> None:
    path = tmp_path / "apply.db"
    with SQLiteStore(path):
        pass
    before = snapshot(path)
    reachable = point in REPLAY_ORDER + (SQLiteCrashPoint.AFTER_COMMIT,)

    def inject(current: SQLiteCrashPoint) -> None:
        if current is point:
            raise InjectedCrash(current.value)

    store = SQLiteStore(path, fault_injector=inject)
    try:
        if reachable:
            with pytest.raises(InjectedCrash):
                store.apply_operation("op", {"x": 1})
        else:
            assert store.apply_operation("op", {"x": 1}) is ReplayStatus.APPLIED
    finally:
        store.close()

    committed = not reachable or point is SQLiteCrashPoint.AFTER_COMMIT
    assert (snapshot(path) != before) is committed
    with SQLiteStore(path) as reopened:
        expected = ReplayStatus.ALREADY_APPLIED if committed else ReplayStatus.APPLIED
        assert reopened.apply_operation("op", {"x": 1}) is expected
        with pytest.raises(ReplayConflict):
            reopened.apply_operation("op", {"x": 2})


# ---------------------------------------------------------------------------
# 2. Corruption matrix
# ---------------------------------------------------------------------------

ROOT = make_checkpoint("root")
CHILD = make_checkpoint("child", depends_on=("root",), operation_id="op-child")
REFUTED = make_checkpoint("refuted", refuted=True)
ORIGINALS: dict[str, Checkpoint] = {cp.checkpoint_id: cp for cp in (ROOT, CHILD, REFUTED)}
ORIGINAL_RESULTS: dict[str, VerificationResult] = {
    key: verify_checkpoint(cp) for key, cp in ORIGINALS.items()
}
DOCUMENTED_ERRORS = (PersistenceIntegrityError, UnsupportedPersistenceSchema)


@dataclass(frozen=True)
class Corruption:
    label: str
    sql: str
    params: tuple[Any, ...]


@pytest.fixture(scope="module")
def baseline(tmp_path_factory: pytest.TempPathFactory) -> Path:
    assert ORIGINAL_RESULTS["root"].action is ActionDecision.ALLOW
    assert ORIGINAL_RESULTS["child"].action is ActionDecision.ALLOW
    assert ORIGINAL_RESULTS["refuted"].action is not ActionDecision.ALLOW
    path = tmp_path_factory.mktemp("baseline") / "baseline.db"
    with SQLiteStore(path) as store:
        store.commit_bundle(ROOT, ORIGINAL_RESULTS["root"])
        store.commit_bundle(
            CHILD,
            ORIGINAL_RESULTS["child"],
            operation_id="op-child",
            operation_payload=OPERATION_PAYLOAD,
        )
        store.commit_bundle(REFUTED, ORIGINAL_RESULTS["refuted"])
    return path


def _mutate_leaf(value: Any) -> list[Any]:
    if isinstance(value, bool):
        return [not value, None, str(value).lower()]
    if isinstance(value, int):
        return [value + 1, str(value)]
    if isinstance(value, str):
        mutated = [value + "x", "", None]
        if value.isupper():
            mutated.append(value.lower())
        return mutated
    if value is None:
        return ["x", False]
    return []


def _walk(value: Any, path: tuple[Any, ...] = ()) -> Iterator[tuple[tuple[Any, ...], Any]]:
    yield path, value
    if isinstance(value, dict):
        for key, child in value.items():
            yield from _walk(child, path + (key,))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from _walk(child, path + (index,))


def _set(document: Any, path: tuple[Any, ...], new: Any) -> Any:
    copy = json.loads(json.dumps(document))
    target = copy
    for step in path[:-1]:
        target = target[step]
    target[path[-1]] = new
    return copy


def _delete(document: Any, path: tuple[Any, ...]) -> Any:
    copy = json.loads(json.dumps(document))
    target = copy
    for step in path[:-1]:
        target = target[step]
    del target[path[-1]]
    return copy


def _dump(document: Any) -> str:
    return json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def payload_mutations(text: str) -> Iterator[tuple[str, str]]:
    document = json.loads(text)
    for path, value in _walk(document):
        if path and not isinstance(value, (dict, list)):
            for new in _mutate_leaf(value):
                yield f"{path}={new!r}", _dump(_set(document, path, new))
        if path:
            yield f"del {path}", _dump(_delete(document, path))
        if isinstance(value, list) and value:
            yield f"{path} append dup", _dump(_set(document, path, value + [value[0]]))
            yield f"{path}=[]", _dump(_set(document, path, []))
    # Raw text damage.
    yield "truncated", text[:-1]
    yield "empty", ""
    yield "null", "null"
    yield "array", "[]"
    yield "not-json", "{not json"


def corruptions(baseline: Path) -> list[Corruption]:
    connection = sqlite3.connect(baseline)
    found: list[Corruption] = []
    try:
        for table in ("eb_checkpoints", "eb_receipts", "eb_verifications"):
            rows = connection.execute(
                f"SELECT checkpoint_id, record_version, payload FROM {table}"
            ).fetchall()
            for checkpoint_id, record_version, payload in rows:
                where = f"WHERE checkpoint_id = '{checkpoint_id}'"
                other = "root" if checkpoint_id != "root" else "child"
                for new_key in (checkpoint_id + "x", "", other):
                    found.append(
                        Corruption(
                            f"{table}[{checkpoint_id}].checkpoint_id={new_key!r}",
                            f"UPDATE OR REPLACE {table} SET checkpoint_id = ? {where}",
                            (new_key,),
                        )
                    )
                for new_version in ("2", "0", "", record_version + " "):
                    found.append(
                        Corruption(
                            f"{table}[{checkpoint_id}].record_version={new_version!r}",
                            f"UPDATE {table} SET record_version = ? {where}",
                            (new_version,),
                        )
                    )
                for label, new_payload in payload_mutations(payload):
                    if new_payload == payload:
                        continue
                    found.append(
                        Corruption(
                            f"{table}[{checkpoint_id}].payload {label}",
                            f"UPDATE {table} SET payload = ? {where}",
                            (new_payload,),
                        )
                    )
                found.append(
                    Corruption(
                        f"{table}[{checkpoint_id}] row deleted",
                        f"DELETE FROM {table} {where}",
                        (),
                    )
                )
        for new_value in ("2", "0", "", "1 "):
            found.append(
                Corruption(
                    f"eb_metadata.schema_version={new_value!r}",
                    "UPDATE eb_metadata SET value = ? WHERE key = 'schema_version'",
                    (new_value,),
                )
            )
        found.append(
            Corruption(
                "eb_metadata.schema_version row deleted",
                "DELETE FROM eb_metadata WHERE key = 'schema_version'",
                (),
            )
        )
    finally:
        connection.close()
    return found


def apply_corruption(baseline: Path, target: Path, corruption: Corruption) -> None:
    source = sqlite3.connect(baseline)
    destination = sqlite3.connect(target)
    try:
        source.backup(destination)
        destination.execute(corruption.sql, corruption.params)
        destination.commit()
    finally:
        source.close()
        destination.close()


Outcome = str


def observe(path: Path) -> Outcome:
    """Classify the reopened store: fail_closed, no_effect, or non_allow_change.

    Raises AssertionError if any loaded checkpoint yields an ALLOW result whose
    checkpoint or verification differs from what was originally verified.
    """
    try:
        with SQLiteStore(path) as store:
            graph, verification = store.load_recovery_state()
    except DOCUMENTED_ERRORS:
        return "fail_closed"
    identical = set(graph.checkpoint_ids) == set(ORIGINALS)
    for checkpoint_id, result in verification.items():
        loaded = graph.get(checkpoint_id)
        same = (
            checkpoint_id in ORIGINALS
            and loaded == ORIGINALS[checkpoint_id]
            and result == ORIGINAL_RESULTS[checkpoint_id]
        )
        identical = identical and same
        if result.action is ActionDecision.ALLOW:
            assert same, f"corruption produced an ALLOW for altered state of {checkpoint_id!r}"
    if identical:
        return "no_effect"
    # Any surviving altered state must not be reusable as ALLOW for recovery.
    plan = plan_recovery(graph, {}, verification=verification, consequential=set(verification))
    for checkpoint_id in plan.reusable:
        assert graph.get(checkpoint_id) == ORIGINALS.get(checkpoint_id)
        assert verification[checkpoint_id] == ORIGINAL_RESULTS.get(checkpoint_id)
    return "non_allow_change"


def test_corruption_matrix_never_yields_altered_allow(baseline: Path, tmp_path: Path) -> None:
    cases = corruptions(baseline)
    assert len(cases) > 200  # non-vacuous: every column of every row is mutated
    outcomes: dict[str, list[str]] = {}
    unexpected: list[str] = []
    for index, corruption in enumerate(cases):
        target = tmp_path / f"corrupt-{index}.db"
        apply_corruption(baseline, target, corruption)
        try:
            outcome = observe(target)
        except AssertionError as exc:
            unexpected.append(f"{corruption.label}: {exc}")
            continue
        except Exception as exc:  # undocumented exception class = not fail-closed contract
            unexpected.append(f"{corruption.label}: {type(exc).__name__}: {exc}")
            continue
        outcomes.setdefault(outcome, []).append(corruption.label)
    assert unexpected == []
    assert outcomes.get("fail_closed"), "matrix must exercise the fail-closed path"


@pytest.mark.parametrize(
    "corruption",
    [
        Corruption(
            "verification action of refuted rewritten to ALLOW",
            "UPDATE eb_verifications SET payload = json_set(payload, '$.action', 'ALLOW') "
            "WHERE checkpoint_id = 'refuted'",
            (),
        ),
        Corruption(
            "checkpoint output rewritten",
            "UPDATE eb_checkpoints SET payload = json_set(payload, '$.output.result', 'forged') "
            "WHERE checkpoint_id = 'child'",
            (),
        ),
        Corruption(
            "receipt checkpoint digest rewritten",
            "UPDATE eb_receipts SET payload = json_set(payload, '$.checkpoint_digest', "
            "'0000000000000000000000000000000000000000000000000000000000000000') "
            "WHERE checkpoint_id = 'root'",
            (),
        ),
        Corruption(
            "dependency edge removed",
            "UPDATE eb_checkpoints SET payload = json_set(payload, '$.depends_on', json('[]')) "
            "WHERE checkpoint_id = 'child'",
            (),
        ),
    ],
    ids=lambda corruption: corruption.label,
)
def test_targeted_trust_corruptions_fail_closed(
    baseline: Path, tmp_path: Path, corruption: Corruption
) -> None:
    target = tmp_path / "targeted.db"
    apply_corruption(baseline, target, corruption)
    assert observe(target) == "fail_closed"


def test_pinned_leaf_checkpoint_row_deletion_is_silent(baseline: Path, tmp_path: Path) -> None:
    """PINNED current behaviour (detection gap, not a trust bypass).

    Deleting the checkpoint row of a leaf (no dependants) is not reported: the
    receipt and verification rows stay behind as orphans, ``load_recovery_state``
    succeeds, and the checkpoint is simply absent, so it cannot be reused or
    allowed. Deleting a checkpoint that others depend on fails closed instead.
    Recorded for the owner; behaviour is unchanged.
    """
    target = tmp_path / "leaf-deleted.db"
    apply_corruption(
        baseline,
        target,
        Corruption("leaf row", "DELETE FROM eb_checkpoints WHERE checkpoint_id = 'child'", ()),
    )
    with SQLiteStore(target) as store:
        graph, verification = store.load_recovery_state()
        assert store.load_verification("child") is None
    assert "child" not in graph.checkpoint_ids and "child" not in verification
    orphans = snapshot(target)
    assert [row[0] for row in orphans["eb_receipts"]].count("child") == 1
    assert [row[0] for row in orphans["eb_verifications"]].count("child") == 1

    parent = tmp_path / "parent-deleted.db"
    apply_corruption(
        baseline,
        parent,
        Corruption("parent row", "DELETE FROM eb_checkpoints WHERE checkpoint_id = 'root'", ()),
    )
    assert observe(parent) == "fail_closed"


def test_replay_digest_corruption_fails_closed_as_conflict(baseline: Path, tmp_path: Path) -> None:
    target = tmp_path / "replay-digest.db"
    apply_corruption(
        baseline,
        target,
        Corruption(
            "replay digest",
            "UPDATE eb_replay SET payload_digest = payload_digest || 'x' "
            "WHERE operation_id = 'op-child'",
            (),
        ),
    )
    with SQLiteStore(target) as store:
        with pytest.raises(ReplayConflict):
            store.apply_operation("op-child", OPERATION_PAYLOAD)
        with pytest.raises(ReplayConflict):
            store.commit_bundle(
                CHILD,
                ORIGINAL_RESULTS["child"],
                operation_id="op-child",
                operation_payload=OPERATION_PAYLOAD,
            )


@pytest.mark.parametrize(
    "corruption",
    [
        Corruption(
            "replay operation_id renamed",
            "UPDATE eb_replay SET operation_id = 'op-other' WHERE operation_id = 'op-child'",
            (),
        ),
        Corruption(
            "replay row deleted",
            "DELETE FROM eb_replay WHERE operation_id = 'op-child'",
            (),
        ),
    ],
    ids=lambda corruption: corruption.label,
)
def test_pinned_replay_row_loss_reapplies_operation(
    baseline: Path, tmp_path: Path, corruption: Corruption
) -> None:
    """PINNED current behaviour (limitation, not a trust bypass).

    The replay table carries no integrity binding to the checkpoint rows, so
    losing or renaming a replay row is not detected: the original operation is
    reported APPLIED again instead of ALREADY_APPLIED. Checkpoint, receipt and
    verification state stay bound, and the re-applied bundle is identical, so
    no altered ALLOW results. Recorded for the owner; behaviour is unchanged.
    """
    target = tmp_path / "replay-loss.db"
    apply_corruption(baseline, target, corruption)
    assert observe(target) == "no_effect"
    with SQLiteStore(target) as store:
        status = store.commit_bundle(
            CHILD,
            ORIGINAL_RESULTS["child"],
            operation_id="op-child",
            operation_payload=OPERATION_PAYLOAD,
        )
        assert status is ReplayStatus.APPLIED
    assert observe(target) == "no_effect"

