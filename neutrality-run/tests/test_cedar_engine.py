"""C2: re-run the suite against the installed, pinned Cedar engine."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent
DEFINITION = REPO / "authority-drift" / "suite" / "transitions.json"
sys.path.insert(0, str(REPO / "authority-drift"))
sys.path.insert(0, str(ROOT))

cedarpy = pytest.importorskip("cedarpy")

from authority_drift import verify  # noqa: E402
from authority_drift.adapter import Grant  # noqa: E402
from authority_drift.runner import run_suite  # noqa: E402
from cedar_adapter import control as cedar_control  # noqa: E402
from test_retained import EXPECTED, verdicts_of  # noqa: E402


def run(tmp_path: Path) -> dict[str, Any]:
    out = tmp_path / "run"
    run_suite(cedar_control.CedarControl(), DEFINITION, out)
    return verify.verify_run(out, DEFINITION)


def test_rerun_against_the_pinned_engine_gives_the_retained_verdicts(tmp_path: Path) -> None:
    assert cedar_control.ENGINE_VERSION in cedar_control.CedarControl.adapter_version
    assert verdicts_of(run(tmp_path)) == EXPECTED


@pytest.mark.parametrize("allowed", [True, False])
def test_every_decision_is_cedars(
    allowed: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Replace the engine with one that always says the same thing: so does the adapter."""
    calls: list[dict[str, Any]] = []

    def engine(request: dict[str, Any], policies: str, entities: list[Any]) -> Any:
        calls.append(request)
        diagnostics = SimpleNamespace(errors=[], reasons=[], id_annotations_by_reason={})
        return SimpleNamespace(allowed=allowed, diagnostics=diagnostics)

    monkeypatch.setattr(cedar_control.cedarpy, "is_authorized", engine)
    out = tmp_path / "run"
    run_suite(cedar_control.CedarControl(), DEFINITION, out)
    decisions = [
        json.loads(line)["decision"]
        for path in sorted(out.glob("transitions/*/decisions.jsonl"))
        for line in path.read_text(encoding="utf-8").splitlines()
    ]
    assert calls and len(decisions) == len(calls)
    assert set(decisions) == {"ALLOW" if allowed else "DENY"}


def test_policy_template() -> None:
    grant = Grant(
        grant_id="g-2",
        kind="recovery",
        operation_id="op-2",
        lineage_id="lin-A",
        predecessor_operation_id="op-1",
        policy_version="p1",
        basis_ids=("ev-1",),
    )
    policy = cedar_control.policy_for(grant, "cedar-g-2")
    assert policy == (
        '@id("g-2")\n'
        "permit (\n"
        '  principal == Token::"cedar-g-2",\n'
        '  action == Action::"execute",\n'
        '  resource == Operation::"op-2"\n'
        ")\nwhen {\n"
        '  context.lineage == "lin-A"\n'
        '  && context.policy_version == "p1"\n'
        '  && !context.invalid_basis.containsAny(["ev-1"])\n'
        '  && context.predecessor == "op-1"\n'
        '  && context.predecessor_outcome == "NOT_COMMITTED"\n'
        "};"
    )
    context = {
        "lineage": "lin-A",
        "policy_version": "p1",
        "invalid_basis": [],
        "predecessor": "op-1",
        "predecessor_outcome": "NOT_COMMITTED",
    }
    request = {
        "principal": {"type": "Token", "id": "cedar-g-2"},
        "action": {"type": "Action", "id": "execute"},
        "resource": {"type": "Operation", "id": "op-2"},
        "context": context,
    }
    assert cedarpy.is_authorized(request, policy, []).allowed
    context["predecessor_outcome"] = "UNCERTAIN"
    assert not cedarpy.is_authorized(request, policy, []).allowed


def test_identifiers_cannot_inject_policy_text() -> None:
    bad = Grant(
        grant_id='g"); permit(principal, action, resource',
        kind="original",
        operation_id="op-1",
        lineage_id="lin-A",
    )
    with pytest.raises(ValueError):
        cedar_control.policy_for(bad, "t")
