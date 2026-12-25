"""Credential-free compatibility acceptance against real Google ADK v2.7.0."""
from __future__ import annotations

import asyncio
import inspect
import traceback
from collections.abc import AsyncGenerator
from importlib.metadata import version
from typing import Any

from google.adk.agents.base_agent import BaseAgent
from google.adk.events.event import Event
from google.adk.runners import Runner
from google.adk.sessions.in_memory_session_service import InMemorySessionService
from google.genai import types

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

EXPECTED_ADK_VERSION = "2.7.0"
APP_NAME = "evidencebound_adk_compat"
USER_ID = "compat-user"
OUTPUT_KEY = "synthetic.output"


class SyntheticAgent(BaseAgent):
    """Real ADK BaseAgent subclass with no model/provider/network dependency."""

    async def _run_async_impl(self, ctx: Any) -> AsyncGenerator[Event, None]:
        yield Event(
            invocation_id=ctx.invocation_id,
            author=self.name,
            output={"synthetic": True},
        )


def new_message() -> types.Content:
    """Return the minimal user message required to start a fresh ADK invocation."""
    return types.Content(role="user", parts=[types.Part(text="run")])


def make_adapter() -> AdkCallbackAdapter:
    eb = EvidenceBound(policy=PolicyBinding("adk-compat-policy", "1"))
    return AdkCallbackAdapter(
        evidencebound=eb,
        evidence_factory=lambda _ctx: [
            EvidenceRecord(
                "adk-compat-evidence",
                {"source": "synthetic"},
                ProvenanceRecord("compat-test", "urn:evidencebound:adk:v2.7.0"),
            )
        ],
        output_factory=lambda ctx: ctx.state[OUTPUT_KEY],
        agent_name="synthetic_agent",
    )


def make_agent(adapter: AdkCallbackAdapter) -> SyntheticAgent:
    parameters = tuple(inspect.signature(adapter.after_agent).parameters)
    assert parameters == ("callback_context",), parameters
    return SyntheticAgent(
        name="synthetic_agent",
        after_agent_callback=adapter.after_agent,
    )


async def wrong_callback_name_fails_real_lifecycle() -> None:
    def wrong_name(context: Any) -> None:
        del context

    sessions = InMemorySessionService()
    await sessions.create_session(
        app_name=APP_NAME,
        user_id=USER_ID,
        session_id="wrong-callback-name",
    )
    runner = Runner(
        app_name=APP_NAME,
        agent=SyntheticAgent(
            name="invalid_callback_agent",
            after_agent_callback=wrong_name,
        ),
        session_service=sessions,
    )
    try:
        async for _event in runner.run_async(
            user_id=USER_ID,
            session_id="wrong-callback-name",
            new_message=new_message(),
        ):
            pass
    except TypeError as exc:
        assert "callback_context" in str(exc), str(exc)
        return
    raise AssertionError(
        "Google ADK lifecycle accepted an after_agent_callback without callback_context"
    )


async def make_runner(
    *,
    session_id: str,
) -> tuple[Runner, InMemorySessionService, AdkCallbackAdapter]:
    adapter = make_adapter()
    agent = make_agent(adapter)
    sessions = InMemorySessionService()
    await sessions.create_session(
        app_name=APP_NAME,
        user_id=USER_ID,
        session_id=session_id,
        state={OUTPUT_KEY: {"answer": 42}},
    )
    runner = Runner(
        app_name=APP_NAME,
        agent=agent,
        session_service=sessions,
    )
    return runner, sessions, adapter


async def completed_lifecycle_is_allowed() -> None:
    runner, sessions, adapter = await make_runner(session_id="completed")
    before = await sessions.get_session(
        app_name=APP_NAME,
        user_id=USER_ID,
        session_id="completed",
    )
    assert before is not None
    assert not adk_consequential_action_allowed(before.state)

    events = [
        event
        async for event in runner.run_async(
            user_id=USER_ID,
            session_id="completed",
            new_message=new_message(),
        )
    ]
    assert events, "real ADK runner produced no events"
    assert adapter.last_verification is not None
    assert adapter.last_verification.action is ActionDecision.ALLOW

    after = await sessions.get_session(
        app_name=APP_NAME,
        user_id=USER_ID,
        session_id="completed",
    )
    assert after is not None
    serialized = after.state.get(adapter.state_key)
    assert isinstance(serialized, dict)
    assert serialized["action"] == ActionDecision.ALLOW.value
    assert adk_consequential_action_allowed(after.state)


def _state_delta_contains_verification(event: Event, state_key: str) -> bool:
    state_delta = event.actions.state_delta if event.actions else None
    return bool(state_delta and state_key in state_delta)


async def completed_lifecycle_emits_verification_state_event() -> None:
    runner, _sessions, adapter = await make_runner(session_id="state-event")
    events = [
        event
        async for event in runner.run_async(
            user_id=USER_ID,
            session_id="state-event",
            new_message=new_message(),
        )
    ]
    assert any(
        _state_delta_contains_verification(event, adapter.state_key) for event in events
    ), "ADK completed lifecycle did not emit the EvidenceBound callback state delta"


async def early_stopped_lifecycle_is_blocked() -> None:
    runner, sessions, adapter = await make_runner(session_id="early-stop")
    stream = runner.run_async(
        user_id=USER_ID,
        session_id="early-stop",
        new_message=new_message(),
    )
    first_event = await anext(stream)
    assert first_event.author == "synthetic_agent"

    during = await sessions.get_session(
        app_name=APP_NAME,
        user_id=USER_ID,
        session_id="early-stop",
    )
    assert during is not None
    assert adapter.last_verification is None
    assert not adk_consequential_action_allowed(during.state)

    await stream.aclose()

    after_close = await sessions.get_session(
        app_name=APP_NAME,
        user_id=USER_ID,
        session_id="early-stop",
    )
    assert after_close is not None
    assert adapter.last_verification is None
    assert adapter.state_key not in after_close.state
    assert not adk_consequential_action_allowed(after_close.state)


async def _gate(sessions: InMemorySessionService, session_id: str) -> bool:
    session = await sessions.get_session(
        app_name=APP_NAME, user_id=USER_ID, session_id=session_id
    )
    assert session is not None
    return adk_consequential_action_allowed(session.state)


async def pinned_a1_failed_later_turn() -> None:
    """Finding A1, open part: pins the limitation, does not endorse it.

    Inside the failing turn the earlier ALLOW is cleared (A1-A). ADK then drops
    the callback's state changes because the callback raised, so the stored
    session keeps the earlier ALLOW. Flip the last assertion when A1 is closed.
    """
    runner, sessions, adapter = await make_runner(session_id="failed-later-turn")
    run = {"user_id": USER_ID, "session_id": "failed-later-turn"}
    async for _event in runner.run_async(new_message=new_message(), **run):
        pass
    assert await _gate(sessions, "failed-later-turn")

    seen: list[bool] = []

    def failing_factory(ctx: Any) -> list[EvidenceRecord]:
        seen.append(adk_consequential_action_allowed(ctx.state.to_dict()))
        raise RuntimeError("synthetic evidence failure")

    adapter.evidence_factory = failing_factory
    try:
        async for _event in runner.run_async(new_message=new_message(), **run):
            pass
    except RuntimeError as exc:
        assert "synthetic evidence failure" in str(exc), str(exc)
    else:
        raise AssertionError("the failing callback did not propagate")
    assert seen == [False], "A1-A did not clear the earlier ALLOW in real ADK state"
    assert await _gate(sessions, "failed-later-turn")


async def pinned_a1_early_stopped_later_turn() -> None:
    """Finding A1, open part: an early-stopped later turn keeps the earlier ALLOW."""
    runner, sessions, _adapter = await make_runner(session_id="early-later-turn")
    run = {"user_id": USER_ID, "session_id": "early-later-turn"}
    async for _event in runner.run_async(new_message=new_message(), **run):
        pass
    assert await _gate(sessions, "early-later-turn")
    stream = runner.run_async(new_message=new_message(), **run)
    await anext(stream)
    await stream.aclose()
    assert await _gate(sessions, "early-later-turn")


async def before_agent_reset_closes_a1() -> None:
    """The caller-side workaround in docs/INTEGRATION.md closes both A1 cases."""

    def reset_verification(callback_context: Any) -> None:
        callback_context.state[DEFAULT_ADK_STATE_KEY] = None

    def failing_factory(_ctx: Any) -> list[EvidenceRecord]:
        raise RuntimeError("synthetic evidence failure")

    for case in ("failed", "early-stopped"):
        session_id = f"reset-{case}"
        runner, sessions, adapter = await make_runner(session_id=session_id)
        runner.agent.before_agent_callback = reset_verification
        run = {"user_id": USER_ID, "session_id": session_id}
        async for _event in runner.run_async(new_message=new_message(), **run):
            pass
        assert await _gate(sessions, session_id)
        if case == "failed":
            adapter.evidence_factory = failing_factory
            try:
                async for _event in runner.run_async(new_message=new_message(), **run):
                    pass
            except RuntimeError as exc:
                assert "synthetic evidence failure" in str(exc), str(exc)
            else:
                raise AssertionError("the failing callback did not propagate")
        else:
            stream = runner.run_async(new_message=new_message(), **run)
            await anext(stream)
            await stream.aclose()
        assert not await _gate(sessions, session_id), case


async def main() -> None:
    installed = version("google-adk")
    assert installed == EXPECTED_ADK_VERSION, (
        f"compatibility lane expected google-adk {EXPECTED_ADK_VERSION}, got {installed}"
    )
    print(f"GOOGLE_ADK_VERSION={installed}")
    await wrong_callback_name_fails_real_lifecycle()
    print("ADK_CALLBACK_NAME_ENFORCEMENT_PASS")
    await completed_lifecycle_is_allowed()
    print("ADK_COMPLETED_LIFECYCLE_PASS")
    await completed_lifecycle_emits_verification_state_event()
    print("ADK_STATE_DELTA_PASS")
    await early_stopped_lifecycle_is_blocked()
    print("ADK_EARLY_STOP_BLOCK_PASS")
    await pinned_a1_failed_later_turn()
    await pinned_a1_early_stopped_later_turn()
    print("ADK_A1_OPEN_LIMITATIONS_PINNED")
    await before_agent_reset_closes_a1()
    print("ADK_BEFORE_AGENT_RESET_PASS")
    print("GOOGLE_ADK_COMPAT_PASS")


def _github_error_annotation(detail: str) -> str:
    return detail.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except Exception:
        detail = traceback.format_exc()
        print(
            "::error title=Google ADK compatibility failure::"
            + _github_error_annotation(detail)
        )
        raise
