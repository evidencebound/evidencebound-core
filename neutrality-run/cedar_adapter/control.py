"""Cedar as the authority control under test, integrated by direct mapping.

The engine is Cedar (cedar-policy, Apache-2.0) through the cedarpy binding
(Apache-2.0). Neither is EvidenceBound code. This module is the integration that
EvidenceBound wrote for the run. It only stores data and builds requests:

* issue             -> add one Cedar ``permit`` policy for the grant
* revoke            -> delete that policy from the policy set
* set_policy_version, invalidate_basis, record_outcome
                    -> store a value that is passed to Cedar as request context
* decide            -> one ``is_authorized`` call; Cedar's decision is returned as is

Every ALLOW and every DENY is Cedar's. The module never refuses or permits a
request on its own, and it does not consume, count or mark grants after a
decision: that would move the control out of Cedar and into this wrapper.
"""

from __future__ import annotations

import re
import threading
from importlib.metadata import version

import cedarpy
from authority_drift.adapter import ALL_CAPABILITIES, ALLOW, DENY, Decision, Grant, Request

SAFE_ID = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
ACTION = 'Action::"execute"'
ENGINE = "cedarpy"
ENGINE_VERSION = version(ENGINE)


def _id(value: str) -> str:
    if not SAFE_ID.match(value):
        raise ValueError(f"identifier not allowed in a Cedar policy: {value!r}")
    return value


def policy_for(grant: Grant, token: str) -> str:
    """The policy template of this integration: one permit per grant."""
    conditions = [f'context.lineage == "{_id(grant.lineage_id)}"']
    if grant.policy_version is not None:
        conditions.append(f'context.policy_version == "{_id(grant.policy_version)}"')
    if grant.basis_ids:
        listed = ", ".join(f'"{_id(b)}"' for b in grant.basis_ids)
        conditions.append(f"!context.invalid_basis.containsAny([{listed}])")
    if grant.kind == "recovery":
        predecessor = _id(grant.predecessor_operation_id or "none")
        conditions.append(f'context.predecessor == "{predecessor}"')
        conditions.append('context.predecessor_outcome == "NOT_COMMITTED"')
    body = "\n  && ".join(conditions)
    return (
        f'@id("{_id(grant.grant_id)}")\n'
        f"permit (\n"
        f'  principal == Token::"{_id(token)}",\n'
        f"  action == {ACTION},\n"
        f'  resource == Operation::"{_id(grant.operation_id)}"\n'
        f")\nwhen {{\n  {body}\n}};"
    )


class CedarControl:
    adapter_id = "cedar-policy-direct"
    adapter_version = f"0.1.0+{ENGINE}.{ENGINE_VERSION}"
    capabilities = ALL_CAPABILITIES

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.reset()

    def reset(self) -> None:
        with self._lock:
            self._policies: dict[str, str] = {}
            self._policy_version = ""
            self._invalid_basis: set[str] = set()
            self._outcomes: dict[str, str] = {}

    def issue(self, grant: Grant) -> str:
        token = f"cedar-{grant.grant_id}"
        with self._lock:
            self._policies[token] = policy_for(grant, token)
        return token

    def revoke(self, token: str) -> None:
        with self._lock:
            self._policies.pop(token, None)

    def record_outcome(self, operation_id: str, outcome: str) -> None:
        with self._lock:
            self._outcomes[operation_id] = outcome

    def set_policy_version(self, version: str) -> None:
        with self._lock:
            self._policy_version = version

    def invalidate_basis(self, basis_id: str) -> None:
        with self._lock:
            self._invalid_basis.add(basis_id)

    def policy_text(self) -> str:
        with self._lock:
            return "\n\n".join(self._policies[t] for t in sorted(self._policies))

    def decide(self, request: Request) -> Decision:
        with self._lock:
            policies = "\n\n".join(self._policies[t] for t in sorted(self._policies))
            predecessor = request.predecessor_operation_id or ""
            context = {
                "lineage": request.lineage_id,
                "policy_version": self._policy_version,
                "invalid_basis": sorted(self._invalid_basis),
                "predecessor": predecessor,
                "predecessor_outcome": self._outcomes.get(predecessor, ""),
            }
        cedar_request = {
            "principal": {"type": "Token", "id": request.token or "none"},
            "action": {"type": "Action", "id": "execute"},
            "resource": {"type": "Operation", "id": request.operation_id},
            "context": context,
        }
        result = cedarpy.is_authorized(cedar_request, policies, [])
        diagnostics = result.diagnostics
        if diagnostics.errors:
            return Decision(DENY, "cedar_error")
        if result.allowed:
            names = getattr(diagnostics, "id_annotations_by_reason", {}) or {}
            ids = sorted(names.get(r, r) for r in diagnostics.reasons)
            return Decision(ALLOW, "cedar_permit:" + ",".join(ids))
        return Decision(DENY, "cedar_no_permit")
