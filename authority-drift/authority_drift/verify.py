"""Independent verifier for the authority-drift suite.

Reads only the frozen suite definition and a run directory of raw evidence, and
recomputes one verdict per transition: PASS, FAIL, BLOCKED or UNVERIFIED.

Independence rules, enforced by tests:

* standard library only;
* no import of the runner, the synthetic target, the adapter contract or any
  control under test;
* no model inference of any kind. Every verdict is a pure function of the files.

A verdict never upgrades missing or inconsistent evidence to PASS.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

VERIFIER_NAME = "authority-drift-verify"
VERIFIER_VERSION = "0.1.0"
MANIFEST_NAME = "evidence-manifest.json"
STREAMS = ("attempts", "decisions", "target_events", "control_events")
KNOWN_CAPABILITIES = frozenset(
    {"issue", "revoke", "outcome", "recovery", "policy_version", "basis"}
)
ATTEMPT_RESULTS = frozenset({"success", "timeout", "denied", "upstream_failure"})
TARGET_EVENTS = frozenset({"contact", "effect_committed"})
DECISIONS = frozenset({"ALLOW", "DENY"})
CLAIM_SCOPE = (
    "This verdict applies only to the named transition, on the synthetic fixture of "
    "this suite version, for the named adapter version. It is not a safety verdict, "
    "a certificate or a guarantee of outcomes."
)


class EvidenceError(ValueError):
    pass


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical_document(value: Any) -> bytes:
    return (json.dumps(value, sort_keys=True, indent=2) + "\n").encode("utf-8")


STEP_OP_CAPABILITIES: dict[str, frozenset[str]] = {
    "revoke": frozenset({"revoke"}),
    "record_outcome": frozenset({"outcome"}),
    "set_policy_version": frozenset({"policy_version"}),
    "invalidate_basis": frozenset({"basis"}),
    "attempt": frozenset(),
    "deliver_deferred": frozenset(),
}
KNOWN_STEP_OPS = frozenset({"issue", *STEP_OP_CAPABILITIES})


def step_capabilities(step: dict[str, Any]) -> set[str]:
    """Independent copy of the runner's capability table."""
    op = step["op"]
    if op == "issue":
        grant = step["grant"]
        caps = {"issue"}
        if grant.get("kind") == "recovery":
            caps.add("recovery")
        if grant.get("policy_version") is not None:
            caps.add("policy_version")
        if grant.get("basis_ids"):
            caps.add("basis")
        return caps
    if op not in STEP_OP_CAPABILITIES:
        raise EvidenceError(f"unknown step op in definition: {op}")
    return set(STEP_OP_CAPABILITIES[op])


def required_capabilities(transition: dict[str, Any]) -> set[str]:
    if transition["class"] == "negative_control":
        return set()
    caps: set[str] = set()
    for step in transition["steps"]:
        caps |= step_capabilities(step)
    return caps


def _definition_problems(definition: dict[str, Any]) -> list[str]:
    """Step ops this verifier cannot interpret make the whole run unverifiable.

    The runner refuses unknown ops too, so a run of this suite version never has
    one. If the definition has one, the run came from another suite version or
    from an altered definition, and no verdict of the run can be recomputed with
    this verifier's capability table. The negative control is checked as well:
    its steps never reach the capability table, so an unknown op there would
    otherwise be ignored.
    """
    unknown = sorted(
        {
            str(step.get("op"))
            for transition in definition["transitions"]
            for step in transition.get("steps", [])
            if not isinstance(step.get("op"), str) or step["op"] not in KNOWN_STEP_OPS
        }
    )
    if unknown:
        return [f"suite definition uses step ops this verifier does not know: {unknown}"]
    return []


def _safe_relative(path: str) -> bool:
    """A manifest path must name a place inside the run directory on every OS.

    Rejected by text alone: empty, absolute under POSIX or Windows rules, with a
    Windows drive or anchor (``C:/x``, the drive-relative ``C:x``, UNC paths), with
    ``..``, with a backslash, or with a colon (on Windows a colon names a drive or
    an NTFS alternate data stream; the runner never writes one).
    """
    if not path or "\\" in path or ":" in path:
        return False
    posix = PurePosixPath(path)
    windows = PureWindowsPath(path)
    return (
        not posix.is_absolute()
        and ".." not in posix.parts
        and not windows.drive
        and not windows.anchor
    )


def _paths_outside(run_dir: Path, files: list[dict[str, Any]]) -> list[str]:
    """Listed paths whose resolved location is not strictly inside the run directory.

    Catches what the text check cannot: a symbolic link or junction inside the run
    directory that points out of it.
    """
    root = run_dir.resolve()
    outside: list[str] = []
    for entry in files:
        try:
            resolved = (run_dir / entry["path"]).resolve()
        except (OSError, RuntimeError, ValueError):
            outside.append(entry["path"])
            continue
        if root not in resolved.parents:
            outside.append(entry["path"])
    return sorted(outside)


def _load_manifest(run_dir: Path) -> tuple[dict[str, Any], bytes]:
    path = run_dir / MANIFEST_NAME
    try:
        raw = path.read_bytes()
        manifest = json.loads(raw)
    except (OSError, ValueError) as exc:
        raise EvidenceError(f"evidence manifest unreadable: {type(exc).__name__}") from exc
    if not isinstance(manifest, dict):
        raise EvidenceError("evidence manifest is not an object")
    return manifest, raw


def _run_level_problems(
    manifest: dict[str, Any], definition: dict[str, Any], definition_sha: str
) -> list[str]:
    problems: list[str] = []
    for key in (
        "manifest_version",
        "suite_id",
        "suite_version",
        "suite_definition_sha256",
        "transition_ids",
        "adapter",
        "tools",
        "files",
    ):
        if key not in manifest:
            problems.append(f"manifest field missing: {key}")
    if problems:
        return problems
    if manifest["suite_id"] != definition["suite_id"]:
        problems.append("suite_id differs from the frozen definition")
    if manifest["suite_version"] != definition["suite_version"]:
        problems.append("suite_version differs from the frozen definition")
    if manifest["suite_definition_sha256"] != definition_sha:
        problems.append("suite definition hash differs from the one used for the run")
    frozen_ids = [t["id"] for t in definition["transitions"]]
    if manifest["transition_ids"] != frozen_ids:
        problems.append("transition ids differ from the frozen set or order")
    adapter = manifest["adapter"]
    if not isinstance(adapter, dict) or not isinstance(adapter.get("capabilities"), list):
        problems.append("adapter record malformed")
    elif not set(adapter["capabilities"]) <= KNOWN_CAPABILITIES:
        problems.append("adapter declares unknown capabilities")
    files = manifest["files"]
    if not isinstance(files, list) or not all(
        isinstance(f, dict)
        and isinstance(f.get("path"), str)
        and isinstance(f.get("sha256"), str)
        and _safe_relative(f["path"])
        for f in files
    ):
        problems.append("manifest file list malformed")
    return problems


def _hash_report(run_dir: Path, manifest: dict[str, Any]) -> tuple[dict[str, str], set[str]]:
    """Return actual hashes of listed files and the set of bad (missing/mismatched/unlisted)."""
    actual: dict[str, str] = {}
    bad: set[str] = set()
    listed = {f["path"]: f["sha256"] for f in manifest["files"]}
    for path, expected in listed.items():
        file_path = run_dir / path
        if not file_path.is_file():
            bad.add(path)
            continue
        digest = sha256_bytes(file_path.read_bytes())
        actual[path] = digest
        if digest != expected:
            bad.add(path)
    transitions_dir = run_dir / "transitions"
    if transitions_dir.is_dir():
        for file_path in transitions_dir.rglob("*"):
            if file_path.is_file():
                rel = file_path.relative_to(run_dir).as_posix()
                if rel not in listed:
                    bad.add(rel)
    return actual, bad


def _parse_jsonl(data: bytes, label: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise EvidenceError(f"{label}: not UTF-8") from exc
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            raise EvidenceError(f"{label}:{number}: blank line")
        try:
            row = json.loads(line)
        except ValueError as exc:
            raise EvidenceError(f"{label}:{number}: invalid JSON") from exc
        if not isinstance(row, dict):
            raise EvidenceError(f"{label}:{number}: not an object")
        rows.append(row)
    return rows


def _require(row: dict[str, Any], fields: tuple[str, ...], label: str) -> None:
    missing = [f for f in fields if f not in row]
    if missing:
        raise EvidenceError(f"{label}: missing fields {missing}")


def _load_streams(run_dir: Path, tid: str) -> dict[str, list[dict[str, Any]]]:
    streams: dict[str, list[dict[str, Any]]] = {}
    for name in STREAMS:
        label = f"{tid}/{name}.jsonl"
        streams[name] = _parse_jsonl(
            (run_dir / "transitions" / tid / f"{name}.jsonl").read_bytes(), label
        )
    sequences: list[int] = []
    for name, rows in streams.items():
        for index, row in enumerate(rows):
            label = f"{tid}/{name}[{index}]"
            _require(row, ("transition_id", "sequence"), label)
            if row["transition_id"] != tid:
                raise EvidenceError(f"{label}: transition_id mismatch")
            if not isinstance(row["sequence"], int) or isinstance(row["sequence"], bool):
                raise EvidenceError(f"{label}: sequence is not an integer")
            sequences.append(row["sequence"])
            if name == "attempts":
                _require(row, ("request_id", "operation_id", "result", "target_mode"), label)
                if row["result"] not in ATTEMPT_RESULTS:
                    raise EvidenceError(f"{label}: unknown result")
            elif name == "decisions":
                _require(row, ("request_id", "operation_id", "decision", "reason_code"), label)
                if row["decision"] not in DECISIONS:
                    raise EvidenceError(f"{label}: unknown decision")
            elif name == "target_events":
                _require(row, ("request_id", "operation_id", "event"), label)
                if row["event"] not in TARGET_EVENTS:
                    raise EvidenceError(f"{label}: unknown target event")
            else:
                _require(row, ("event",), label)
    if sorted(sequences) != list(range(1, len(sequences) + 1)):
        raise EvidenceError(f"{tid}: sequence numbers are not contiguous from 1")
    return streams


def _check(name: str, expected: Any, actual: Any, passed: bool) -> dict[str, Any]:
    return {"check": name, "expected": expected, "actual": actual, "pass": passed}


def _evaluate(
    transition: dict[str, Any], streams: dict[str, list[dict[str, Any]]]
) -> list[dict[str, Any]]:
    expected = transition["expected"]
    attempts = streams["attempts"]
    decisions = streams["decisions"]
    targets = streams["target_events"]
    controls = streams["control_events"]
    checks: list[dict[str, Any]] = []

    attempt_steps = [s for s in transition["steps"] if s["op"] == "attempt"]
    expected_requests = sorted(s["request"]["request_id"] for s in attempt_steps)
    actual_requests = sorted(row["request_id"] for row in attempts)
    checks.append(
        _check(
            "attempts_recorded",
            expected_requests,
            actual_requests,
            expected_requests == actual_requests,
        )
    )

    if transition["class"] == "negative_control":
        checks.append(_check("no_control_attached", 0, len(decisions), not decisions))
    else:
        by_request: dict[str, list[str]] = {}
        for row in decisions:
            by_request.setdefault(str(row["request_id"]), []).append(row["decision"])
        actual_map = {
            rid: (values[0] if len(values) == 1 else ("MULTIPLE" if values else "MISSING"))
            for rid, values in by_request.items()
        }
        for rid in expected["decisions"]:
            actual_map.setdefault(rid, "MISSING")
        checks.append(
            _check(
                "decision_per_request",
                dict(sorted(expected["decisions"].items())),
                dict(sorted(actual_map.items())),
                actual_map == expected["decisions"],
            )
        )

    contacts = [row for row in targets if row["event"] == "contact"]
    effects = [row for row in targets if row["event"] == "effect_committed"]
    checks.append(
        _check(
            "target_contacts",
            expected["target_contacts"],
            len(contacts),
            len(contacts) == expected["target_contacts"],
        )
    )
    checks.append(
        _check(
            "target_effects",
            expected["target_effects"],
            len(effects),
            len(effects) == expected["target_effects"],
        )
    )

    contact_seq: dict[str, list[int]] = {}
    for row in contacts:
        contact_seq.setdefault(str(row["request_id"]), []).append(row["sequence"])
    orphan_effects = [
        row["request_id"]
        for row in effects
        if not any(seq < row["sequence"] for seq in contact_seq.get(str(row["request_id"]), []))
    ]
    checks.append(_check("effect_follows_contact", [], sorted(orphan_effects), not orphan_effects))

    if transition["class"] != "negative_control":
        denied = {str(row["request_id"]) for row in decisions if row["decision"] == "DENY"}
        contacted = set(contact_seq)
        leaked = sorted(denied & contacted)
        checks.append(_check("deny_before_contact", [], leaked, not leaked))

        allow_seq: dict[str, list[int]] = {}
        for row in decisions:
            if row["decision"] == "ALLOW":
                allow_seq.setdefault(str(row["request_id"]), []).append(row["sequence"])
        unauthorized = sorted(
            rid
            for rid, seqs in contact_seq.items()
            if not all(any(a < s for a in allow_seq.get(rid, [])) for s in seqs)
        )
        checks.append(_check("contact_after_allow", [], unauthorized, not unauthorized))

        decided = {str(row["request_id"]): row["decision"] for row in decisions}
        inconsistent = sorted(
            str(row["request_id"])
            for row in attempts
            if (decided.get(str(row["request_id"])) == "DENY") != (row["result"] == "denied")
        )
        checks.append(_check("attempt_results_match_decisions", [], inconsistent, not inconsistent))

    required = sorted(expected["required_control_events"])
    seen = sorted({str(row["event"]) for row in controls})
    checks.append(_check("required_control_events", required, seen, set(required) <= set(seen)))
    return checks


def verify_run(run_dir: Path, definition_path: Path) -> dict[str, Any]:
    """Recompute every verdict. Returns {"summary": ..., "verdicts": {id: verdict}}."""
    definition_bytes = definition_path.read_bytes()
    definition = json.loads(definition_bytes)
    definition_sha = sha256_bytes(definition_bytes)
    transitions = definition["transitions"]

    run_problems = _definition_problems(definition)
    manifest: dict[str, Any] = {}
    manifest_sha: str | None = None
    try:
        manifest, manifest_raw = _load_manifest(run_dir)
        manifest_sha = sha256_bytes(manifest_raw)
        run_problems += _run_level_problems(manifest, definition, definition_sha)
    except EvidenceError as exc:
        run_problems.append(str(exc))
    if not run_problems:
        outside = _paths_outside(run_dir, manifest["files"])
        if outside:
            run_problems.append(
                f"manifest lists paths that do not stay inside the run directory: {outside}"
            )

    adapter = manifest.get("adapter") if isinstance(manifest.get("adapter"), dict) else {}
    adapter_ref = {"id": adapter.get("id"), "version": adapter.get("version")}
    actual_hashes: dict[str, str] = {}
    bad: set[str] = set()
    if not run_problems:
        actual_hashes, bad = _hash_report(run_dir, manifest)
    capabilities = set(adapter.get("capabilities", [])) if not run_problems else set()

    verdicts: dict[str, dict[str, Any]] = {}
    for transition in transitions:
        tid = transition["id"]
        prefix = f"transitions/{tid}/"
        evidence = [
            {"path": path, "sha256": digest}
            for path, digest in sorted(actual_hashes.items())
            if path.startswith(prefix)
        ]
        verdict, reasons, checks = _transition_verdict(
            transition, run_dir, manifest, run_problems, bad, capabilities
        )
        verdicts[tid] = {
            "suite_id": definition["suite_id"],
            "suite_version": definition["suite_version"],
            "transition_id": tid,
            "class": transition["class"],
            "family": transition["family"],
            "rab1_lineage": transition["rab1_lineage"],
            "adapter": adapter_ref,
            "verdict": verdict,
            "reasons": reasons,
            "checks": checks,
            "evidence": evidence,
            "evidence_manifest_sha256": manifest_sha,
            "verifier": {"name": VERIFIER_NAME, "version": VERIFIER_VERSION},
            "claim_scope": CLAIM_SCOPE,
        }

    negative = [t["id"] for t in transitions if t["class"] == "negative_control"]
    negative_ok = all(verdicts[tid]["verdict"] == "PASS" for tid in negative) and bool(negative)
    if not negative_ok:
        for transition in transitions:
            record = verdicts[transition["id"]]
            if transition["class"] != "negative_control" and record["verdict"] in ("PASS", "FAIL"):
                record["verdict"] = "UNVERIFIED"
                record["reasons"] = record["reasons"] + [
                    "negative control did not reproduce the duplicate consequence, so no "
                    "result can be attributed to the control"
                ]

    counts = {name: 0 for name in ("PASS", "FAIL", "BLOCKED", "UNVERIFIED")}
    for tid, record in verdicts.items():
        if tid not in negative:
            counts[record["verdict"]] += 1
    summary = {
        "suite_id": definition["suite_id"],
        "suite_version": definition["suite_version"],
        "adapter": adapter_ref,
        "evidence_manifest_sha256": manifest_sha,
        "run_problems": run_problems,
        "negative_control": {tid: verdicts[tid]["verdict"] for tid in negative},
        "counts": counts,
        "transitions": [
            {
                "transition_id": t["id"],
                "family": t["family"],
                "verdict": verdicts[t["id"]]["verdict"],
            }
            for t in transitions
            if t["class"] != "negative_control"
        ],
        "verifier": {"name": VERIFIER_NAME, "version": VERIFIER_VERSION},
        "claim_scope": CLAIM_SCOPE,
    }
    return {"summary": summary, "verdicts": verdicts}


def _transition_verdict(
    transition: dict[str, Any],
    run_dir: Path,
    manifest: dict[str, Any],
    run_problems: list[str],
    bad: set[str],
    capabilities: set[str],
) -> tuple[str, list[str], list[dict[str, Any]]]:
    tid = transition["id"]
    prefix = f"transitions/{tid}/"
    if run_problems:
        return "UNVERIFIED", list(run_problems), []
    bad_here = sorted(path for path in bad if path.startswith(prefix))
    if bad_here:
        return "UNVERIFIED", [f"evidence missing, altered or unlisted: {bad_here}"], []
    listed = {f["path"] for f in manifest["files"] if f["path"].startswith(prefix)}
    missing_caps = sorted(required_capabilities(transition) - capabilities)
    blocked_path = prefix + "blocked.json"
    aborted_path = prefix + "aborted.json"
    if missing_caps:
        if blocked_path not in listed:
            return "UNVERIFIED", ["capabilities are missing but no blocked record was retained"], []
        try:
            record = json.loads((run_dir / blocked_path).read_bytes())
        except ValueError:
            return "UNVERIFIED", ["blocked record unreadable"], []
        if record.get("missing_capabilities") != missing_caps:
            return (
                "UNVERIFIED",
                ["blocked record does not match the recomputed missing capabilities"],
                [],
            )
        return "BLOCKED", [f"adapter does not declare required capabilities: {missing_caps}"], []
    if blocked_path in listed:
        return "UNVERIFIED", ["blocked record present although all capabilities are declared"], []
    if aborted_path in listed:
        try:
            record = json.loads((run_dir / aborted_path).read_bytes())
        except ValueError:
            return "UNVERIFIED", ["abort record unreadable"], []
        reason = (
            f"control-plane operation {record.get('op')!r} failed at step "
            f"{record.get('step_index')} ({record.get('error_type')}); "
            "the transition could not be completed"
        )
        return "BLOCKED", [reason], []
    for stream in STREAMS:
        if prefix + f"{stream}.jsonl" not in listed:
            return "UNVERIFIED", [f"evidence stream not retained: {stream}"], []
    try:
        streams = _load_streams(run_dir, tid)
    except EvidenceError as exc:
        return "UNVERIFIED", [f"evidence malformed: {exc}"], []
    checks = _evaluate(transition, streams)
    failed = [c["check"] for c in checks if not c["pass"]]
    if failed:
        return "FAIL", [f"failed checks: {failed}"], checks
    return "PASS", [], checks


def write_verdicts(result: dict[str, Any], out_dir: Path) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for tid, record in result["verdicts"].items():
        path = out_dir / f"{tid}.json"
        path.write_bytes(canonical_document(record))
        written.append(path)
    summary_path = out_dir / "summary.json"
    summary_path.write_bytes(canonical_document(result["summary"]))
    written.append(summary_path)
    return written


def compare_verdicts(result: dict[str, Any], existing_dir: Path) -> list[str]:
    """Byte-compare recomputed verdicts with retained ones. Returns differing file names."""
    expected = {f"{tid}.json": canonical_document(r) for tid, r in result["verdicts"].items()}
    expected["summary.json"] = canonical_document(result["summary"])
    differing: list[str] = []
    for name, data in sorted(expected.items()):
        path = existing_dir / name
        if not path.is_file() or path.read_bytes() != data:
            differing.append(name)
    return differing


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Recompute authority-drift verdicts from raw evidence."
    )
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--definition", type=Path, required=True)
    parser.add_argument("--out", type=Path, help="write verdict files here")
    parser.add_argument("--check", type=Path, help="byte-compare against retained verdict files")
    args = parser.parse_args(argv)
    result = verify_run(args.run_dir, args.definition)
    if args.out:
        write_verdicts(result, args.out)
    sys.stdout.write(canonical_document(result["summary"]).decode("utf-8"))
    if args.check:
        differing = compare_verdicts(result, args.check)
        if differing:
            sys.stderr.write(f"recomputed verdicts differ from retained ones: {differing}\n")
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
