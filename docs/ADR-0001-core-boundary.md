---
node_type: decision
title: "ADR-0001: Deterministic framework-independent core"
description: "Decision that the core is deterministic and framework-independent: it verifies structured evidence and emits receipts, graph and recovery plans, and never runs LLMs, fetches evidence, schedules agents or persists state."
service: _core
status: active
updated: 2026-08-16
generated: { by: claude-code/fable-5-2, at: 2026-12-27T12:00:00Z }
links:
  relates_to: [../ARCHITECTURE.md]
---
# ADR-0001: Deterministic framework-independent core

**Status:** Accepted, 2026-08-16.

EvidenceBound Core accepts structured evidence/provenance/policy/checkpoint inputs and emits deterministic verification, receipt, graph and recovery outputs. It does not execute LLMs, fetch evidence, schedule agents, persist state, or require a framework/cloud SDK.

Consequences: low runtime dependency/supply-chain surface and easy embedding; adapters must translate framework state into explicit contracts; authenticity and persistence guarantees remain separate responsibilities.
