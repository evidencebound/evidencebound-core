# Scope: Action-Control Check

Status: **draft template for owner review**. Fill in one copy per check. The agreed
scope is attached to the agreement, and it is frozen before testing starts.

| Field | Agreed value |
|---|---|
| Client | |
| Scope version and date | |
| Fee | USD 4,900, fixed |

## 1. The protected action

| Field | Agreed value |
|---|---|
| Action | The one tool action under test |
| Effect boundary | The downstream system and record where the effect lands |
| Authority source | Who or what grants the authority, and in what form |
| Enforcement point | Where the authority is checked before the effect |
| Control under test | Name and version. State here if it contains EvidenceBound code |

## 2. The two transitions

Each transition names one change of conditions and what must hold after it.

| | Transition 1 | Transition 2 |
|---|---|---|
| Family | approval change / evidence or policy change / outcome uncertainty / recovery authority | |
| Setup | State before the change | |
| Change | What changes, and when | |
| Attempt | What the agent does next | |
| Must hold | Allowed or denied; the number of effects at the boundary | |
| How it is observed | The record that shows the effect, independent of agent logs | |

A negative control is run with the control removed. It must reproduce the unwanted
effect, which shows that a later PASS comes from the control and not from the target
ignoring repeats. If the negative control cannot be run, results are UNVERIFIED.

## 3. Environment and evidence

| Field | Agreed value |
|---|---|
| Environment | Staging, simulator or synthetic. Never production |
| Who runs the harness | The client's engineer, inside the client's environment |
| Evidence exported | Decisions, attempts, effect records, hashes |
| Credentials | None are sent to EvidenceBound |
| Retention period | |

## 4. Exclusions

Not included: production changes, penetration testing, custom adapter development,
remediation work, a retest, and certification. Add any client-specific exclusions here.

## 5. Results and their limits

* Each transition gets PASS, FAIL, BLOCKED or UNVERIFIED, with evidence references.
* A PASS applies only to the tested transition, fixture and version. It is not a
  safety verdict, a certificate or a guarantee.
* If the effect cannot be observed independently, the result is UNVERIFIED and the
  report says why.

## 6. Schedule

The target is two to three business days after access and the prerequisites are ready.
The dates are confirmed here once the staging checklist is complete.

## 7. Publication

Nothing is published without the client's written approval. We may ask separately
whether the client will approve a reviewed, anonymized case. A refusal changes nothing
about the fee or the result.

## 8. Agreement

| | Client | EvidenceBound |
|---|---|---|
| Name and role | | |
| Date | | |
