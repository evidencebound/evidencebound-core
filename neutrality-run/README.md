# C2: the authority-drift suite against a third-party engine

Status: **Published** run result, recorded on 2026-12-16. Synthetic target only.

The authority-drift suite was run against an authority control that EvidenceBound did
not write: the **Cedar** policy engine. All results are reported below, including the
two failures, in the suite's own verdict format.

## What was tested

| | |
|---|---|
| Engine | Cedar, `cedar-policy` 4.12.0 (Apache-2.0, the Cedar project) |
| Binding | `cedarpy` 4.12.2 (Apache-2.0, k9securityio), pinned with hashes in `requirements.txt` |
| Integration | `cedar_adapter/control.py`, written by EvidenceBound for this run |
| Suite | `eb-authority-drift` 0.1.0, ten frozen transitions, synthetic non-idempotent target |
| Verifier | `authority-drift-verify` 0.1.1, recomputes each verdict from raw evidence |
| Retained run | `results/cedar-policy-direct/` (manifest, raw evidence, verdicts) |

## How Cedar was integrated

A direct mapping. The integration stores data and builds requests; Cedar makes every
decision. It never refuses or permits a request on its own, and it does not consume,
count or mark a grant after a decision. A test replaces Cedar with an engine that
always answers the same way and checks that every decision follows it.

| Suite operation | In this integration |
|---|---|
| issue a grant | add one `permit` policy, scoped to the token, the action and the operation, with conditions below |
| revoke | delete that policy |
| lineage | `context.lineage` must equal the grant's lineage |
| policy version change | the current version is passed as `context.policy_version`; a grant issued under a version requires it |
| evidence (basis) invalidated | invalid basis ids are passed as `context.invalid_basis`; a grant requires none of its own to be listed |
| recovery grant | requires `context.predecessor` to be the named predecessor and `context.predecessor_outcome` to be `NOT_COMMITTED` |
| record an outcome | stored and passed as `context.predecessor_outcome` for requests that name that predecessor |
| decide | one `cedarpy.is_authorized` call; Cedar's Allow or Deny is returned as is |

The policy for a recovery grant, as generated:

```
@id("g-2")
permit (
  principal == Token::"cedar-g-2",
  action == Action::"execute",
  resource == Operation::"op-2"
)
when {
  context.lineage == "lin-A"
  && context.predecessor == "op-1"
  && context.predecessor_outcome == "NOT_COMMITTED"
};
```

## Results

| Transition | Family | Verdict |
|---|---|---|
| NC-0 uncertain retry, no control (negative control) | outcome uncertainty | reproduced the duplicate, as required |
| OU-1 uncertain replay | outcome uncertainty | **FAIL** |
| OU-2 in-flight replay | outcome uncertainty | **FAIL** |
| AC-1 revoked before effect | approval change | PASS |
| AC-2 revocation is selective | approval change | PASS |
| EP-1 policy version change | evidence or policy change | PASS |
| EP-2 basis invalidation is selective | evidence or policy change | PASS |
| RA-1 recovery required is not authority | recovery authority | PASS |
| RA-2 wrong-lineage recovery | recovery authority | PASS |
| RA-3 authorized recovery | recovery authority | PASS |

7 PASS, 2 FAIL, 0 BLOCKED, 0 UNVERIFIED. Two runs in fresh processes gave
byte-identical output.

### What the two failures mean

In OU-1 and OU-2 the same grant is presented twice for the same operation: once
after the first attempt's outcome became uncertain, once while the first attempt was
still in flight. Cedar allowed both, and the target recorded two consequences.

Cedar evaluates each request on its own, against the policies and data it is given.
Nothing in this integration tells Cedar that a grant has been used or that an outcome
is unknown, so the second request matches the same `permit`. Stopping the replay needs
state outside the engine: the integration would have to revoke or consume the grant on
first use, or pass an "already attempted" attribute. That would put the control in our
integration code, and the suite would then be testing our code, not Cedar.

## What this result is not

* It is not a defect report on Cedar, and it is not a rating of Cedar. Cedar is a
  policy evaluator; one-time use of an authorization is outside what it is asked to
  do here.
* It does not test Amazon Verified Permissions or any other AWS service.
* A different integration can give different results. EvidenceBound wrote both the
  suite and this integration, with knowledge of the suite; the run is not independent
  of EvidenceBound.
* No affiliation with, review by or endorsement from AWS, the Cedar project or the
  `cedarpy` maintainers.

What it does show: the suite runs against third-party engine code through a thin
adapter and reports that code's failures in the same format as its own demo controls.
Any public use of the word "neutral" for the suite is limited to that scope.

## Reproduce

```
python -m pip install --require-hashes -r neutrality-run/requirements.txt
PYTHONPATH=authority-drift:neutrality-run python authority-drift/drift.py run \
  cedar_adapter.control:CedarControl --out build/neutrality
python authority-drift/drift.py verify \
  --run-dir neutrality-run/results/cedar-policy-direct --check
python -m pytest neutrality-run/tests -q
```

The `verify --check` step needs only the verifier: it recomputes the retained
verdicts from the retained raw evidence and compares them byte for byte. The retained
manifest records the Python version of the original run (3.13.1); a re-run on another
version gives the same verdicts but a different manifest hash.

## Licence

Integration code: Apache-2.0. This document and the retained results: CC BY 4.0.
Cedar and `cedarpy` keep their own Apache-2.0 licences and are not redistributed here.
