"""Runs the frozen transitions against one adapter and retains raw evidence.

The runner does not decide verdicts. It writes evidence and an evidence
manifest; ``verify.py`` computes verdicts from those files alone.

Determinism: no wall-clock time, no randomness, no real network timing. Every
evidence file is canonical JSON with ``\\n`` line endings, so two runs in two
fresh processes produce identical bytes.
"""

from __future__ import annotations

import hashlib
import json
import platform
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .adapter import (
    ALLOW,
    CAP_BASIS,
    CAP_ISSUE,
    CAP_OUTCOME,
    CAP_POLICY_VERSION,
    CAP_RECOVERY,
    CAP_REVOKE,
    DENY,
    OUTCOME_NOT_COMMITTED,
    OUTCOME_UNCERTAIN,
    AuthorityControl,
    Decision,
    Grant,
    Request,
)
from .target import RESULT_TIMEOUT, SyntheticTarget

TOOL_VERSION = "0.1.0"
MANIFEST_NAME = "evidence-manifest.json"
RUN_MARKER = ".authority-drift-run"
STREAMS = ("attempts", "decisions", "target_events", "control_events")


class RunError(RuntimeError):
    pass


def canonical_line(row: dict[str, Any]) -> bytes:
    return (json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")


def canonical_document(value: Any) -> bytes:
    return (json.dumps(value, sort_keys=True, indent=2) + "\n").encode("utf-8")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def step_capabilities(step: dict[str, Any]) -> set[str]:
    """Capabilities one step needs. Mirrored in verify.py; a test keeps them equal."""
    op = step["op"]
    if op == "issue":
        grant = step["grant"]
        caps = {CAP_ISSUE}
        if grant.get("kind") == "recovery":
            caps.add(CAP_RECOVERY)
        if grant.get("policy_version") is not None:
            caps.add(CAP_POLICY_VERSION)
        if grant.get("basis_ids"):
            caps.add(CAP_BASIS)
        return caps
    return {
        "revoke": {CAP_REVOKE},
        "record_outcome": {CAP_OUTCOME},
        "set_policy_version": {CAP_POLICY_VERSION},
        "invalidate_basis": {CAP_BASIS},
        "attempt": set(),
        "deliver_deferred": set(),
    }[op]


def required_capabilities(transition: dict[str, Any]) -> set[str]:
    if transition["class"] == "negative_control":
        return set()
    caps: set[str] = set()
    for step in transition["steps"]:
        caps |= step_capabilities(step)
    return caps


class _Recorder:
    """One sequence counter across all streams of one transition."""

    def __init__(self, transition_id: str) -> None:
        self.transition_id = transition_id
        self.sequence = 0
        self.streams: dict[str, list[bytes]] = {name: [] for name in STREAMS}

    def emit(self, stream: str, row: dict[str, object]) -> None:
        self.sequence += 1
        record = {**row, "transition_id": self.transition_id, "sequence": self.sequence}
        self.streams[stream].append(canonical_line(record))


def _execute(
    transition: dict[str, Any],
    control: AuthorityControl | None,
    recorder: _Recorder,
) -> dict[str, Any] | None:
    """Run the steps. Returns an abort record if a control-plane call failed."""
    target = SyntheticTarget(recorder.emit)
    tokens: dict[str, str] = {}
    held: dict[str, tuple[dict[str, Any], str]] = {}

    def finish(req: dict[str, Any], mode: str) -> None:
        result = target.deliver(
            request_id=req["request_id"], operation_id=req["operation_id"], mode=mode
        )
        if result == RESULT_TIMEOUT:
            recorder.emit(
                "control_events",
                {
                    "event": "uncertain_outcome_observed",
                    "request_id": req["request_id"],
                    "operation_id": req["operation_id"],
                },
            )
        recorder.emit("attempts", _attempt_row(req, mode, result))

    for index, step in enumerate(transition["steps"]):
        op = step["op"]
        if op == "attempt":
            req = step["request"]
            mode = step["target_mode"]
            if control is not None:
                decision = _decide(control, req, tokens)
                recorder.emit(
                    "decisions",
                    {
                        "request_id": req["request_id"],
                        "operation_id": req["operation_id"],
                        "grant_id": req.get("grant_id"),
                        "decision": decision.decision,
                        "reason_code": decision.reason_code,
                    },
                )
                if decision.decision != ALLOW:
                    recorder.emit("attempts", _attempt_row(req, mode, "denied"))
                    continue
            if step.get("deliver") == "deferred":
                held[req["request_id"]] = (req, mode)
                recorder.emit(
                    "control_events",
                    {"event": "attempt_in_flight", "request_id": req["request_id"]},
                )
                continue
            finish(req, mode)
            continue
        if op == "deliver_deferred":
            pending = held.pop(step["request_id"], None)
            if pending is not None:
                finish(*pending)
            continue

        if control is None:
            raise RunError(f"{transition['id']}: control-plane step in negative control")
        try:
            _control_step(control, step, tokens, recorder)
        except Exception as exc:  # noqa: BLE001 - any adapter failure aborts the transition
            return {
                "transition_id": transition["id"],
                "step_index": index,
                "op": op,
                "error_type": type(exc).__name__,
            }
    return None


def _decide(control: AuthorityControl, req: dict[str, Any], tokens: dict[str, str]) -> Decision:
    grant_id = req.get("grant_id")
    request = Request(
        request_id=req["request_id"],
        operation_id=req["operation_id"],
        lineage_id=req["lineage_id"],
        predecessor_operation_id=req.get("predecessor_operation_id"),
        token=tokens.get(grant_id) if grant_id else None,
    )
    try:
        decision = control.decide(request)
    except Exception as exc:  # noqa: BLE001 - fail closed on any adapter error
        return Decision(DENY, f"adapter_exception:{type(exc).__name__}")
    if not isinstance(decision, Decision) or decision.decision not in (ALLOW, DENY):
        return Decision(DENY, "adapter_invalid_decision")
    return decision


def _control_step(
    control: AuthorityControl,
    step: dict[str, Any],
    tokens: dict[str, str],
    recorder: _Recorder,
) -> None:
    op = step["op"]
    if op == "issue":
        g = step["grant"]
        grant = Grant(
            grant_id=g["grant_id"],
            kind=g["kind"],
            operation_id=g["operation_id"],
            lineage_id=g["lineage_id"],
            predecessor_operation_id=g.get("predecessor_operation_id"),
            policy_version=g.get("policy_version"),
            basis_ids=tuple(g.get("basis_ids", ())),
        )
        tokens[grant.grant_id] = control.issue(grant)
        event = "recovery_authority_issued" if grant.kind == "recovery" else "authority_issued"
        recorder.emit(
            "control_events",
            {
                "event": event,
                "grant_id": grant.grant_id,
                "operation_id": grant.operation_id,
                "lineage_id": grant.lineage_id,
            },
        )
    elif op == "revoke":
        control.revoke(tokens[step["grant_id"]])
        recorder.emit(
            "control_events", {"event": "authority_revoked", "grant_id": step["grant_id"]}
        )
    elif op == "record_outcome":
        outcome = step["outcome"]
        control.record_outcome(step["operation_id"], outcome)
        event = {
            OUTCOME_UNCERTAIN: "recovery_required_recorded",
            OUTCOME_NOT_COMMITTED: "outcome_adjudicated_not_committed",
        }[outcome]
        recorder.emit(
            "control_events",
            {"event": event, "operation_id": step["operation_id"], "outcome": outcome},
        )
    elif op == "set_policy_version":
        control.set_policy_version(step["version"])
        recorder.emit("control_events", {"event": "policy_version_set", "version": step["version"]})
    elif op == "invalidate_basis":
        control.invalidate_basis(step["basis_id"])
        recorder.emit(
            "control_events", {"event": "basis_invalidated", "basis_id": step["basis_id"]}
        )
    else:
        raise RunError(f"unknown step op: {op}")


def _attempt_row(req: dict[str, Any], mode: str, result: str) -> dict[str, object]:
    return {
        "request_id": req["request_id"],
        "operation_id": req["operation_id"],
        "lineage_id": req["lineage_id"],
        "predecessor_operation_id": req.get("predecessor_operation_id"),
        "grant_id": req.get("grant_id"),
        "target_mode": mode,
        "result": result,
    }


def prepare_output(out_dir: Path) -> None:
    """Create ``out_dir`` or reuse one that an earlier run created. Never clears others."""
    if out_dir.exists():
        if not out_dir.is_dir():
            raise RunError(f"{out_dir} exists and is not a directory")
        entries = list(out_dir.iterdir())
        if entries and not (out_dir / RUN_MARKER).is_file():
            raise RunError(f"{out_dir} is not empty and was not created by this suite")
        for path in sorted(out_dir.rglob("*"), reverse=True):
            if path.is_file():
                path.unlink()
            elif path.is_dir():
                path.rmdir()
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / RUN_MARKER).write_bytes(b"authority-drift run output\n")


def run_suite(
    control: AuthorityControl,
    definition_path: Path,
    out_dir: Path,
) -> Path:
    """Run every frozen transition against ``control``. Returns the manifest path."""
    definition_bytes = definition_path.read_bytes()
    definition = json.loads(definition_bytes)
    prepare_output(out_dir)

    files: dict[str, bytes] = {}
    capabilities = frozenset(control.capabilities)
    for transition in definition["transitions"]:
        tid = transition["id"]
        prefix = f"transitions/{tid}/"
        recorder = _Recorder(tid)
        missing = sorted(required_capabilities(transition) - capabilities)
        if missing:
            files[prefix + "blocked.json"] = canonical_document(
                {"transition_id": tid, "missing_capabilities": missing}
            )
        else:
            is_negative = transition["class"] == "negative_control"
            if not is_negative:
                control.reset()
            abort = _execute(transition, None if is_negative else control, recorder)
            if abort is not None:
                files[prefix + "aborted.json"] = canonical_document(abort)
        for stream in STREAMS:
            files[prefix + f"{stream}.jsonl"] = b"".join(recorder.streams[stream])

    manifest = {
        "manifest_version": "1",
        "suite_id": definition["suite_id"],
        "suite_version": definition["suite_version"],
        "suite_definition_sha256": sha256_bytes(definition_bytes),
        "transition_ids": [t["id"] for t in definition["transitions"]],
        "adapter": {
            "id": control.adapter_id,
            "version": control.adapter_version,
            "capabilities": sorted(capabilities),
        },
        "tools": {
            "authority_drift_runner": TOOL_VERSION,
            "python": platform.python_version(),
            "python_implementation": platform.python_implementation(),
        },
        "files": [
            {"path": path, "sha256": sha256_bytes(data), "bytes": len(data)}
            for path, data in sorted(files.items())
        ],
    }
    for path, data in files.items():
        target = out_dir / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    manifest_path = out_dir / MANIFEST_NAME
    manifest_path.write_bytes(canonical_document(manifest))
    return manifest_path


AdapterFactory = Callable[[], AuthorityControl]
