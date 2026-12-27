---
node_type: guide
title: "Integration Guide"
description: "How to add EvidenceBound to an existing Python workflow or multi-agent system: checkpoint after a worker returns, verify before reuse, invalidate and recompute on failure; covers multi-turn ADK sessions and the clean-room external consumer check."
service: _core
status: active
updated: 2026-12-25
generated: { by: claude-code/fable-5-2, at: 2026-12-27T12:00:00Z }
---
# Integration Guide

## Existing Python workflow

Keep business/model code unchanged. At a boundary where an output becomes reusable or consequential:

1. convert supporting evidence into `EvidenceRecord` objects;
2. call `eb.checkpoint(...)` after the worker returns;
3. call `eb.verify(...)` before reuse/action;
4. persist the checkpoint + receipt through your application or a persistence provider if durable verification is required;
5. when evidence/policy/work fails, call `invalidate()` and recompute only the plan’s affected nodes;
6. require successful re-verification before a consequential recovered action: pass `action_after_recovery` both the re-verification results (`reverified=`) and the checkpoints they were produced for (`checkpoints=`, the rebuilt checkpoints after recomputation); a result whose receipt is not bound to its checkpoint keeps the action blocked. Pass only results produced after the invalidation; the gate cannot detect an older result that is passed with its old checkpoint (finding F3). Pass the plan exactly as `plan_recovery` returned it; the gate trusts it (finding O1).

The `run_guarded` helper demonstrates the thinnest callable adapter.

## Clean-room external consumer

`integrations/external_consumer/` is a separately packaged consumer (`eb-external-consumer`) with its own thin adapter. It imports only names in `evidencebound.__all__` plus `evidencebound.providers.sqlite.SQLiteStore`; an AST guard in `tests/test_external_consumer_contract.py` enforces this. Its scenario verifies a four-step graph, persists it to SQLite, reopens the store, invalidates one step, checks the reusable/recompute/blocked plan from durable state, and checks that the consequential gate stays `BLOCK` until the whole affected path is re-verified.

`python tools/run_external_consumer.py` runs it the way an outside user would:

1. builds wheels for `evidencebound-core` and the consumer from a minimal copy of the sources, outside the repository;
2. creates a fresh virtual environment and installs both wheels with `pip install --no-index --find-links` (nothing from an index, nothing from the checkout);
3. runs `pip check`;
4. with `PYTHONPATH` removed and the working directory outside the repository, asserts that `evidencebound` and `eb_external_consumer` are imported from the fresh venv's `site-packages` and that no repository path is on `sys.path`;
5. runs the scenario with `python -I -m eb_external_consumer.scenario` and through the installed `eb-external-consumer` console script.

It prints `EXTERNAL_CONSUMER_PASS` on success. The `external-consumer` CI job runs it on every push and pull request.

What this proves: the published public API, as installed from a wheel, is enough to build a working adapter outside this repository. What it does not prove: independent adoption. The consumer is maintainer-authored, so it shares the maintainers' understanding of the API and cannot reveal misunderstandings a third party would have.

## Multi-agent systems

Use checkpoint IDs as dependency edges. EvidenceBound does not schedule agents. Your orchestrator owns execution; EvidenceBound owns deterministic dependency/trust calculations.

## Google ADK callbacks

`AdkCallbackAdapter` is intentionally dependency-free. The maintained compatibility lane currently pins and tests **`google-adk==2.7.0` on Python 3.13** using the real upstream `BaseAgent`, `Runner`, runtime keyword callback invocation, event stream and `InMemorySessionService`. No Gemini model, Google Cloud credential or network model call is used by the acceptance scenario.

This is an exact tested compatibility statement, not a claim that every ADK release is supported. A future ADK upgrade must change the pinned compatibility lane explicitly and pass its end-to-end lifecycle acceptance before documentation can claim that version was tested.

Google ADK 2.7.0 invokes `after_agent_callback` with the keyword argument `callback_context=...`; a callback whose parameter cannot accept that name fails during the real lifecycle invocation. Register `adapter.after_agent` directly, then supply an `evidence_factory` plus an `output_factory`; a practical pattern is to configure the ADK agent's `output_key` and have `output_factory` read that value from `callback_context.state`. The adapter returns `None` so it does not replace the agent response, and it stores the structured EvidenceBound result under `evidencebound.verification` in callback state.

A fresh `Runner.run_async()` invocation in the tested ADK version also requires a `new_message` (or an `invocation_id` when resuming). The compatibility lane supplies a minimal synthetic user message while using a synthetic `BaseAgent` that performs no model/provider/network call.

### ADK lifecycle requirement: consume the run before trusting the result

EvidenceBound verification in an `after_agent_callback` is a lifecycle side effect. An integrating runner must let the ADK agent run reach callback completion before treating the agent result as verified. Application code must not regard an earlier/final-looking response event as EvidenceBound-approved merely because the response has already been observed.

For a consequential action, use the dependency-free application gate:

```python
from evidencebound.adapters.google_adk import adk_consequential_action_allowed

if not adk_consequential_action_allowed(session.state):
    # fail closed: do not perform the consequential side effect
    ...
```

The helper returns `True` only when callback state contains an explicit serialized EvidenceBound `action == "ALLOW"`. Missing, malformed, `REVIEW_REQUIRED`, or `BLOCK` state returns `False`.

**Sessions with more than one turn.** The stored result belongs to the last turn whose callback completed. Register both callbacks, so that a later turn that fails or is stopped early cannot leave an earlier `ALLOW` in the stored session:

```python
agent_callbacks = {
    "before_agent_callback": adapter.before_agent,  # clears the previous result
    "after_agent_callback": adapter.after_agent,  # verifies and stores this turn's result
}
# agent = YourAgent(name="...", **agent_callbacks)
```

With `after_agent` alone, the stored session keeps the earlier `ALLOW` in those cases and the helper returns `True` (finding A1).

The real ADK compatibility acceptance exercises both lifecycle paths:

1. **complete consumption** — the synthetic real ADK agent event stream is exhausted, the upstream after-agent callback runs, ADK emits/persists the callback state delta, and the application gate becomes allowed only after that state exists;
2. **early stop** — the consumer reads the first real ADK agent event and closes the async generator before callback completion; EvidenceBound verification remains absent and the consequential gate remains blocked.

It also exercises callback-name enforcement through the actual upstream lifecycle: a deliberately misnamed callback is invoked with `callback_context=...` and must fail rather than being treated as compatible.

This distinction is intentional. EvidenceBound does not infer approval from an ADK event, model result, or apparent agent completion. Upstream lifecycle breakage should be fixed in the thin adapter/compatibility seam, not by weakening deterministic EvidenceBound verification.

`google-adk` is installed only inside the compatibility CI lane. It is not an EvidenceBound runtime dependency or a Core import.

## Typing

The distribution ships a PEP 561 `py.typed` marker. Public annotations are therefore discoverable by type checkers when the built package is installed. Pre-1.0 API compatibility is not guaranteed; pin the EvidenceBound version for integrations that depend on exact public types.

## Persistence

Core exposes a provider-neutral `PersistenceStore`. Current `main` also includes the stdlib `evidencebound.providers.sqlite.SQLiteStore` reference implementation with atomic checkpoint/receipt/verification/replay bundles, deterministic graph reconstruction, durable replay semantics, schema-version fail-closed behavior, and receipt/result re-verification on reopen.

A stored row is not automatically trusted state. See [`PERSISTENCE.md`](PERSISTENCE.md) for crash/restart semantics and [`SIGNED_RECEIPTS.md`](SIGNED_RECEIPTS.md) when issuer authentication or stronger independent receipt anchoring is required.
