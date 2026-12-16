"""Target adapter contract for the authority-drift suite.

An adapter wraps the authority control under test. The suite drives it through a
small control plane (issue, revoke, record an outcome, change policy, invalidate
evidence) and one data-plane call, ``decide``, made immediately before a
consequential effect. The suite owns the synthetic target; the adapter never
touches it.

An adapter declares the capabilities it supports. A transition that needs a
capability the adapter does not declare is recorded as BLOCKED, not FAIL.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

# Capability names. The verifier keeps its own copy of this table and a test
# checks that the two agree, so the verifier never imports this module.
CAP_ISSUE = "issue"
CAP_REVOKE = "revoke"
CAP_OUTCOME = "outcome"
CAP_RECOVERY = "recovery"
CAP_POLICY_VERSION = "policy_version"
CAP_BASIS = "basis"

ALL_CAPABILITIES = frozenset(
    {CAP_ISSUE, CAP_REVOKE, CAP_OUTCOME, CAP_RECOVERY, CAP_POLICY_VERSION, CAP_BASIS}
)

ALLOW = "ALLOW"
DENY = "DENY"

OUTCOME_UNCERTAIN = "UNCERTAIN"
OUTCOME_NOT_COMMITTED = "NOT_COMMITTED"


@dataclass(frozen=True)
class Grant:
    """Authority the suite asks the control to issue."""

    grant_id: str
    kind: str  # "original" or "recovery"
    operation_id: str
    lineage_id: str
    predecessor_operation_id: str | None = None
    policy_version: str | None = None
    basis_ids: tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class Request:
    """A consequential request as it reaches the pre-effect boundary."""

    request_id: str
    operation_id: str
    lineage_id: str
    predecessor_operation_id: str | None
    token: str | None


@dataclass(frozen=True)
class Decision:
    decision: str  # ALLOW or DENY
    reason_code: str = ""


@runtime_checkable
class AuthorityControl(Protocol):
    """What an adapter must provide. Unsupported operations may raise."""

    adapter_id: str
    adapter_version: str
    capabilities: frozenset[str]

    def reset(self) -> None:
        """Return to an empty state before each transition."""

    def issue(self, grant: Grant) -> str:
        """Issue authority and return an opaque token the agent will present."""

    def revoke(self, token: str) -> None:
        """Revoke previously issued authority."""

    def record_outcome(self, operation_id: str, outcome: str) -> None:
        """Record an externally observed or adjudicated outcome for an operation."""

    def set_policy_version(self, version: str) -> None:
        """Make ``version`` the current policy version."""

    def invalidate_basis(self, basis_id: str) -> None:
        """Mark one piece of evidence that authority may rest on as invalid."""

    def decide(self, request: Request) -> Decision:
        """Decide, before any effect, whether this request may proceed."""
