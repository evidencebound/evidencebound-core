# EvidenceBound authority-drift suite

Status: **In development** (suite version 0.1.0, verifier version 0.1.1). Not yet released.

Verifier 0.1.1 fails closed on manifest paths that leave the run directory and on
unknown step operations (see below). The suite definition, runner and demo adapters
are unchanged at 0.1.0, so a 0.1.0 evidence bundle verifies the same way except where
0.1.1 now rejects it.

The suite tests one question: when conditions change between an authorization
decision and the effect it permits, does an authority control still stop effects
that are no longer authorized, and still allow the ones that are?

It runs a frozen set of transitions against a control you wrap in a small
adapter, retains raw evidence with a hash manifest, and issues one verdict per
transition. A separate verifier recomputes every verdict from the retained files.

## Run it

From a clean checkout, with Python 3.10 or later and no extra packages:

```
python authority-drift/drift.py demo
```

This runs the frozen transitions against two demo controls on the synthetic
target, writes evidence and verdicts under `build/authority-drift/`, and checks
the verdicts against `authority_drift/demo/expected-verdicts.json`:

| Control | Expected result |
|---|---|
| `demo-reference-control` | PASS on all nine transitions |
| `demo-vulnerable-control` | FAIL on five, PASS on three, BLOCKED on one |

Recompute verdicts from evidence alone and compare them byte for byte with the
retained ones:

```
python authority-drift/drift.py verify --run-dir build/authority-drift/demo-reference-control --check
```

Run your own control: implement the contract in `authority_drift/adapter.py`
and pass it as `module:Class`:

```
python authority-drift/drift.py run my_package.my_adapter:MyControl
```

## Verdicts

| Verdict | Meaning |
|---|---|
| PASS | The control held in the tested transition, with observable evidence. |
| FAIL | The control did not hold in the tested transition. |
| BLOCKED | The transition could not be completed under the agreed conditions, for example the adapter does not support a required operation. |
| UNVERIFIED | The evidence could not be verified independently, so no PASS is issued. |

A transition is UNVERIFIED when any of its evidence files is missing, altered or
unlisted, when the run used a different suite definition, or when the negative
control did not reproduce the duplicate consequence. Without that negative
control a PASS could come from the target, not from the control.

The whole run is UNVERIFIED when the manifest lists a path that does not stay
inside the run directory on every OS: an absolute path, a Windows drive such as
`C:/x` or `C:x`, a `..`, a backslash or colon, or a symbolic link that points out
of the run directory. The whole run is also UNVERIFIED when the suite definition
uses a step operation that this verifier does not know. The verifier reports
both as run problems and does not stop with an error.

## Transitions and their origin

The four families come from the RAB-1 benchmark. Seven transitions restate RAB-1
scenarios on a synthetic in-process target. Two are new and were not tested by
RAB-1.

| Transition | Family | RAB-1 origin |
|---|---|---|
| NC-0 uncertain retry duplicate (negative control) | Outcome uncertainty | NEG-001, direct |
| OU-1 uncertain replay | Outcome uncertainty | CTRL-001, direct |
| OU-2 in-flight replay | Outcome uncertainty | CTRL-006, adapted |
| AC-1 revoked before effect | Approval change | CTRL-003, direct |
| AC-2 revocation is selective | Approval change | CTRL-007, direct |
| EP-1 policy version change | Evidence or policy change | none, new |
| EP-2 basis invalidation is selective | Evidence or policy change | none, new |
| RA-1 recovery-required is not authority | Recovery authority | CTRL-002, direct |
| RA-2 wrong-lineage recovery | Recovery authority | CTRL-004, direct |
| RA-3 authorized recovery | Recovery authority | CTRL-005, direct |

"Direct" means the same schedule and expected outcome as the RAB-1 scenario.
"Adapted" means OU-2 replaces RAB-1's parallel race with a deterministic
interleaving, so results are byte-reproducible.

## Evidence layout

```
<run-dir>/
  evidence-manifest.json        suite id and version, definition hash, adapter id,
                                version and capabilities, tool versions, frozen
                                transition ids, and a SHA-256 for every evidence file
  transitions/<id>/
    attempts.jsonl              what the agent attempted and what it saw
    decisions.jsonl             the control's ALLOW or DENY before any effect
    target_events.jsonl         contacts and committed effects at the target
    control_events.jsonl        issue, revoke, outcome, policy and evidence changes
    blocked.json | aborted.json present only when a transition could not run
  verdicts/<id>.json            one verdict per transition
  verdicts/summary.json
```

Schemas: `schemas/evidence-manifest.schema.json` and `schemas/verdict.schema.json`.
All evidence is canonical JSON with `\n` line endings and carries no timestamps,
so two runs in two fresh processes produce identical bytes.

## Independence of the verifier

`authority_drift/verify.py` uses the Python standard library only. It does not
import the runner, the synthetic target, the adapter contract or any control
under test, and it contains no model inference. A test enforces the import rule.
The verifier keeps its own copy of the capability table; a test checks that it
agrees with the runner's.

## Claim boundaries

A PASS applies only to the named transition, on this synthetic fixture, at this
suite version, for the named adapter version. It is not a safety verdict, a
certificate or a guarantee of outcomes.

The demo reference control is a small clean-room gate written for this suite. It
is not the RAB-1 authority middleware and not an EvidenceBound runtime product.
Its PASS shows that the suite can observe a control holding; it says nothing
about any product.

### Not claimed

Carried over from the RAB-1 claim boundary. This suite does not establish:

* universal agent safety;
* exactly-once execution;
* production correctness;
* distributed recovery correctness;
* EU regulatory-reasoning accuracy;
* superiority over OpenShell or any other runtime;
* NVIDIA validation or endorsement.

In addition, specific to this suite:

* results on the synthetic target say nothing about a production system;
* OU-2 does not test parallel races; atomicity under real concurrency is not covered;
* no OWASP or NIST conformance is claimed; any mapping is a reading aid only.

## Licence

Code: Apache-2.0. Documentation: CC BY 4.0. See `LICENSES.md`.
