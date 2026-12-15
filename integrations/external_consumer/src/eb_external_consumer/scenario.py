"""End-to-end clean-room scenario.

Graph::

    source ──> analysis ──> decision   (decision is consequential)
       └─────> report                  (report is consequential)

1. Run and verify all steps; persist each bundle to SQLite.
2. Close and reopen the store; plan recovery for an ``analysis`` invalidation
   from durable state only.
3. Expect recompute = (analysis, decision), reusable = (source, report),
   blocked = (decision,).
4. The consequential ``decision`` gate stays BLOCK until both path-specific
   prerequisites (analysis, decision) are re-verified with ALLOW results bound
   to the right checkpoint IDs; then it becomes ALLOW.

Prints a JSON summary and ``EXTERNAL_CONSUMER_SCENARIO_PASS`` on success.
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

from evidencebound import (
    ActionDecision,
    EvidenceRecord,
    InvalidationReason,
    PolicyBinding,
    ProvenanceRecord,
)
from evidencebound.providers.sqlite import SQLiteStore

from .adapter import ConsumerPipeline, gate, plan_from_store, recompute_step

PASS_MARKER = "EXTERNAL_CONSUMER_SCENARIO_PASS"
CONSEQUENTIAL = {"decision", "report"}


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def run(db_path: Path) -> dict[str, object]:
    policy = PolicyBinding("consumer-policy", "1")
    source = ProvenanceRecord("consumer-tool", "urn:consumer:feed")
    feed_v1 = EvidenceRecord("feed", {"price": 100}, source)
    note = EvidenceRecord("note", {"text": "baseline"}, source)

    with SQLiteStore(db_path) as store:
        pipeline = ConsumerPipeline(policy=policy, store=store)
        steps = {
            "source": pipeline.run_step(
                step_id="source", agent="ingest", evidence=[feed_v1], output={"rows": 1}
            ),
            "analysis": pipeline.run_step(
                step_id="analysis",
                agent="analyst",
                evidence=[feed_v1],
                output={"signal": "buy"},
                depends_on=["source"],
            ),
            "decision": pipeline.run_step(
                step_id="decision",
                agent="executor",
                evidence=[feed_v1],
                output={"order": "buy"},
                depends_on=["analysis"],
            ),
            "report": pipeline.run_step(
                step_id="report",
                agent="reporter",
                evidence=[note],
                output={"summary": "ok"},
                depends_on=["source"],
            ),
        }
        for step_id, record in steps.items():
            _require(
                record.verification.action is ActionDecision.ALLOW,
                f"initial verification of {step_id} is not ALLOW",
            )
        in_memory_plan = pipeline.runtime.invalidate(
            checkpoint_id="analysis",
            reason=InvalidationReason.EVIDENCE_CHANGED,
            consequential=set(CONSEQUENTIAL),
        )

    # Restart: nothing in-process is carried over except the file path.
    with SQLiteStore(db_path) as reopened:
        plan = plan_from_store(
            reopened,
            {"analysis": InvalidationReason.EVIDENCE_CHANGED},
            consequential=set(CONSEQUENTIAL),
        )
        reloaded_decision = reopened.load_checkpoint("decision")
        reloaded_analysis = reopened.load_checkpoint("analysis")

    _require(plan == in_memory_plan, "durable plan differs from in-memory plan")
    _require(plan.recompute == ("analysis", "decision"), f"recompute={plan.recompute}")
    _require(plan.reusable == ("source", "report"), f"reusable={plan.reusable}")
    _require(plan.requires_verification == (), f"rv={plan.requires_verification}")
    _require(plan.blocked == ("decision",), f"blocked={plan.blocked}")
    _require(
        plan.reverification_requirements.get("decision") == ("analysis", "decision"),
        f"requirements={plan.reverification_requirements}",
    )
    _require(reloaded_analysis is not None and reloaded_decision is not None, "reload failed")
    assert reloaded_analysis is not None and reloaded_decision is not None

    gates: dict[str, str] = {}
    gates["report_reusable"] = gate("report", plan, {}).value
    gates["decision_no_reverification"] = gate("decision", plan, {}).value

    feed_v2 = EvidenceRecord("feed", {"price": 80}, source)
    new_analysis = recompute_step(
        reloaded_analysis, evidence=[feed_v2], output={"signal": "hold"}, policy=policy
    )
    gates["decision_only_analysis"] = gate(
        "decision", plan, {"analysis": new_analysis}
    ).value
    gates["decision_wrong_id_binding"] = gate(
        "decision", plan, {"analysis": new_analysis, "decision": new_analysis}
    ).value

    new_decision = recompute_step(
        reloaded_decision, evidence=[feed_v2], output={"order": "none"}, policy=policy
    )
    gates["decision_full_path"] = gate(
        "decision", plan, {"analysis": new_analysis, "decision": new_decision}
    ).value
    gates["unknown_step"] = gate("missing", plan, {}).value

    expected = {
        "report_reusable": "ALLOW",
        "decision_no_reverification": "BLOCK",
        "decision_only_analysis": "BLOCK",
        "decision_wrong_id_binding": "BLOCK",
        "decision_full_path": "ALLOW",
        "unknown_step": "BLOCK",
    }
    _require(gates == expected, f"gates={gates}")

    return {
        "recompute": list(plan.recompute),
        "reusable": list(plan.reusable),
        "requires_verification": list(plan.requires_verification),
        "blocked": list(plan.blocked),
        "gates": gates,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="eb-external-consumer")
    parser.add_argument("--db", type=Path, default=None, help="SQLite path (default: temp dir)")
    args = parser.parse_args(argv)
    if args.db is not None:
        summary = run(args.db)
    else:
        with tempfile.TemporaryDirectory() as tmp:
            summary = run(Path(tmp) / "consumer.sqlite3")
    print(json.dumps(summary, sort_keys=True))
    print(PASS_MARKER)
    return 0


if __name__ == "__main__":
    sys.exit(main())
