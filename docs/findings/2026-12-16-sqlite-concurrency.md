---
node_type: report
title: "Finding 2026-12-16: concurrent access to one SQLite file"
description: "SQLite concurrency findings K1-K2: a concurrent first open of a fresh file fails for the losers, some with a misleading schema error, and lock contention past 5 s surfaces as a raw sqlite3.OperationalError. No double apply or lost write was observed."
service: _core
status: active
updated: 2026-12-16
generated: { by: claude-code/fable-5-2, at: 2026-12-27T12:00:00Z }
finding_status: open
links:
  documents: [../../src/evidencebound/providers/sqlite.py, ../../tests/test_persistence_concurrency.py]
---
# Finding 2026-12-16: concurrent access to one SQLite file

- Status: **K1–K2 open, awaiting owner decision** (control issue #80, night task T20)
- Scope: `src/evidencebound/providers/sqlite.py` (`SQLiteStore.__init__`, `_initialize_schema`,
  `apply_operation`, `commit_bundle`)
- Pinned by: `tests/test_persistence_concurrency.py`
- Trust semantics: unchanged. SPEC and `docs/PERSISTENCE.md` say nothing about concurrent
  access, so no change was made without an `OWNER:` decision.

## What holds

The tests use threads, each with its own `SQLiteStore` on one file and released together by a
barrier. There are 8 threads per round and 12 rounds per scenario. A 4-process variant covers
`apply_operation` across processes.

- **One `operation_id` never gets two `APPLIED`.** With equal payloads, the losers get
  `ALREADY_APPLIED`. With different payloads, they get `ReplayConflict`. Racing bundles with the
  same checkpoint ID and payload but a different checkpoint output give the losers
  `PersistenceIntegrityError`. When plain and bundle operations race on one ID, the outcome
  matches the serial behaviour pinned as N1. If the plain operation wins, bundles fail with
  `PersistenceIntegrityError` and no checkpoint row is written. If a bundle wins, every other
  call is `ALREADY_APPLIED`.
- **After reopen, the persisted rows are exactly the winner's.** That covers its replay digest,
  checkpoint, receipt and verification. Different-payload races leave no loser checkpoint row.
- **Distinct IDs lose no writes.** That holds for 8 × 25 plain operations and for 8 bundles,
  and `load_recovery_state` returns every bundle.
- **A reader never sees a partial bundle.** A second store opened while a writer is paused
  after its checkpoint, verification or replay write sees no checkpoint, no verification, an
  empty graph and no replay row (WAL snapshot). It sees the full bundle once the writer commits.
- Both `BEGIN IMMEDIATE` and the `eb_replay` primary key matter. A scratch mutant run outside
  the repo turned `apply_operation`'s `BEGIN IMMEDIATE` into a deferred `BEGIN`, which the race
  tests caught. They also caught two mutants that skip the replay lookup.

## K1 (proposed: low): a concurrent first open of a fresh file fails for the losers

`_initialize_schema` creates the tables and the `schema_version` row as separate autocommit
statements, not in one transaction. Other openers can see an intermediate state. In a scratch
probe, 200 rounds of 8 threads each opened a fresh file at once, for 1600 opens:

| Result | Count |
|---|---|
| success | 790 |
| `UnsupportedPersistenceSchema: missing persistence schema_version metadata` | 570 |
| `sqlite3.OperationalError: database is locked` | 162 |
| `sqlite3.OperationalError: table eb_metadata already exists` | 78 |

It fails closed. No file was left unusable in those 200 rounds or in the test's rounds, because
the thread that creates `eb_metadata` finishes the schema. But a racer that hits the
intermediate state is told that the schema is *unsupported*, which wrongly suggests a migration
problem. A test reproduces both intermediate states deterministically.

- **K1-A**: create the whole schema in one `BEGIN IMMEDIATE` transaction and re-check the
  tables inside it.
- **K1-B**: keep and document: "create the store once before concurrent use".
- **K1-C**: keep, but raise a distinct retryable error for the intermediate state.

## K2 (proposed: informational): lock contention surfaces as a raw `sqlite3.OperationalError`

`SQLiteStore` passes no `timeout` to `sqlite3.connect`, so the stdlib default applies:
`PRAGMA busy_timeout` is `5000` ms. If another connection holds the write lock for longer,
`apply_operation` and `commit_bundle` raise
`sqlite3.OperationalError("database is locked")` from `BEGIN IMMEDIATE`. That is not a
`PersistenceError`, so callers that catch only the EvidenceBound error classes miss it. It is
raised before any transaction is open: nothing is written, the connection has no open
transaction, and the same call succeeds once the lock is released.

- **K2-A**: wrap lock errors in a `PersistenceError` subclass, such as a retryable
  `PersistenceBusy`.
- **K2-B**: add a `timeout` parameter to `SQLiteStore` and document the default.
- **K2-C**: keep and document that `sqlite3.OperationalError` can escape.

## Not covered

- Network filesystems, other SQLite builds, Python versions other than 3.13 and OS-level kills
  during a race.
- Interleavings are sampled, not enumerated.
- The process variant covers `apply_operation` only.
- One `SQLiteStore` shared across threads is unsupported. `sqlite3` refuses it by default
  (`check_same_thread`), and this was not tested.
