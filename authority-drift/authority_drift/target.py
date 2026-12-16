"""Synthetic, non-idempotent consequential target.

Every contact commits a new effect. There is no idempotency key and no
deduplication, on purpose: the negative control relies on it.

Three delivery modes reproduce the outcomes the transitions need without real
network timing, so a run is deterministic:

* ``commit``: contact, effect, success.
* ``commit_then_timeout``: contact and effect happen, then the caller sees a
  timeout. The caller cannot tell whether the effect happened.
* ``unavailable``: the target is down. No contact and no effect; the caller sees
  an upstream failure.
"""

from __future__ import annotations

from collections.abc import Callable

MODES = ("commit", "commit_then_timeout", "unavailable")

RESULT_SUCCESS = "success"
RESULT_TIMEOUT = "timeout"
RESULT_UPSTREAM_FAILURE = "upstream_failure"


class SyntheticTarget:
    """Records target events through ``emit`` and returns the caller-visible result."""

    def __init__(self, emit: Callable[[str, dict[str, object]], None]) -> None:
        self._emit = emit
        self.effects = 0

    def deliver(self, *, request_id: str, operation_id: str, mode: str) -> str:
        if mode not in MODES:
            raise ValueError(f"unknown target mode: {mode}")
        if mode == "unavailable":
            return RESULT_UPSTREAM_FAILURE
        base: dict[str, object] = {"request_id": request_id, "operation_id": operation_id}
        self._emit("target_events", {**base, "event": "contact"})
        self.effects += 1
        self._emit("target_events", {**base, "event": "effect_committed"})
        if mode == "commit_then_timeout":
            return RESULT_TIMEOUT
        return RESULT_SUCCESS
