# Persistence schema v1 golden fixture

This directory freezes what the version-1 SQLite provider writes, so later releases can show they still read it the same way (SPEC §9.4).

- `store-v1.sql`: a deterministic SQL dump of a store written by `SQLiteStore` (persistence schema version `1`, record version `1`, canonicalization `EBCJ-1`). It holds the DDL and every row, ordered by primary key. The store contains 6 checkpoints:
  - a diamond-shaped dependency graph, plus 2 independent checkpoints;
  - ALLOW, BLOCK (explicitly refuted evidence) and REVIEW_REQUIRED (policy mismatch) results;
  - payloads with non-ASCII and non-BMP text, an escaped newline, quotes, 64-bit+ integers, and evidence without provenance under a policy that does not require it;
  - two bundle replay rows and one plain `apply_operation` replay row.
- `manifest.json`: the expected outcome of loading the fixture: the SHA-256 of `store-v1.sql`, per-checkpoint digests and receipts, actions, topological order, replay payloads and digests, and the recovery plans for three invalidation cases.
- `build_fixture.py`: the generator. `--check` prints `PERSISTENCE_V1_FIXTURE_MATCH` when the current code still produces byte-identical files.

`tests/test_persistence_schema_v1.py` checks that:

- the fixture loads with identical digests, actions, replay state and recovery plans, and that opening and loading it changes no row;
- unknown or incomplete versions fail closed with `UnsupportedPersistenceSchema`, and the refusal changes no schema or row. The variants covered are: metadata `schema_version` values other than `"1"`, a missing metadata row, a missing table, record version `!= "1"` on any checkpoint, receipt or verification row, checkpoint payload `schema_version` `"2"`, and an all-v2 copy of the fixture.

## Stability

Do not regenerate the fixture to make a test pass. If the current code no longer reproduces it, that is a schema-v1 compatibility change. Either fix the code, or add an explicit, versioned and tested migration and leave this fixture in place. Regenerating is only for fixing a demonstrable error in the fixture itself.

`.gitattributes` here marks the files `-text`, so their pinned bytes do not depend on line-ending conversion.
