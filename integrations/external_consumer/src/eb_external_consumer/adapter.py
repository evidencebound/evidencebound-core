"""Consumer-owned thin adapter over the public EvidenceBound API.

The adapter records each pipeline step as a checkpoint, verifies it, and
commits the checkpoint/receipt/verification bundle atomically to a durable
store. It never trusts stored state directly: recovery is always planned from
``load_recovery_state()``, which re-checks receipt bindings on load.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from evidencebound import (
    ActionDecision,
    Checkpoint,
    EvidenceBound,
    EvidenceRecord,
    InvalidationReason,
    PolicyBinding,
    RecoveryPlan,
    VerificationResult,
    action_after_recovery,
    plan_recovery,
    verify_checkpoint,
)
from evidencebound.providers.sqlite import SQLiteStore


@dataclass(frozen=True, slots=True)
class StepRecord:
    checkpoint: Checkpoint
    verification: VerificationResult


class ConsumerPipeline:
    """Records steps through the facade and persists each verified bundle."""

    def __init__(self, *, policy: PolicyBinding, store: SQLiteStore) -> None:
        self.policy = policy
        self.store = store
        self.runtime = EvidenceBound(policy=policy)

    def run_step(
        self,
        *,
        step_id: str,
        agent: str,
        evidence: Sequence[EvidenceRecord],
        output: object,
        depends_on: Sequence[str] = (),
    ) -> StepRecord:
        checkpoint = self.runtime.checkpoint(
            agent=agent,
            evidence=list(evidence),
            output=output,
            depends_on=list(depends_on),
            checkpoint_id=step_id,
        )
        verification = self.runtime.verify(checkpoint)
        self.store.commit_bundle(checkpoint, verification)
        return StepRecord(checkpoint, verification)


def plan_from_store(
    store: SQLiteStore,
    invalidations: Mapping[str, InvalidationReason],
    *,
    consequential: set[str],
) -> RecoveryPlan:
    """Plan recovery from durable state only (no in-process trust carried over)."""
    graph, verification = store.load_recovery_state()
    return plan_recovery(
        graph,
        invalidations,
        verification=verification,
        consequential=consequential,
    )


def recompute_step(
    original: Checkpoint,
    *,
    evidence: Sequence[EvidenceRecord],
    output: object,
    policy: PolicyBinding,
) -> StepRecord:
    """Rebuild an invalidated step under the same ID and verify it afresh."""
    checkpoint = Checkpoint(
        original.checkpoint_id,
        original.agent,
        tuple(evidence),
        output,  # type: ignore[arg-type]
        policy,
        original.depends_on,
        original.operation_id,
    )
    return StepRecord(checkpoint, verify_checkpoint(checkpoint, expected_policy=policy))


def gate(
    step_id: str,
    plan: RecoveryPlan,
    reverified: Mapping[str, StepRecord],
) -> ActionDecision:
    """Consequential-action gate driven only by the public recovery API."""
    return action_after_recovery(
        step_id,
        plan,
        reverified={key: record.verification for key, record in reverified.items()},
        checkpoints={key: record.checkpoint for key, record in reverified.items()},
    )
