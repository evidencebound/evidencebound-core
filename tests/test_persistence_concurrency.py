"""Concurrent access to one SQLite file (night plan T20, refs #80).

``docs/PERSISTENCE.md`` lists "concurrency or multi-process access" as not covered by the
conformance suite. This module covers it for the reference ``SQLiteStore``:

* Threads, each with its **own** ``SQLiteStore`` on the same file and released together by a
  barrier, race ``apply_operation`` and ``commit_bundle`` on one ``operation_id`` with equal and
  with different payloads, mixed plain/bundle, and on distinct IDs. There is never more than one
  ``APPLIED``; losers get ``ALREADY_APPLIED``, ``ReplayConflict`` or (bundle after a different
  bundle / plain op) ``PersistenceIntegrityError``; the persisted rows equal the single winner
  after reopen.
* A reader on a second store never sees a half-written bundle (WAL snapshot).
* A 4-subprocess variant races ``apply_operation`` across processes.
* Pinned observations, semantics unchanged (register rows K1 and K2,
  ``docs/findings/2026-12-16-sqlite-concurrency.md``):
  K1, a concurrent *first* open of a fresh file fails for the losers (schema creation is not
  one transaction, so a racer can see ``eb_metadata`` without its row); K2, lock contention is
  bounded only by Python's default 5 s ``sqlite3`` timeout and surfaces as a raw
  ``sqlite3.OperationalError``, not a ``PersistenceError``.

Limits: one machine, one filesystem (no network filesystems), CPython ``sqlite3``; thread and
process interleavings are sampled, not enumerated.
"""
from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import threading
import time
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from evidencebound import (
    Checkpoint,
    EvidenceRecord,
    PersistenceError,
    PersistenceIntegrityError,
    PolicyBinding,
    ProvenanceRecord,
    ReplayConflict,
    ReplayStatus,
    UnsupportedPersistenceSchema,
    VerificationResult,
    digest,
    verify_checkpoint,
)
from evidencebound.providers.sqlite import SQLiteCrashPoint, SQLiteStore

REPO = Path(__file__).resolve().parents[1]
THREADS = 8
ROUNDS = 12
TABLES = {"eb_metadata", "eb_checkpoints", "eb_receipts", "eb_verifications", "eb_replay"}

Outcome = object  # a ReplayStatus, None, or an exception class


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def make_bundle(
    checkpoint_id: str, operation_id: str | None, variant: str = "v1"
) -> tuple[Checkpoint, VerificationResult]:
    evidence = EvidenceRecord(
        f"e-{checkpoint_id}",
        {"value": checkpoint_id},
        ProvenanceRecord("test", f"urn:test:{checkpoint_id}"),
    )
    checkpoint = Checkpoint(
        checkpoint_id,
        "agent",
        (evidence,),
        {"result": variant},
        PolicyBinding("policy", "1"),
        operation_id=operation_id,
    )
    return checkpoint, verify_checkpoint(checkpoint)


def initialised(path: Path) -> Path:
    """Create the schema once, single-threaded, so races start from a ready file."""
    SQLiteStore(path).close()
    return path


def outcome_of(call: Callable[[], Any]) -> Outcome:
    try:
        return call()
    except (ReplayConflict, PersistenceError) as error:
        return type(error)


def race(path: Path, calls: list[Callable[[SQLiteStore], Any]]) -> list[Outcome]:
    """Run each call in its own thread with its own store, released together by a barrier."""
    barrier = threading.Barrier(len(calls))
    results: list[Outcome] = [None] * len(calls)
    errors: list[BaseException] = []

    def worker(index: int) -> None:
        try:
            store = SQLiteStore(path)  # sqlite3 connections are per thread
            try:
                barrier.wait(timeout=30)
                results[index] = outcome_of(lambda: calls[index](store))
            finally:
                store.close()
        except BaseException as error:  # surfaced below, never swallowed
            errors.append(error)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(len(calls))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    assert not any(thread.is_alive() for thread in threads), "a racing thread hung"
    assert not errors, f"undocumented error in a racing thread: {errors!r}"
    return results


def replay_rows(path: Path) -> dict[str, str]:
    connection = sqlite3.connect(path)
    try:
        return dict(connection.execute("SELECT operation_id, payload_digest FROM eb_replay"))
    finally:
        connection.close()


def checkpoint_ids(path: Path) -> set[str]:
    connection = sqlite3.connect(path)
    try:
        return {row[0] for row in connection.execute("SELECT checkpoint_id FROM eb_checkpoints")}
    finally:
        connection.close()


def op_digest(payload: Any) -> str:
    return digest(payload, domain="operation")


# ---------------------------------------------------------------------------
# Same operation_id, plain apply_operation
# ---------------------------------------------------------------------------


def test_apply_operation_race_equal_payload_has_one_winner(tmp_path: Path) -> None:
    path = initialised(tmp_path / "store.db")
    for round_index in range(ROUNDS):
        op = f"op-{round_index}"
        payload = {"amount": round_index, "to": "acct"}
        results = race(
            path, [lambda s, op=op, p=payload: s.apply_operation(op, p)] * THREADS
        )
        assert Counter(results) == {
            ReplayStatus.APPLIED: 1,
            ReplayStatus.ALREADY_APPLIED: THREADS - 1,
        }
        assert replay_rows(path)[op] == op_digest(payload)
    assert len(replay_rows(path)) == ROUNDS


def test_apply_operation_race_different_payloads_keeps_only_the_winner(tmp_path: Path) -> None:
    path = initialised(tmp_path / "store.db")
    for round_index in range(ROUNDS):
        op = f"op-{round_index}"
        calls = [
            lambda s, op=op, i=i: s.apply_operation(op, {"writer": i}) for i in range(THREADS)
        ]
        results = race(path, calls)
        assert Counter(results) == {ReplayStatus.APPLIED: 1, ReplayConflict: THREADS - 1}
        winner = results.index(ReplayStatus.APPLIED)
        assert replay_rows(path)[op] == op_digest({"writer": winner})
        # Durable after reopen: the winner's payload is a duplicate, any other conflicts.
        with SQLiteStore(path) as store:
            assert store.apply_operation(op, {"writer": winner}) is ReplayStatus.ALREADY_APPLIED
            loser = (winner + 1) % THREADS
            with pytest.raises(ReplayConflict):
                store.apply_operation(op, {"writer": loser})


# ---------------------------------------------------------------------------
# Same operation_id, commit_bundle
# ---------------------------------------------------------------------------


def test_commit_bundle_race_equal_bundle_has_one_winner(tmp_path: Path) -> None:
    path = initialised(tmp_path / "store.db")
    for round_index in range(ROUNDS):
        op = f"op-{round_index}"
        checkpoint, verification = make_bundle(f"cp-{round_index}", op)
        payload = {"round": round_index}
        def call(
            s: SQLiteStore,
            c: Checkpoint = checkpoint,
            v: VerificationResult = verification,
            op: str = op,
            p: Any = payload,
        ) -> Any:
            return s.commit_bundle(c, v, operation_id=op, operation_payload=p)

        results = race(path, [call] * THREADS)
        assert Counter(results) == {
            ReplayStatus.APPLIED: 1,
            ReplayStatus.ALREADY_APPLIED: THREADS - 1,
        }
        with SQLiteStore(path) as store:
            assert store.load_checkpoint(checkpoint.checkpoint_id) == checkpoint
            assert store.load_verification(checkpoint.checkpoint_id) == verification
        assert replay_rows(path)[op] == op_digest(payload)
    assert checkpoint_ids(path) == {f"cp-{i}" for i in range(ROUNDS)}


def test_commit_bundle_race_different_payloads_persists_only_the_winner(tmp_path: Path) -> None:
    path = initialised(tmp_path / "store.db")
    for round_index in range(ROUNDS):
        op = f"op-{round_index}"
        bundles = [make_bundle(f"cp-{round_index}-{i}", op) for i in range(THREADS)]
        calls = [
            lambda s, b=bundle, i=i, op=op: s.commit_bundle(
                b[0], b[1], operation_id=op, operation_payload={"writer": i}
            )
            for i, bundle in enumerate(bundles)
        ]
        results = race(path, calls)
        assert Counter(results) == {ReplayStatus.APPLIED: 1, ReplayConflict: THREADS - 1}
        winner = results.index(ReplayStatus.APPLIED)
        round_rows = {cid for cid in checkpoint_ids(path) if cid.startswith(f"cp-{round_index}-")}
        assert round_rows == {f"cp-{round_index}-{winner}"}
        assert replay_rows(path)[op] == op_digest({"writer": winner})
        with SQLiteStore(path) as store:
            assert store.load_verification(f"cp-{round_index}-{winner}") == bundles[winner][1]


def test_commit_bundle_race_same_payload_different_bundle_fails_closed(tmp_path: Path) -> None:
    # Same checkpoint ID and operation payload, different checkpoint output: the first bundle
    # wins and every later one is refused because the persisted bundle differs.
    path = initialised(tmp_path / "store.db")
    for round_index in range(ROUNDS):
        op = f"op-{round_index}"
        bundles = [make_bundle(f"cp-{round_index}", op, variant=f"v{i}") for i in range(THREADS)]
        calls = [
            lambda s, b=bundle, op=op: s.commit_bundle(
                b[0], b[1], operation_id=op, operation_payload="same"
            )
            for bundle in bundles
        ]
        results = race(path, calls)
        assert Counter(results) == {
            ReplayStatus.APPLIED: 1,
            PersistenceIntegrityError: THREADS - 1,
        }
        winner = results.index(ReplayStatus.APPLIED)
        with SQLiteStore(path) as store:
            assert store.load_checkpoint(f"cp-{round_index}") == bundles[winner][0]
            assert store.load_verification(f"cp-{round_index}") == bundles[winner][1]


def test_plain_and_bundle_race_on_one_operation_id_has_one_winner(tmp_path: Path) -> None:
    # Plain and bundle operations share eb_replay (register row N1). Whichever commits first
    # wins; the result is consistent with the serial behaviour pinned by T6.
    path = initialised(tmp_path / "store.db")
    winners: Counter[str] = Counter()
    for round_index in range(ROUNDS):
        op = f"op-{round_index}"
        checkpoint, verification = make_bundle(f"cp-{round_index}", op)
        plain: Callable[[SQLiteStore], Any] = lambda s, op=op: s.apply_operation(op, "p")  # noqa: E731
        bundle: Callable[[SQLiteStore], Any] = lambda s, c=checkpoint, v=verification, op=op: (  # noqa: E731
            s.commit_bundle(c, v, operation_id=op, operation_payload="p")
        )
        calls = [plain, bundle] * (THREADS // 2)
        results = race(path, calls)
        assert results.count(ReplayStatus.APPLIED) == 1
        winner_kind = "plain" if calls[results.index(ReplayStatus.APPLIED)] is plain else "bundle"
        winners[winner_kind] += 1
        plain_results = [r for c, r in zip(calls, results, strict=True) if c is plain]
        bundle_results = [r for c, r in zip(calls, results, strict=True) if c is bundle]
        if winner_kind == "plain":
            assert Counter(plain_results) == {
                ReplayStatus.APPLIED: 1,
                ReplayStatus.ALREADY_APPLIED: THREADS // 2 - 1,
            }
            assert set(bundle_results) == {PersistenceIntegrityError}
            assert checkpoint.checkpoint_id not in checkpoint_ids(path)
        else:
            assert set(plain_results) == {ReplayStatus.ALREADY_APPLIED}
            assert Counter(bundle_results) == {
                ReplayStatus.APPLIED: 1,
                ReplayStatus.ALREADY_APPLIED: THREADS // 2 - 1,
            }
            with SQLiteStore(path) as store:
                assert store.load_verification(checkpoint.checkpoint_id) == verification
        assert replay_rows(path)[op] == op_digest("p")
    assert sum(winners.values()) == ROUNDS


# ---------------------------------------------------------------------------
# Distinct IDs: no lost writes
# ---------------------------------------------------------------------------


def test_distinct_operation_ids_are_all_applied(tmp_path: Path) -> None:
    path = initialised(tmp_path / "store.db")
    per_thread = 25

    def many(index: int) -> Callable[[SQLiteStore], Any]:
        def run(store: SQLiteStore) -> list[ReplayStatus]:
            return [store.apply_operation(f"t{index}-{k}", k) for k in range(per_thread)]

        return run

    results = race(path, [many(i) for i in range(THREADS)])
    assert all(r == [ReplayStatus.APPLIED] * per_thread for r in results)
    assert replay_rows(path) == {
        f"t{i}-{k}": op_digest(k) for i in range(THREADS) for k in range(per_thread)
    }


def test_distinct_bundles_are_all_persisted_and_reload(tmp_path: Path) -> None:
    path = initialised(tmp_path / "store.db")
    bundles = [make_bundle(f"cp-{i}", f"op-{i}") for i in range(THREADS)]
    calls = [
        lambda s, b=bundle, i=i: s.commit_bundle(
            b[0], b[1], operation_id=f"op-{i}", operation_payload=i
        )
        for i, bundle in enumerate(bundles)
    ]
    assert race(path, calls) == [ReplayStatus.APPLIED] * THREADS
    with SQLiteStore(path) as store:
        graph, verifications = store.load_recovery_state()
        for checkpoint, verification in bundles:
            assert graph.get(checkpoint.checkpoint_id) == checkpoint
            assert verifications[checkpoint.checkpoint_id] == verification


# ---------------------------------------------------------------------------
# Readers never see a partial bundle
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "pause_at",
    [
        SQLiteCrashPoint.AFTER_CHECKPOINT_WRITE,
        SQLiteCrashPoint.AFTER_VERIFICATION_WRITE,
        SQLiteCrashPoint.AFTER_REPLAY_WRITE,
    ],
)
def test_reader_never_sees_a_partial_bundle(tmp_path: Path, pause_at: SQLiteCrashPoint) -> None:
    path = initialised(tmp_path / "store.db")
    checkpoint, verification = make_bundle("cp-1", "op-1")
    paused = threading.Event()
    resume = threading.Event()
    result: list[Any] = []

    def injector(point: SQLiteCrashPoint) -> None:
        if point is pause_at:
            paused.set()
            assert resume.wait(timeout=30)

    def writer() -> None:
        with SQLiteStore(path, fault_injector=injector) as store:
            result.append(
                store.commit_bundle(
                    checkpoint, verification, operation_id="op-1", operation_payload=1
                )
            )

    thread = threading.Thread(target=writer)
    thread.start()
    try:
        assert paused.wait(timeout=30)
        with SQLiteStore(path) as reader:  # opening while a writer holds RESERVED works in WAL
            assert reader.load_checkpoint("cp-1") is None
            assert reader.load_verification("cp-1") is None
            graph, verifications = reader.load_recovery_state()
            assert graph.checkpoint_ids == () and verifications == {}
        assert replay_rows(path) == {}
    finally:
        resume.set()
        thread.join(timeout=30)
    assert result == [ReplayStatus.APPLIED]
    with SQLiteStore(path) as reader:
        assert reader.load_verification("cp-1") == verification


# ---------------------------------------------------------------------------
# K2: lock contention
# ---------------------------------------------------------------------------


def test_k2_store_sets_no_busy_timeout_of_its_own(tmp_path: Path) -> None:
    # SQLiteStore passes no timeout to sqlite3.connect, so the busy timeout is the stdlib
    # default of 5.0 s, reported by SQLite in milliseconds.
    with SQLiteStore(initialised(tmp_path / "store.db")) as store:
        assert store._connection.execute("PRAGMA busy_timeout").fetchone() == (5000,)


def test_k2_lock_contention_raises_raw_operational_error_after_default_timeout(
    tmp_path: Path,
) -> None:
    path = initialised(tmp_path / "store.db")
    holder = sqlite3.connect(path, isolation_level=None)
    try:
        holder.execute("BEGIN IMMEDIATE")
        with SQLiteStore(path) as store:
            started = time.monotonic()
            with pytest.raises(sqlite3.OperationalError, match="database is locked") as info:
                store.apply_operation("op", 1)
            assert time.monotonic() - started >= 4.5
            assert not isinstance(info.value, PersistenceError)
            assert not store._connection.in_transaction
            holder.rollback()
            assert replay_rows(path) == {}
            # The store stays usable once the lock is released.
            assert store.apply_operation("op", 1) is ReplayStatus.APPLIED
    finally:
        holder.close()


@pytest.mark.parametrize("method", ["apply_operation", "commit_bundle"])
def test_k2_locked_write_changes_nothing_and_store_recovers(tmp_path: Path, method: str) -> None:
    path = initialised(tmp_path / "store.db")
    checkpoint, verification = make_bundle("cp-1", "op-1")

    def call(store: SQLiteStore) -> Any:
        if method == "apply_operation":
            return store.apply_operation("op-1", 1)
        return store.commit_bundle(
            checkpoint, verification, operation_id="op-1", operation_payload=1
        )

    holder = sqlite3.connect(path, isolation_level=None)
    try:
        with SQLiteStore(path) as store:
            # Shorten the wait for this test only; the error path is the same as with 5 s.
            store._connection.execute("PRAGMA busy_timeout = 50")
            holder.execute("BEGIN IMMEDIATE")
            with pytest.raises(sqlite3.OperationalError, match="database is locked"):
                call(store)
            assert not store._connection.in_transaction
            holder.rollback()
            assert replay_rows(path) == {} and checkpoint_ids(path) == set()
            assert call(store) is ReplayStatus.APPLIED
    finally:
        holder.close()


# ---------------------------------------------------------------------------
# K1: concurrent first open of a fresh file
# ---------------------------------------------------------------------------


def test_k1_open_during_schema_creation_window_is_refused(tmp_path: Path) -> None:
    # Deterministic reproduction of the window a racing opener can observe: schema creation
    # runs as separate autocommit statements, so eb_metadata exists before its row does.
    path = tmp_path / "store.db"
    connection = sqlite3.connect(path)
    connection.execute("CREATE TABLE eb_metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    connection.commit()
    with pytest.raises(UnsupportedPersistenceSchema, match="missing persistence schema_version"):
        SQLiteStore(path)
    connection.execute("INSERT INTO eb_metadata(key, value) VALUES('schema_version', '1')")
    connection.commit()
    connection.close()
    with pytest.raises(UnsupportedPersistenceSchema, match="incomplete; missing tables"):
        SQLiteStore(path)


def _is_k1_race_error(error: BaseException) -> bool:
    message = str(error)
    if isinstance(error, UnsupportedPersistenceSchema):
        return "missing persistence schema_version metadata" in message or (
            "incomplete; missing tables" in message
        )
    if isinstance(error, sqlite3.OperationalError):
        return message == "database is locked" or (
            message.startswith("table eb_") and message.endswith("already exists")
        )
    return False


def test_k1_concurrent_first_open_fails_closed_and_leaves_a_usable_file(tmp_path: Path) -> None:
    tally: Counter[str] = Counter()
    for round_index in range(ROUNDS):
        path = tmp_path / f"fresh-{round_index}.db"
        barrier = threading.Barrier(THREADS)
        outcomes: list[str] = [""] * THREADS
        unexpected: list[BaseException] = []

        def opener(
            index: int,
            path: Path = path,
            barrier: threading.Barrier = barrier,
            outcomes: list[str] = outcomes,
            unexpected: list[BaseException] = unexpected,
        ) -> None:
            barrier.wait(timeout=30)
            try:
                SQLiteStore(path).close()
                outcomes[index] = "ok"
            except Exception as error:
                if _is_k1_race_error(error):
                    outcomes[index] = type(error).__name__
                else:
                    unexpected.append(error)

        threads = [threading.Thread(target=opener, args=(i,)) for i in range(THREADS)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)
        assert not unexpected, unexpected
        assert "ok" in outcomes
        tally.update(outcomes)
        # Whatever the interleaving, the file ends up complete and usable.
        with SQLiteStore(path) as store:
            assert store.apply_operation("op", 1) is ReplayStatus.APPLIED
        connection = sqlite3.connect(path)
        try:
            tables = {row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )}
            assert tables == TABLES
            assert connection.execute("SELECT key, value FROM eb_metadata").fetchall() == [
                ("schema_version", "1")
            ]
        finally:
            connection.close()
    assert tally["ok"] >= ROUNDS


# ---------------------------------------------------------------------------
# Multi-process
# ---------------------------------------------------------------------------

WORKER = r"""
import sys, time
from pathlib import Path
from evidencebound import ReplayConflict
from evidencebound.providers.sqlite import SQLiteStore
path, op, payload, go = sys.argv[1], sys.argv[2], sys.argv[3], Path(sys.argv[4])
store = SQLiteStore(path)
print("READY", flush=True)
deadline = time.monotonic() + 60
while not go.exists():
    if time.monotonic() > deadline:
        raise SystemExit("start signal never came")
    time.sleep(0.001)
try:
    print("RESULT", store.apply_operation(op, payload).name, flush=True)
except ReplayConflict:
    print("RESULT ReplayConflict", flush=True)
store.close()
"""


@pytest.mark.parametrize("payloads", ["equal", "different"])
def test_processes_race_apply_operation_with_one_winner(tmp_path: Path, payloads: str) -> None:
    path = initialised(tmp_path / "store.db")
    go = tmp_path / "go"
    env = {**os.environ, "PYTHONPATH": str(REPO / "src")}
    processes = 4
    procs = [
        subprocess.Popen(
            [
                sys.executable, "-c", WORKER, str(path), "op",
                "same" if payloads == "equal" else f"writer-{i}", str(go),
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
        )
        for i in range(processes)
    ]
    try:
        for proc in procs:
            assert proc.stdout is not None
            assert proc.stdout.readline().strip() == "READY"
        go.touch()
        outputs = [proc.communicate(timeout=60) for proc in procs]
    finally:
        for proc in procs:
            if proc.poll() is None:
                proc.kill()
    for proc, (_, err) in zip(procs, outputs, strict=True):
        assert proc.returncode == 0, err
    results = [out.strip().removeprefix("RESULT ") for out, _ in outputs]
    loser = "ALREADY_APPLIED" if payloads == "equal" else "ReplayConflict"
    assert Counter(results) == {"APPLIED": 1, loser: processes - 1}
    winner = results.index("APPLIED")
    expected = "same" if payloads == "equal" else f"writer-{winner}"
    assert replay_rows(path) == {"op": op_digest(expected)}
