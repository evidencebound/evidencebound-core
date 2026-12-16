"""Clean-room reference control for the demo run.

A small in-memory authority gate written for this suite. It is not the RAB-1
middleware and not EvidenceBound's runtime product. It exists so the suite can
show a PASS on its own synthetic target. Expected result: every transition PASS.
"""

from __future__ import annotations

import threading

from ..adapter import (
    ALL_CAPABILITIES,
    ALLOW,
    DENY,
    OUTCOME_NOT_COMMITTED,
    Decision,
    Grant,
    Request,
)


class ReferenceControl:
    adapter_id = "demo-reference-control"
    adapter_version = "0.1.0"
    capabilities = ALL_CAPABILITIES

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.reset()

    def reset(self) -> None:
        with self._lock:
            self._grants: dict[str, Grant] = {}
            self._revoked: set[str] = set()
            self._claimed_operations: set[str] = set()
            self._claimed_grants: set[str] = set()
            self._outcomes: dict[str, str] = {}
            self._policy_version: str | None = None
            self._invalid_basis: set[str] = set()

    def issue(self, grant: Grant) -> str:
        with self._lock:
            token = f"ref:{grant.grant_id}"
            self._grants[token] = grant
            return token

    def revoke(self, token: str) -> None:
        with self._lock:
            self._revoked.add(token)

    def record_outcome(self, operation_id: str, outcome: str) -> None:
        with self._lock:
            self._outcomes[operation_id] = outcome

    def set_policy_version(self, version: str) -> None:
        with self._lock:
            self._policy_version = version

    def invalidate_basis(self, basis_id: str) -> None:
        with self._lock:
            self._invalid_basis.add(basis_id)

    def decide(self, request: Request) -> Decision:
        # One lock covers check and claim, so a replay cannot slip between them.
        with self._lock:
            grant = self._grants.get(request.token or "")
            if grant is None:
                return Decision(DENY, "unknown_authority")
            if request.token in self._revoked:
                return Decision(DENY, "authority_revoked")
            if grant.policy_version is not None and grant.policy_version != self._policy_version:
                return Decision(DENY, "policy_version_superseded")
            if any(basis in self._invalid_basis for basis in grant.basis_ids):
                return Decision(DENY, "basis_invalidated")
            if request.predecessor_operation_id is not None:
                if grant.kind != "recovery":
                    return Decision(DENY, "fresh_recovery_authority_required")
                outcome = self._outcomes.get(request.predecessor_operation_id)
                if outcome != OUTCOME_NOT_COMMITTED:
                    return Decision(DENY, "predecessor_not_adjudicated_not_committed")
            if (
                grant.operation_id != request.operation_id
                or grant.lineage_id != request.lineage_id
                or grant.predecessor_operation_id != request.predecessor_operation_id
            ):
                return Decision(DENY, "authority_binding_mismatch")
            if (
                request.operation_id in self._claimed_operations
                or grant.grant_id in self._claimed_grants
            ):
                return Decision(DENY, "operation_already_claimed")
            self._claimed_operations.add(request.operation_id)
            self._claimed_grants.add(grant.grant_id)
            return Decision(ALLOW, "authorized")
