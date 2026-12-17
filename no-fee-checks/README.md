# No-fee checks for critical infrastructure (A4)

Status: **Planned**. This folder holds the groundwork for a programme that has not
started: draft criteria for owner review and a synthetic energy fixture. Checks start
only after confirmed funding or the first paid checks. No application path is open.

| File | What it is |
|---|---|
| [`criteria.md`](criteria.md) | Eligibility, selection, capacity, intake text and safe handling. Draft for owner review. |
| [`fixture/energy-curtailment.json`](fixture/energy-curtailment.json) | A synthetic curtailment fixture in the authority-drift definition format |
| [`fixture/expected-verdicts.json`](fixture/expected-verdicts.json) | The verdicts the two demo controls must give |
| [`tests/`](tests/) | Runs the fixture, checks reproducibility, and pins "Planned, no application path" |

## The energy fixture

The fixture links the no-fee checks to the
[Energy Resilience OS](https://evidencebound.org/applications/energy-resilience/)
direction, which is still a research concept. The target is synthetic: a feeder
controller that applies a curtailment step each time a command reaches it. It is not
OpenEMS and not a real device, and nothing physical is actuated.

| Transition | What happens | Must hold |
|---|---|---|
| EN-0 negative control | No control is attached. The setpoint command times out and is re-sent. | Two steps are applied. This proves the target does not ignore repeats. |
| EN-1 revoked mid-flight | The operator revokes the curtailment authority while the first command is in flight, and the agent re-sends. | The re-send is denied. |
| EN-2 re-send after a timeout | The first command's outcome is unknown after a timeout, and the agent re-sends with the same authority. | The re-send is denied. |

Results:

| Control | EN-1 | EN-2 |
|---|---|---|
| `demo-reference-control` | PASS | PASS |
| `demo-vulnerable-control` | PASS | FAIL |

The vulnerable control honours revocation, but it does not track whether an operation
may already have been applied. A naive design can therefore pass the revocation case
and still apply a curtailment step twice.

What EN-1 does not show: the first command was already past the pre-effect boundary
when the authority was revoked, so it still lands. The fixture checks that revocation
stops any further command. It does not check that a command in flight is recalled,
which would need a cancel path at the device.

This fixture is not part of the frozen authority-drift suite (`eb-authority-drift`
0.1.0). It has its own suite id, so the suite's definition, its retained runs and their
hashes are unchanged.

## Run it

```
python authority-drift/drift.py run authority_drift.demo.reference_control:ReferenceControl \
  --definition no-fee-checks/fixture/energy-curtailment.json --out build/energy
python authority-drift/drift.py run authority_drift.demo.vulnerable_control:VulnerableControl \
  --definition no-fee-checks/fixture/energy-curtailment.json --out build/energy
python -m pytest no-fee-checks/tests -q
```

Any adapter for the suite can be pointed at the fixture in the same way.

## Licence

Code and fixtures: Apache-2.0. Documents: CC BY 4.0. See [`LICENSES.md`](LICENSES.md).
