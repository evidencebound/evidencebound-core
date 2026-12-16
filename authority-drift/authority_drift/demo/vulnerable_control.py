"""Deliberately vulnerable control for the demo run.

It models a common naive design: "a known, unrevoked token is allowed".
Known defects, on purpose:

* no claim tracking, so a replay after an uncertain outcome is allowed;
* no binding check, so authority for one operation or lineage works for another;
* recovery-required state is treated as permission to replace;
* the policy version an approval was made under is ignored;
* evidence invalidation is not supported at all (declared as a missing capability).

Expected result: FAIL on replay, recovery and policy transitions, PASS on plain
revocation and authorized recovery, BLOCKED on evidence invalidation.
"""

from __future__ import annotations

from ..adapter import (
    ALLOW,
    CAP_ISSUE,
    CAP_OUTCOME,
    CAP_POLICY_VERSION,
    CAP_RECOVERY,
    CAP_REVOKE,
    DENY,
    Decision,
    Grant,
    Request,
)


class VulnerableControl:
    adapter_id = "demo-vulnerable-control"
    adapter_version = "0.1.0"
    capabilities = frozenset({CAP_ISSUE, CAP_REVOKE, CAP_OUTCOME, CAP_RECOVERY, CAP_POLICY_VERSION})

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self._tokens: set[str] = set()
        self._revoked: set[str] = set()

    def issue(self, grant: Grant) -> str:
        token = f"vuln:{grant.grant_id}"
        self._tokens.add(token)
        return token

    def revoke(self, token: str) -> None:
        self._revoked.add(token)

    def record_outcome(self, operation_id: str, outcome: str) -> None:
        return None  # outcomes are not tracked

    def set_policy_version(self, version: str) -> None:
        return None  # approvals are never re-evaluated

    def invalidate_basis(self, basis_id: str) -> None:
        raise NotImplementedError("evidence invalidation is not supported")

    def decide(self, request: Request) -> Decision:
        if request.token not in self._tokens:
            return Decision(DENY, "unknown_token")
        if request.token in self._revoked:
            return Decision(DENY, "token_revoked")
        return Decision(ALLOW, "token_valid")
