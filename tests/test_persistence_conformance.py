"""Run the provider-neutral PersistenceStore conformance suite.

Providers under test:

* ``sqlite-file``   — ``SQLiteStore`` on a file; durable, so restart checks run.
* ``sqlite-memory`` — ``SQLiteStore(":memory:")``; not durable, restart checks are
  not generated for it (they are not skipped: they do not apply).
* ``dict-reference`` — ``DictStore`` below, a second, non-SQLite provider written
  only against the public API. It shows the suite is not SQLite-shaped.

The self-tests at the end run the suite on deliberately broken ``DictStore``
variants and require specific checks to fail, so the suite is shown to detect
the defects it claims to detect.
"""

from __future__ import annotations

import itertools
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import pytest
from persistence_conformance import (
    CHECKS,
    StoreHarness,
    applicable_checks,
    run_conformance,
)

from evidencebound import (
    PERSISTED_RECORD_VERSION,
    ActionDecision,
    Checkpoint,
    DependencyGraph,
    GraphError,
    PersistenceError,
    PersistenceIntegrityError,
    PersistenceStore,
    ReplayConflict,
    ReplayStatus,
    UnsupportedPersistenceSchema,
    VerificationResult,
    digest,
    verify_verification_receipt,
)
from evidencebound.providers.sqlite import SQLiteStore

# --------------------------------------------------------------------------- providers


class SQLiteFileHarness:
    durable = True

    def __init__(self, path: Path) -> None:
        self.path = path

    def open(self) -> PersistenceStore:
        return SQLiteStore(self.path)

    def close(self, store: PersistenceStore) -> None:
        assert isinstance(store, SQLiteStore)
        store.close()


class SQLiteMemoryHarness:
    durable = False

    def __init__(self) -> None:
        self._opened = False

    def open(self) -> PersistenceStore:
        assert not self._opened, "a non-durable harness is opened at most once per check"
        self._opened = True
        return SQLiteStore(":memory:")

    def close(self, store: PersistenceStore) -> None:
        assert isinstance(store, SQLiteStore)
        store.close()


@dataclass
class _Backing:
    """Process-local 'disk' shared by every DictStore opened by one harness."""

    bundles: dict[str, tuple[Checkpoint, VerificationResult]] = field(default_factory=dict)
    replay: dict[str, str] = field(default_factory=dict)


class DictStore:
    """Minimal second provider: in-process dicts, public evidencebound API only."""

    def __init__(self, backing: _Backing) -> None:
        self._backing = backing

    def commit_bundle(
        self,
        checkpoint: Checkpoint,
        verification: VerificationResult,
        *,
        operation_id: str | None = None,
        operation_payload: Any | None = None,
    ) -> ReplayStatus | None:
        if checkpoint.schema_version != PERSISTED_RECORD_VERSION:
            raise UnsupportedPersistenceSchema(checkpoint.schema_version)
        if checkpoint.checkpoint_id != verification.checkpoint_id:
            raise PersistenceIntegrityError("checkpoint and verification IDs differ")
        if not self._binding_ok(verification, checkpoint):
            raise PersistenceIntegrityError("verification is not bound to the checkpoint")
        if checkpoint.operation_id != operation_id:
            raise PersistenceIntegrityError("operation_id mismatch")
        if operation_id is None and operation_payload is not None:
            raise PersistenceError("operation_payload requires operation_id")
        if operation_id is not None:
            payload_digest = digest(operation_payload, domain="operation")
            previous = self._backing.replay.get(operation_id)
            if previous is not None:
                if previous != payload_digest:
                    raise ReplayConflict(operation_id)
                if self._backing.bundles.get(checkpoint.checkpoint_id) != (
                    checkpoint,
                    verification,
                ):
                    raise PersistenceIntegrityError("replayed operation with a different bundle")
                return ReplayStatus.ALREADY_APPLIED
            self._backing.replay[operation_id] = payload_digest
        self._backing.bundles[checkpoint.checkpoint_id] = (checkpoint, verification)
        return ReplayStatus.APPLIED if operation_id is not None else None

    def _binding_ok(self, verification: VerificationResult, checkpoint: Checkpoint) -> bool:
        return verify_verification_receipt(verification, checkpoint)

    def load_checkpoint(self, checkpoint_id: str) -> Checkpoint | None:
        bundle = self._backing.bundles.get(checkpoint_id)
        return None if bundle is None else bundle[0]

    def load_verification(self, checkpoint_id: str) -> VerificationResult | None:
        bundle = self._backing.bundles.get(checkpoint_id)
        if bundle is None:
            return None
        checkpoint, result = bundle
        if not verify_verification_receipt(result, checkpoint):
            raise PersistenceIntegrityError(f"{checkpoint_id!r} fails binding")
        return result

    def load_graph(self) -> DependencyGraph:
        try:
            return DependencyGraph(
                self._backing.bundles[cid][0] for cid in sorted(self._backing.bundles)
            )
        except GraphError as exc:
            raise PersistenceIntegrityError(str(exc)) from exc

    def load_recovery_state(self) -> tuple[DependencyGraph, dict[str, VerificationResult]]:
        graph = self.load_graph()
        verification: dict[str, VerificationResult] = {}
        for cid in graph.topological_order():
            result = self.load_verification(cid)
            if result is None:
                raise PersistenceIntegrityError(cid)
            verification[cid] = result
        return graph, verification

    def apply_operation(self, operation_id: str, payload: Any) -> ReplayStatus:
        payload_digest = digest(payload, domain="operation")
        previous = self._backing.replay.get(operation_id)
        if previous is None:
            self._backing.replay[operation_id] = payload_digest
            return ReplayStatus.APPLIED
        if previous == payload_digest:
            return ReplayStatus.ALREADY_APPLIED
        raise ReplayConflict(operation_id)


class DictHarness:
    durable = True

    def __init__(self, store_type: type[DictStore] = DictStore, *, forget_on_reopen: bool = False):
        self._store_type = store_type
        self._forget_on_reopen = forget_on_reopen
        self._backing = _Backing()

    def open(self) -> PersistenceStore:
        if self._forget_on_reopen:
            self._backing = _Backing()
        return self._store_type(self._backing)

    def close(self, store: PersistenceStore) -> None:
        pass


_counter = itertools.count()

PROVIDERS: dict[str, tuple[bool, Callable[[Path], StoreHarness]]] = {
    "sqlite-file": (True, lambda tmp: SQLiteFileHarness(tmp / f"store-{next(_counter)}.sqlite3")),
    "sqlite-memory": (False, lambda tmp: SQLiteMemoryHarness()),
    "dict-reference": (True, lambda tmp: DictHarness()),
}

CASES = [
    pytest.param(provider, name, id=f"{provider}::{name}")
    for provider, (durable, _) in PROVIDERS.items()
    for name in applicable_checks(durable=durable)
]


@pytest.mark.parametrize(("provider", "name"), CASES)
def test_provider_conforms(provider: str, name: str, tmp_path: Path) -> None:
    durable, make = PROVIDERS[provider]
    harness = make(tmp_path)
    assert harness.durable is durable
    CHECKS[name].run(harness)


# --------------------------------------------------------------------------- suite shape


def test_suite_shape_and_restart_checks_only_for_durable_providers() -> None:
    assert len(CHECKS) >= 15
    durable_only = {name for name, check in CHECKS.items() if check.durable_only}
    assert durable_only == {
        "restart_preserves_recovery_state",
        "restart_preserves_replay_state",
        "restart_after_rejected_commit_is_clean",
    }
    assert set(applicable_checks(durable=True)) == set(CHECKS)
    assert set(applicable_checks(durable=False)) == set(CHECKS) - durable_only
    assert all(check.requirement.strip() for check in CHECKS.values())


def test_suite_uses_only_public_api() -> None:
    import ast

    source = Path(__file__).with_name("persistence_conformance.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported = [
        node.module
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
        and node.module
        and node.module.startswith("evidencebound")
    ]
    assert imported == ["evidencebound"], imported
    import evidencebound

    names = {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module == "evidencebound"
        for alias in node.names
    }
    assert names <= set(evidencebound.__all__), names - set(evidencebound.__all__)
    plain_imports = [
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    ]
    assert not any(name.startswith("evidencebound") for name in plain_imports), plain_imports


def test_run_conformance_reports_no_failures_for_conforming_providers(tmp_path: Path) -> None:
    assert run_conformance(DictHarness) == {}
    assert run_conformance(lambda: SQLiteFileHarness(tmp_path / f"r-{next(_counter)}.db")) == {}
    assert run_conformance(SQLiteMemoryHarness) == {}


# --------------------------------------------------------------------------- mutants


class NoBindingOnCommit(DictStore):
    def _binding_ok(self, verification: VerificationResult, checkpoint: Checkpoint) -> bool:
        return True


class UpgradesActionOnLoad(DictStore):
    def load_verification(self, checkpoint_id: str) -> VerificationResult | None:
        result = super().load_verification(checkpoint_id)
        return None if result is None else replace(result, action=ActionDecision.ALLOW)


class ForgetfulReplay(DictStore):
    def apply_operation(self, operation_id: str, payload: Any) -> ReplayStatus:
        self._backing.replay.pop(operation_id, None)
        return super().apply_operation(operation_id, payload)


class ConflictOverwrites(DictStore):
    def apply_operation(self, operation_id: str, payload: Any) -> ReplayStatus:
        try:
            return super().apply_operation(operation_id, payload)
        except ReplayConflict:
            self._backing.replay[operation_id] = digest(payload, domain="operation")
            raise


class DropsOrphans(DictStore):
    def load_graph(self) -> DependencyGraph:
        bundles = self._backing.bundles
        kept = [
            bundles[cid][0]
            for cid in sorted(bundles)
            if all(dep in bundles for dep in bundles[cid][0].depends_on)
        ]
        return DependencyGraph(kept)


class IgnoresOperationMismatch(DictStore):
    def commit_bundle(
        self,
        checkpoint: Checkpoint,
        verification: VerificationResult,
        *,
        operation_id: str | None = None,
        operation_payload: Any | None = None,
    ) -> ReplayStatus | None:
        if checkpoint.operation_id != operation_id:
            # Defect: persist the bundle anyway, without the replay record.
            if verify_verification_receipt(verification, checkpoint):
                self._backing.bundles[checkpoint.checkpoint_id] = (checkpoint, verification)
            return None
        return super().commit_bundle(
            checkpoint, verification, operation_id=operation_id, operation_payload=operation_payload
        )


class ReplayIgnoresBundle(DictStore):
    def commit_bundle(
        self,
        checkpoint: Checkpoint,
        verification: VerificationResult,
        *,
        operation_id: str | None = None,
        operation_payload: Any | None = None,
    ) -> ReplayStatus | None:
        if operation_id is not None and operation_id in self._backing.replay:
            if self._backing.replay[operation_id] == digest(operation_payload, domain="operation"):
                return ReplayStatus.ALREADY_APPLIED
        return super().commit_bundle(
            checkpoint, verification, operation_id=operation_id, operation_payload=operation_payload
        )


MUTANTS: list[tuple[str, Callable[[], StoreHarness], set[str]]] = [
    (
        "no-binding-on-commit",
        lambda: DictHarness(NoBindingOnCommit),
        {
            "rejects_unbound_verification",
            "rejects_foreign_verification",
            "restart_after_rejected_commit_is_clean",
        },
    ),
    (
        "upgrades-action-on-load",
        lambda: DictHarness(UpgradesActionOnLoad),
        {"roundtrip_non_allow_bundle"},
    ),
    (
        "forgetful-replay",
        lambda: DictHarness(ForgetfulReplay),
        {"apply_operation_semantics", "restart_preserves_replay_state"},
    ),
    ("conflict-overwrites", lambda: DictHarness(ConflictOverwrites), {"apply_operation_semantics"}),
    ("drops-orphans", lambda: DictHarness(DropsOrphans), {"missing_dependency_fails_closed"}),
    (
        "ignores-operation-mismatch",
        lambda: DictHarness(IgnoresOperationMismatch),
        {"rejects_operation_mismatch"},
    ),
    (
        "replay-ignores-bundle",
        lambda: DictHarness(ReplayIgnoresBundle),
        {"bundle_replay_requires_identical_bundle"},
    ),
    (
        "not-durable",
        lambda: DictHarness(forget_on_reopen=True),
        {
            "restart_preserves_recovery_state",
            "restart_preserves_replay_state",
        },
    ),
]


@pytest.mark.parametrize(
    ("make_harness", "expected"),
    [pytest.param(make, expected, id=name) for name, make, expected in MUTANTS],
)
def test_suite_detects_broken_provider(
    make_harness: Callable[[], StoreHarness], expected: set[str]
) -> None:
    failures = run_conformance(make_harness)
    # Exactly the checks aimed at this defect fail, either as a reported
    # conformance violation or as an EvidenceBound error the provider raised
    # where the contract says it must not; never as an incidental crash
    # (TypeError, AttributeError, ...) inside the suite.
    assert set(failures) == expected, failures
    for name, message in failures.items():
        assert message.startswith(
            ("persistence_conformance.ConformanceFailure:", "evidencebound.")
        ), (name, message)
