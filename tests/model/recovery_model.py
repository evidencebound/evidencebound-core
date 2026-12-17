"""Spec-level reference model of invalidation and recovery (SPEC.md sections 6-7).

The model is written from the SPEC text, not from ``evidencebound.graph`` or
``evidencebound.recovery``. It imports nothing from ``evidencebound``. Graphs are
plain ``{node: frozenset(dependencies)}`` mappings and verification results are
abstract ``VState`` labels, so every rule below is a direct set computation that
can be checked against the implementation case by case.

Modelled rules:

* SPEC 6: blast radius is exactly the invalidated roots plus every node reachable
  from them along prerequisite -> dependent edges. Order is deterministic: a node
  is emitted once all its prerequisites are emitted, choosing the lexicographically
  smallest such node first.
* SPEC 7: ``recompute`` is the blast radius. ``reusable`` is the unaffected nodes
  whose supplied result is an ``ALLOW`` bound to the exact checkpoint now in the
  graph, and whose ancestors all meet the same condition (owner decision F2-B,
  #82: reuse is transitive). ``requires_verification`` is every other unaffected
  node; one that fails only through an ancestor gets the reason
  ``ancestor_not_reusable:<sorted non-reusable ancestors>``. ``blocked`` is
  every consequential node that is not reusable. For a non-reusable node, the
  reverification requirement is the non-reusable members of its ancestors plus
  itself.
* SPEC 7 gate: a reusable node is allowed. A non-reusable node is allowed only if
  every requirement has a result with matching checkpoint ID and ``ALLOW`` whose
  receipt is bound to the checkpoint supplied for that ID. Nodes absent from the
  plan are blocked.

Gate note: owner decision F1-C (#82, finding F1) made receipt binding of every
re-verification result mandatory. ``ALLOW_BOUND`` here means bound to the
checkpoint the caller supplies for the ID, so ``ALLOW_UNBOUND`` no longer
satisfies the gate.
"""
from __future__ import annotations

from collections.abc import Mapping, Set
from dataclasses import dataclass
from enum import Enum

Graph = Mapping[str, frozenset[str]]


class VState(str, Enum):
    """Abstract kind of a supplied verification result for one checkpoint."""

    ABSENT = "absent"  # no result supplied for this checkpoint
    ALLOW_BOUND = "allow_bound"  # ALLOW, receipt bound to the graph checkpoint
    ALLOW_UNBOUND = "allow_unbound"  # ALLOW, same ID, receipt for a different payload
    ALLOW_WRONG_ID = "allow_wrong_id"  # ALLOW result for another checkpoint ID
    REVIEW = "review"  # bound, action REVIEW_REQUIRED
    BLOCK = "block"  # bound, action BLOCK


@dataclass(frozen=True)
class ModelPlan:
    invalidated: tuple[str, ...]
    recompute: tuple[str, ...]
    reusable: tuple[str, ...]
    requires_verification: tuple[str, ...]
    blocked: tuple[str, ...]
    reasons: dict[str, str]
    reverification_requirements: dict[str, tuple[str, ...]]


def order(graph: Graph) -> tuple[str, ...]:
    emitted: list[str] = []
    done: set[str] = set()
    while len(emitted) < len(graph):
        ready = [n for n in graph if n not in done and graph[n] <= done]
        if not ready:
            raise ValueError("cycle")
        nxt = min(ready)
        emitted.append(nxt)
        done.add(nxt)
    return tuple(emitted)


def reachable_from(graph: Graph, root: str) -> frozenset[str]:
    """Strict descendants of ``root``: nodes with a dependency path back to it."""
    result: set[str] = set()
    changed = True
    while changed:
        changed = False
        for node, deps in graph.items():
            if node not in result and (root in deps or deps & result):
                result.add(node)
                changed = True
    return frozenset(result)


def ancestors_of(graph: Graph, node: str) -> frozenset[str]:
    return frozenset(n for n in graph if node in reachable_from(graph, n))


def _in_order(graph: Graph, members: Set[str]) -> tuple[str, ...]:
    return tuple(n for n in order(graph) if n in members)


_REASON = {
    VState.ABSENT: "verification_missing",
    VState.ALLOW_UNBOUND: "verification_binding_invalid",
    VState.ALLOW_WRONG_ID: "verification_binding_invalid",
    VState.REVIEW: "verification_review_required",
    VState.BLOCK: "verification_block",
}


def model_plan(
    graph: Graph,
    invalidations: Mapping[str, str],
    verification: Mapping[str, VState],
    consequential: Set[str] = frozenset(),
) -> ModelPlan:
    roots = set(invalidations)
    affected: set[str] = set(roots)
    for root in roots:
        affected |= reachable_from(graph, root)
    unaffected = set(graph) - affected
    locally_ok = {
        n for n in unaffected if verification.get(n, VState.ABSENT) is VState.ALLOW_BOUND
    }
    # F2-B: reusable only if the node and every ancestor are locally reusable.
    reusable = {n for n in locally_ok if ancestors_of(graph, n) <= locally_ok}
    requires = unaffected - reusable
    non_reusable = affected | requires

    reasons: dict[str, str] = {}
    for node in affected:
        if node in invalidations:
            reasons[node] = invalidations[node]
        else:
            hit = sorted(r for r in roots if node in reachable_from(graph, r))
            reasons[node] = "depends_on_invalidated:" + ",".join(hit)
    for node in requires:
        if node in locally_ok:
            bad = sorted(ancestors_of(graph, node) - reusable)
            reasons[node] = "ancestor_not_reusable:" + ",".join(bad)
        else:
            reasons[node] = _REASON[verification.get(node, VState.ABSENT)]

    requirements = {
        node: _in_order(graph, (ancestors_of(graph, node) | {node}) & non_reusable)
        for node in non_reusable
    }
    blast = _in_order(graph, affected)
    return ModelPlan(
        invalidated=blast,
        recompute=blast,
        reusable=_in_order(graph, reusable),
        requires_verification=_in_order(graph, requires),
        blocked=_in_order(graph, set(consequential) - reusable),
        reasons=reasons,
        reverification_requirements=requirements,
    )


def gate_accepts(state: VState) -> bool:
    """SPEC 7 gate after F1-C: matching checkpoint ID, ALLOW and a bound receipt."""
    return state is VState.ALLOW_BOUND


def model_action(node: str, plan: ModelPlan, reverified: Mapping[str, VState]) -> bool:
    """Return True for ALLOW and False for BLOCK."""
    if node in plan.reusable:
        return True
    required = plan.reverification_requirements.get(node)
    if required is None:
        return False
    return all(gate_accepts(reverified.get(r, VState.ABSENT)) for r in required)
