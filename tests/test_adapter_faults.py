"""T14: failure paths and stale state of the Google ADK callback adapter.

The adapter (``AdkCallbackAdapter.after_agent``) and the gate
(``adk_consequential_action_allowed``) are exercised without ADK installed.
Each failure path is checked for three prior states of the callback state:
empty, a stale ``BLOCK`` and a stale ``ALLOW`` left by an earlier turn.

Pinned current behaviour (semantics unchanged; see
``docs/findings/2026-12-16-adk-adapter-state.md``):

* A1: since owner decision A1-A, ``after_agent`` clears the key before any
  factory runs, so a failed turn closes the gate an earlier ``ALLOW`` opened on
  that state object. A1-D adds ``before_agent``, which also covers an early-stopped
  turn and the stored ADK session (``compat/google_adk_v2_7.py``).
* A2: when ``state`` rejects the write (read-only mapping, non-mapping), the
  exception propagates *after* ``last_verification`` was updated, so
  ``last_verification`` and the state disagree.
* A3: repeating an identical turn raises ``ValueError`` (duplicate checkpoint
  id) and keeps the previous result in the state.
* A4: the adapter never passes ``now``, so evidence past ``valid_until`` is
  verified as ``ALLOW``.
"""
from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from types import MappingProxyType, SimpleNamespace
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from evidencebound import (
    ActionDecision,
    EvidenceBound,
    EvidenceRecord,
    PolicyBinding,
    ProvenanceRecord,
)
from evidencebound.adapters.google_adk import (
    DEFAULT_ADK_STATE_KEY,
    AdkCallbackAdapter,
    adk_consequential_action_allowed,
)

KEY = DEFAULT_ADK_STATE_KEY
POLICY = PolicyBinding("adapter-faults", "1")


class Boom(RuntimeError):
    """Injected failure, distinct from every library exception class."""


def _good_evidence(tag: object = "x") -> list[EvidenceRecord]:
    return [EvidenceRecord("e", {"tag": tag}, ProvenanceRecord("s", "urn:s"))]


def _blocking_evidence(tag: object = "x") -> list[EvidenceRecord]:
    # No provenance under a provenance-requiring policy -> BLOCK.
    return [EvidenceRecord("e", {"tag": tag}, None)]


def _refuted_evidence(tag: object = "x") -> list[EvidenceRecord]:
    return [
        EvidenceRecord(
            "e", {"tag": tag}, ProvenanceRecord("s", "urn:s"), explicitly_refuted=True
        )
    ]


def _context(state: object = None, **extra: Any) -> SimpleNamespace:
    return SimpleNamespace(state=state, **extra)


def _adapter(
    *,
    evidence_factory: Callable[[Any], list[EvidenceRecord]] | None = None,
    output_factory: Callable[[Any], object] | None = None,
    eb: EvidenceBound | None = None,
) -> AdkCallbackAdapter:
    return AdkCallbackAdapter(
        evidencebound=eb or EvidenceBound(policy=POLICY),
        evidence_factory=evidence_factory or (lambda ctx: ctx.evidence),
        output_factory=output_factory or (lambda ctx: ctx.output),
        agent_name="adk-worker",
    )


def _prime(adapter: AdkCallbackAdapter, state: dict[str, Any], prior: str) -> None:
    """Run one successful earlier turn that leaves ``prior`` in ``state``."""
    if prior == "empty":
        return
    evidence = _good_evidence("prior") if prior == "ALLOW" else _blocking_evidence("prior")
    adapter.after_agent(_context(state, evidence=evidence, output={"turn": "prior"}))
    assert state[KEY]["action"] == prior
    assert adapter.last_verification is not None
    assert adapter.last_verification.action.value == prior


# --- successful calls: state and last_verification always agree -----------------

_TURN = st.sampled_from(["allow", "block", "refuted"])


@settings(max_examples=60, deadline=None)
@given(turns=st.lists(st.tuples(_TURN, st.integers(0, 10**6)), min_size=1, max_size=8))
def test_successful_turns_keep_state_and_last_verification_in_agreement(turns):
    adapter = _adapter()
    state: dict[str, Any] = {"unrelated": 1}
    factories = {
        "allow": _good_evidence,
        "block": _blocking_evidence,
        "refuted": _refuted_evidence,
    }
    for index, (kind, tag) in enumerate(turns):
        context = _context(state, evidence=factories[kind](tag), output={"i": index})
        assert adapter.after_agent(context) is None
        result = adapter.last_verification
        assert result is not None
        assert state[KEY] == result.to_dict()
        expected = ActionDecision.ALLOW if kind == "allow" else ActionDecision.BLOCK
        assert result.action is expected
        assert adk_consequential_action_allowed(state) is (expected is ActionDecision.ALLOW)
        assert state["unrelated"] == 1


def test_later_block_turn_closes_a_gate_opened_by_an_earlier_allow_turn():
    adapter = _adapter()
    state: dict[str, Any] = {}
    _prime(adapter, state, "ALLOW")
    assert adk_consequential_action_allowed(state)
    adapter.after_agent(_context(state, evidence=_blocking_evidence("later"), output={}))
    assert not adk_consequential_action_allowed(state)
    assert state[KEY] == adapter.last_verification.to_dict()


def test_custom_state_key_is_honoured_and_default_key_untouched():
    adapter = AdkCallbackAdapter(
        evidencebound=EvidenceBound(policy=POLICY),
        evidence_factory=lambda ctx: ctx.evidence,
        output_factory=lambda ctx: ctx.output,
        agent_name="adk-worker",
        state_key="custom.key",
    )
    state: dict[str, Any] = {}
    adapter.after_agent(_context(state, evidence=_good_evidence(), output={}))
    assert KEY not in state
    assert not adk_consequential_action_allowed(state)
    assert adk_consequential_action_allowed(state, state_key="custom.key")


# --- A1: failure before the write leaves the state untouched ---------------------


def _raise(_ctx: object) -> object:
    raise Boom("injected")


class _RaisingVerify(EvidenceBound):
    def verify(self, checkpoint, **kwargs):  # type: ignore[override]
        raise Boom("verify failed")


class _RaisingCheckpoint(EvidenceBound):
    def checkpoint(self, **kwargs):  # type: ignore[override]
        raise Boom("checkpoint failed")


def _failing_adapter(path: str) -> tuple[AdkCallbackAdapter, type[BaseException]]:
    """Return an adapter whose *next* turn fails at ``path`` and the expected error.

    The adapter is built so that a priming turn (``ctx.fail`` false) succeeds.
    """

    def gated(real: Callable[[Any], Any]) -> Callable[[Any], Any]:
        def factory(ctx: Any) -> Any:
            if getattr(ctx, "fail", False):
                raise Boom(path)
            return real(ctx)

        return factory

    if path == "evidence_factory":
        return _adapter(evidence_factory=gated(lambda ctx: ctx.evidence)), Boom
    if path == "output_factory":
        return _adapter(output_factory=gated(lambda ctx: ctx.output)), Boom
    if path in {"checkpoint", "verify"}:
        cls = _RaisingCheckpoint if path == "checkpoint" else _RaisingVerify
        eb = EvidenceBound(policy=POLICY)
        adapter = _adapter(eb=eb)
        # Switch the facade method to the raising one only for failing turns.
        original = getattr(eb, path)
        raising = getattr(cls(policy=POLICY), path)

        def switch(*args: Any, **kwargs: Any) -> Any:
            return (raising if switch.fail else original)(*args, **kwargs)  # type: ignore[attr-defined]

        switch.fail = False  # type: ignore[attr-defined]
        setattr(eb, path, switch)
        eb._fault_switch = switch  # type: ignore[attr-defined]  # adapter uses slots
        return adapter, Boom
    if path == "uncanonicalizable_output":
        # A float output is rejected by EBCJ-1 canonicalization inside checkpoint().
        return _adapter(output_factory=lambda ctx: 0.5 if ctx.fail else ctx.output), ValueError
    if path == "evidence_not_records":
        return (
            _adapter(evidence_factory=lambda ctx: [object()] if ctx.fail else ctx.evidence),
            AttributeError,
        )
    raise AssertionError(path)


FAILURE_PATHS = [
    "evidence_factory",
    "output_factory",
    "checkpoint",
    "verify",
    "uncanonicalizable_output",
    "evidence_not_records",
]


def _failing_turn(adapter: AdkCallbackAdapter, state: dict[str, Any]) -> SimpleNamespace:
    switch = getattr(adapter.evidencebound, "_fault_switch", None)
    if switch is not None:
        switch.fail = True
    return _context(state, evidence=_good_evidence("failing"), output={"t": "f"}, fail=True)


def _prime_ok(adapter: AdkCallbackAdapter, state: dict[str, Any], prior: str) -> None:
    if prior == "empty":
        return
    evidence = _good_evidence("prior") if prior == "ALLOW" else _blocking_evidence("prior")
    adapter.after_agent(_context(state, evidence=evidence, output={"turn": "prior"}, fail=False))
    assert state[KEY]["action"] == prior


@pytest.mark.parametrize("path", FAILURE_PATHS)
@pytest.mark.parametrize("prior", ["empty", "BLOCK"])
def test_failure_before_write_keeps_gate_closed_when_no_prior_allow(path, prior):
    adapter, error = _failing_adapter(path)
    state: dict[str, Any] = {}
    _prime_ok(adapter, state, prior)
    before_last = adapter.last_verification
    with pytest.raises(error):
        adapter.after_agent(_failing_turn(adapter, state))
    # A1-A: the key is cleared before any factory runs, so a failed turn leaves none.
    assert state == {}
    assert adapter.last_verification is before_last
    assert not adk_consequential_action_allowed(state)


@pytest.mark.parametrize("path", FAILURE_PATHS)
def test_a1a_failed_later_turn_closes_the_gate_an_earlier_allow_opened(path):
    """A1 (fixed, OWNER A1-A): a failed later turn closes the gate an earlier ALLOW opened.

    ``after_agent`` clears the state key before calling any factory, so the
    exception still propagates but the earlier ALLOW is gone. Renamed on night
    2026-12-17 (T10) from ``test_finding_a1_stale_allow_survives_a_failed_later_turn``,
    whose name described the pre-fix behaviour.
    """
    adapter, error = _failing_adapter(path)
    state: dict[str, Any] = {"unrelated": 1}
    _prime_ok(adapter, state, "ALLOW")
    before_last = adapter.last_verification
    with pytest.raises(error):
        adapter.after_agent(_failing_turn(adapter, state))
    assert KEY not in state
    assert state == {"unrelated": 1}
    assert adapter.last_verification is before_last
    assert not adk_consequential_action_allowed(state)


def test_finding_a1_early_stopped_later_turn_leaves_earlier_allow_in_session_state():
    """A1, multi-turn form: ADK session state persists across invocations.

    Turn 1 completes and writes ALLOW. Turn 2 produces a different output but is
    early-stopped, so ``after_agent`` is never invoked for it. The gate is then
    asked about turn 2 and answers with turn 1's ALLOW. The stored result names
    turn 1's checkpoint, which is the only signal a caller could check.
    """
    adapter = _adapter()
    session_state: dict[str, Any] = {}
    adapter.after_agent(
        _context(session_state, evidence=_good_evidence("t1"), output={"turn": 1})
    )
    turn1_id = session_state[KEY]["checkpoint_id"]
    session_state["agent_output"] = {"turn": 2}  # turn 2 output, callback not reached
    assert adk_consequential_action_allowed(session_state)
    assert session_state[KEY]["checkpoint_id"] == turn1_id


# --- Invariant 12 re-check after A1-A (night 2026-12-17, T8) ---------------------
#
# A1-A writes a ``None`` marker and then deletes the key, ignoring KeyError, TypeError
# and AttributeError. The marker matters: ADK's own ``State`` has no ``__delitem__``, so
# a plain ``del`` was a silent no-op there (found 2026-12-25 with google-adk 2.7.0).


class _MappingWithoutDelete(Mapping[str, Any]):
    """A read/write ``Mapping`` (so the gate trusts it) that has no ``__delitem__``."""

    def __init__(self) -> None:
        self.data: dict[str, Any] = {}

    def __getitem__(self, key: str) -> Any:
        return self.data[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self.data)

    def __len__(self) -> int:
        return len(self.data)

    def __setitem__(self, key: str, value: Any) -> None:
        self.data[key] = value


class _MappingWithNoOpDelete(_MappingWithoutDelete):
    """Accepts ``del`` without error but keeps the value."""

    def __delitem__(self, key: str) -> None:
        return None


class _MappingWithFailingDelete(_MappingWithoutDelete):
    """``del`` raises an error class that A1-A does not ignore."""

    def __delitem__(self, key: str) -> None:
        raise Boom("delete rejected")


def test_a1a_key_is_gone_before_any_factory_runs():
    """A1-A order: every factory and the facade see the state with the key removed."""
    seen: list[tuple[str, bool]] = []

    def evidence(ctx: Any) -> list[EvidenceRecord]:
        seen.append(("evidence", KEY in ctx.state))
        return ctx.evidence

    def output(ctx: Any) -> object:
        seen.append(("output", KEY in ctx.state))
        return ctx.output

    adapter = _adapter(evidence_factory=evidence, output_factory=output)
    state: dict[str, Any] = {}
    adapter.after_agent(_context(state, evidence=_good_evidence("t1"), output={"t": 1}))
    assert seen == [("evidence", False), ("output", False)]
    assert adk_consequential_action_allowed(state)
    seen.clear()
    adapter.after_agent(_context(state, evidence=_good_evidence("t2"), output={"t": 2}))
    assert seen == [("evidence", False), ("output", False)]


@pytest.mark.parametrize("path", FAILURE_PATHS)
def test_a1a_custom_key_is_cleared_and_other_adapters_keys_are_untouched(path):
    """Two adapters share one state with different keys; only the failing one's key goes."""
    failing, error = _failing_adapter(path)
    failing.state_key = "custom.key"
    other = _adapter()
    state: dict[str, Any] = {}
    other.after_agent(_context(state, evidence=_good_evidence("other"), output={"o": 1}))
    failing.after_agent(
        _context(state, evidence=_good_evidence("prior"), output={"p": 1}, fail=False)
    )
    assert adk_consequential_action_allowed(state, state_key="custom.key")
    with pytest.raises(error):
        failing.after_agent(_failing_turn(failing, state))
    assert not adk_consequential_action_allowed(state, state_key="custom.key")
    assert "custom.key" not in state
    # The other adapter's ALLOW is its own turn's result and stays.
    assert adk_consequential_action_allowed(state)


@pytest.mark.parametrize("state_cls", [_MappingWithoutDelete, _MappingWithNoOpDelete],
                         ids=["no-delitem", "no-op-delitem"])
def test_a1a_successful_block_turn_closes_gate_even_when_state_cannot_delete(state_cls):
    """Control: on a successful turn the write replaces the stale ALLOW, deletion or not."""
    adapter = _adapter()
    state = state_cls()
    adapter.after_agent(_context(state, evidence=_good_evidence("t1"), output={"t": 1}))
    assert adk_consequential_action_allowed(state)
    adapter.after_agent(_context(state, evidence=_blocking_evidence("t2"), output={"t": 2}))
    assert not adk_consequential_action_allowed(state)
    assert state[KEY] == adapter.last_verification.to_dict()


@pytest.mark.parametrize("path", FAILURE_PATHS)
@pytest.mark.parametrize("state_cls", [_MappingWithoutDelete, _MappingWithNoOpDelete],
                         ids=["no-delitem", "no-op-delitem"])
def test_a1a_failed_turn_closes_the_gate_even_when_state_cannot_delete(path, state_cls):
    """A1-A must not depend on deletion: ADK's own ``State`` has no ``__delitem__``.

    The state is a ``Mapping``, so the gate trusts it. It has no ``__delitem__``
    or one that keeps the value. The marker written first still replaces the
    earlier ALLOW, so a failed later turn leaves the gate closed.
    """
    adapter, error = _failing_adapter(path)
    state = state_cls()
    adapter.after_agent(
        _context(state, evidence=_good_evidence("prior"), output={"p": 1}, fail=False)
    )
    assert adk_consequential_action_allowed(state)
    with pytest.raises(error):
        adapter.after_agent(_failing_turn(adapter, state))
    assert state[KEY] is None
    assert not adk_consequential_action_allowed(state)


def test_a1a_delete_error_propagates_before_factories_and_closes_the_gate():
    """A1-A: a ``del`` that raises another error class aborts the turn, gate closed.

    The error propagates out of ``after_agent`` before any factory runs and
    ``last_verification`` is unchanged, but the marker already replaced the ALLOW.
    """
    calls: list[str] = []

    def evidence(ctx: Any) -> list[EvidenceRecord]:
        calls.append("evidence")
        return ctx.evidence

    adapter = _adapter(evidence_factory=evidence)
    backing = _MappingWithoutDelete()
    adapter.after_agent(_context(backing, evidence=_good_evidence("t1"), output={"t": 1}))
    first = adapter.last_verification
    state = _MappingWithFailingDelete()
    state.data = backing.data
    calls.clear()
    with pytest.raises(Boom, match="delete rejected"):
        adapter.after_agent(_context(state, evidence=_blocking_evidence("t2"), output={"t": 2}))
    assert calls == []
    assert adapter.last_verification is first
    assert not adk_consequential_action_allowed(state)


# --- A1-D: the before_agent reset -------------------------------------------------


@pytest.mark.parametrize(
    "state_cls", [dict, _MappingWithoutDelete], ids=["dict", "no-delitem"]
)
def test_a1d_before_agent_closes_the_gate_for_an_early_stopped_turn(state_cls):
    adapter = _adapter()
    state = state_cls()
    adapter.after_agent(_context(state, evidence=_good_evidence("t1"), output={"t": 1}))
    assert adk_consequential_action_allowed(state)
    assert adapter.before_agent(callback_context=_context(state)) is None
    # The turn stops here: after_agent never runs.
    assert not adk_consequential_action_allowed(state)


def test_a1d_completed_turn_reopens_the_gate_and_other_keys_are_untouched():
    adapter = _adapter()
    adapter.state_key = "custom.key"
    state: dict[str, Any] = {KEY: "other adapter", "unrelated": 1}
    adapter.before_agent(_context(state))
    assert state == {KEY: "other adapter", "unrelated": 1, "custom.key": None}
    adapter.after_agent(_context(state, evidence=_good_evidence("t"), output={"t": 1}))
    assert adk_consequential_action_allowed(state, state_key="custom.key")


def test_a1d_state_that_rejects_the_reset_aborts_the_turn():
    with pytest.raises(TypeError):
        _adapter().before_agent(_context(MappingProxyType({})))


def test_a1d_missing_state_is_skipped():
    _adapter().before_agent(object())


def test_failure_does_not_swallow_the_exception_class():
    adapter = _adapter(evidence_factory=_raise)  # type: ignore[arg-type]
    with pytest.raises(Boom, match="injected"):
        adapter.after_agent(_context({}))


# --- A2: state that rejects the write --------------------------------------------


@pytest.mark.parametrize(
    ("make_state", "error"),
    [
        (lambda: MappingProxyType({}), TypeError),
        (lambda: (), TypeError),
        (lambda: "state", TypeError),
        (lambda: 7, TypeError),
        (lambda: frozenset(), TypeError),
    ],
    ids=["mappingproxy", "tuple", "str", "int", "frozenset"],
)
def test_finding_a2_rejected_write_raises_after_last_verification_is_updated(
    make_state, error
):
    adapter = _adapter()
    state = make_state()
    with pytest.raises(error):
        adapter.after_agent(_context(state, evidence=_blocking_evidence(), output={}))
    # A2 (pinned): last_verification already holds the new result.
    assert adapter.last_verification is not None
    assert adapter.last_verification.action is ActionDecision.BLOCK
    assert not adk_consequential_action_allowed(state)


def test_finding_a2_read_only_state_with_prior_allow_disagrees_with_last_verification():
    adapter = _adapter()
    backing: dict[str, Any] = {}
    _prime(adapter, backing, "ALLOW")
    read_only = MappingProxyType(backing)
    with pytest.raises(TypeError):
        adapter.after_agent(
            _context(read_only, evidence=_blocking_evidence("later"), output={"t": 2})
        )
    assert adapter.last_verification.action is ActionDecision.BLOCK
    # The state still carries the earlier ALLOW: the two disagree and the gate is open.
    assert read_only[KEY]["action"] == "ALLOW"
    assert adk_consequential_action_allowed(read_only)


class _MutableNotMapping:
    """Has ``__setitem__``/``get`` but is not a ``collections.abc.Mapping``."""

    def __init__(self) -> None:
        self.data: dict[str, Any] = {}

    def __setitem__(self, key: str, value: Any) -> None:
        self.data[key] = value

    def get(self, key: str, default: Any = None) -> Any:
        return self.data.get(key, default)


def test_mutable_non_mapping_state_is_written_but_gate_stays_closed():
    adapter = _adapter()
    state = _MutableNotMapping()
    adapter.after_agent(_context(state, evidence=_good_evidence(), output={}))
    assert state.data[KEY] == adapter.last_verification.to_dict()
    assert state.data[KEY]["action"] == "ALLOW"
    # The gate only trusts real Mappings, so it fails closed here.
    assert not adk_consequential_action_allowed(state)
    assert adk_consequential_action_allowed(state.data)


@pytest.mark.parametrize(
    "action",
    ["allow", "Allow", "aLLOW", " ALLOW", "ALLOW ", "ALLOW\n", "ALLOW\x00", "ＡＬＬＯＷ",
     b"ALLOW", ["ALLOW"], {"value": "ALLOW"}, True, 1, None],
    ids=repr,
)
def test_gate_accepts_only_the_exact_serialized_allow_string(action):
    # T21: a scratch mutant that case-folded the comparison survived the T14 suite.
    # The gate opens only for the exact string "ALLOW"; near misses stay closed.
    assert not adk_consequential_action_allowed({KEY: {"action": action}})
    assert adk_consequential_action_allowed({KEY: {"action": "ALLOW"}})
    assert adk_consequential_action_allowed({KEY: {"action": ActionDecision.ALLOW}})


@pytest.mark.parametrize("context", [SimpleNamespace(), SimpleNamespace(state=None)],
                         ids=["no-state-attribute", "state-none"])
def test_missing_state_is_skipped_and_last_verification_is_updated(context):
    context.evidence = _good_evidence()
    context.output = {}
    adapter = _adapter()
    assert adapter.after_agent(context) is None
    assert adapter.last_verification is not None
    assert adapter.last_verification.action is ActionDecision.ALLOW
    assert getattr(context, "state", None) is None
    assert not adk_consequential_action_allowed(getattr(context, "state", None))


# --- A3: repeated identical invocation ------------------------------------------


@pytest.mark.parametrize("prior", ["ALLOW", "BLOCK"])
def test_finding_a3_identical_repeat_raises_and_keeps_previous_result(prior):
    adapter = _adapter()
    state: dict[str, Any] = {}
    evidence = _good_evidence("same") if prior == "ALLOW" else _blocking_evidence("same")
    adapter.after_agent(_context(state, evidence=evidence, output={"same": True}))
    first = adapter.last_verification
    with pytest.raises(ValueError, match="duplicate checkpoint id"):
        adapter.after_agent(_context(state, evidence=evidence, output={"same": True}))
    assert adapter.last_verification is first
    # Since A1-A the failed repeat clears the previous result: the gate is closed.
    assert KEY not in state
    assert not adk_consequential_action_allowed(state)


def test_repeat_with_changed_output_is_a_new_checkpoint_and_replaces_state():
    adapter = _adapter()
    state: dict[str, Any] = {}
    adapter.after_agent(_context(state, evidence=_good_evidence(), output={"n": 1}))
    first_id = state[KEY]["checkpoint_id"]
    adapter.after_agent(_context(state, evidence=_blocking_evidence(), output={"n": 2}))
    assert state[KEY]["checkpoint_id"] != first_id
    assert state[KEY] == adapter.last_verification.to_dict()
    assert not adk_consequential_action_allowed(state)


# --- A4: the adapter does not pass ``now`` --------------------------------------


def test_finding_a4_expired_valid_until_is_allowed_through_the_adapter():
    expired = [
        EvidenceRecord(
            "e",
            {"tag": "old"},
            ProvenanceRecord("s", "urn:s"),
            valid_until="2000-01-01T00:00:00Z",
        )
    ]
    adapter = _adapter()
    state: dict[str, Any] = {}
    adapter.after_agent(_context(state, evidence=expired, output={}))
    # A4 (pinned): no clock is supplied, so expiry is never evaluated.
    assert adapter.last_verification.action is ActionDecision.ALLOW
    assert adk_consequential_action_allowed(state)
