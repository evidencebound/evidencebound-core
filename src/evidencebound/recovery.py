"""Pure selective recovery planning."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass
from typing import Any

from .graph import DependencyGraph
from .models import ActionDecision, Checkpoint, InvalidationReason, VerificationResult
from .verification import verify_verification_receipt


@dataclass(frozen=True, slots=True)
class RecoveryPlan:
    invalidated: tuple[str, ...]
    recompute: tuple[str, ...]
    reusable: tuple[str, ...]
    requires_verification: tuple[str, ...]
    blocked: tuple[str, ...]
    reasons: dict[str, str]
    reverification_requirements: dict[str, tuple[str, ...]]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _bound_result(
    graph: DependencyGraph,
    verification: Mapping[str, VerificationResult] | None,
    checkpoint_id: str,
) -> VerificationResult | None:
    if verification is None:
        return None
    result = verification.get(checkpoint_id)
    if result is None or result.checkpoint_id != checkpoint_id:
        return None
    if not verify_verification_receipt(result, graph.get(checkpoint_id)):
        return None
    return result


def _is_allowed(
    graph: DependencyGraph,
    verification: Mapping[str, VerificationResult] | None,
    checkpoint_id: str,
) -> bool:
    result = _bound_result(graph, verification, checkpoint_id)
    return result is not None and result.action is ActionDecision.ALLOW


def plan_recovery(
    graph: DependencyGraph,
    invalidations: Mapping[str, InvalidationReason],
    *,
    verification: Mapping[str, VerificationResult] | None = None,
    consequential: set[str] | None = None,
) -> RecoveryPlan:
    """Return a deterministic fail-closed recovery plan.

    ``reusable`` means both unaffected by the invalidation blast radius and
    backed by a supplied ``ALLOW`` verification result cryptographically bound
    to the exact checkpoint currently present in the graph, and every ancestor
    meets the same condition (reuse is transitive). An unaffected checkpoint
    whose own result qualifies but which has a non-reusable ancestor is in
    ``requires_verification`` with reason
    ``ancestor_not_reusable:<sorted non-reusable ancestor IDs>``.
    """
    order = graph.topological_order()
    affected = graph.blast_radius(invalidations) if invalidations else ()
    affected_set = set(affected)
    unaffected = tuple(node for node in order if node not in affected_set)

    # Reuse is transitive (owner decision F2-B): a node is reusable only if it has
    # its own bound ALLOW and every ancestor is reusable. Topological order means
    # every ancestor is decided before the node; ancestors of an unaffected node
    # are themselves unaffected.
    locally_allowed = {node for node in unaffected if _is_allowed(graph, verification, node)}
    reusable_set: set[str] = set()
    for node in unaffected:
        if node in locally_allowed and all(
            ancestor in reusable_set for ancestor in graph.ancestors(node)
        ):
            reusable_set.add(node)
    reusable = tuple(node for node in unaffected if node in reusable_set)
    requires_verification = tuple(node for node in unaffected if node not in reusable_set)
    non_reusable = affected_set | set(requires_verification)

    reasons: dict[str, str] = {}
    for node in affected:
        if node in invalidations:
            reasons[node] = invalidations[node].value
        else:
            roots = [root for root in invalidations if node in graph.descendants(root)]
            reasons[node] = "depends_on_invalidated:" + ",".join(sorted(roots))

    for node in requires_verification:
        if node in locally_allowed:
            blocking = sorted(set(graph.ancestors(node)) - reusable_set)
            reasons[node] = "ancestor_not_reusable:" + ",".join(blocking)
            continue
        if verification is None or node not in verification:
            reasons[node] = "verification_missing"
            continue
        result = verification[node]
        if _bound_result(graph, verification, node) is None:
            reasons[node] = "verification_binding_invalid"
        else:
            reasons[node] = f"verification_{result.action.value.lower()}"

    reverification_requirements: dict[str, tuple[str, ...]] = {}
    for node in order:
        if node not in non_reusable:
            continue
        required = set(graph.ancestors(node)) | {node}
        reverification_requirements[node] = tuple(
            candidate for candidate in order if candidate in required and candidate in non_reusable
        )

    consequential = consequential or set()
    blocked = tuple(node for node in order if node in consequential and node not in reusable_set)

    return RecoveryPlan(
        invalidated=affected,
        recompute=affected,
        reusable=reusable,
        requires_verification=requires_verification,
        blocked=blocked,
        reasons=reasons,
        reverification_requirements=reverification_requirements,
    )


def action_after_recovery(
    checkpoint_id: str,
    plan: RecoveryPlan,
    *,
    reverified: Mapping[str, VerificationResult],
    checkpoints: Mapping[str, Checkpoint],
) -> ActionDecision:
    """Allow only trusted reusable state or successfully re-verified prerequisites.

    ``checkpoints`` holds the checkpoints the re-verification results are for:
    after a step is recomputed under the same ID, that is the rebuilt checkpoint,
    not the one in the graph the plan was computed from. Every required result
    must have an ``ALLOW`` action and a receipt bound to ``checkpoints[id]``
    (``verify_verification_receipt``). A missing result or checkpoint, a
    checkpoint with another ID, or an unbound result blocks.

    Two inputs are trusted, not checked: ``plan`` must be the unmodified output of
    ``plan_recovery``, and ``reverified`` must hold only results produced after the
    invalidation.
    """
    if checkpoint_id in plan.reusable:
        return ActionDecision.ALLOW

    required = plan.reverification_requirements.get(checkpoint_id)
    if required is None:
        return ActionDecision.BLOCK

    for required_id in required:
        result = reverified.get(required_id)
        checkpoint = checkpoints.get(required_id)
        if (
            result is None
            or checkpoint is None
            or result.checkpoint_id != required_id
            or checkpoint.checkpoint_id != required_id
            or result.action is not ActionDecision.ALLOW
            or not verify_verification_receipt(result, checkpoint)
        ):
            return ActionDecision.BLOCK
    return ActionDecision.ALLOW
