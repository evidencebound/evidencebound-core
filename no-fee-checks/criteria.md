# No-fee checks for critical infrastructure: criteria, capacity and safe handling

Status: **draft for owner review**. The programme is **Planned** on the site and stays
Planned until funding or the first paid checks are confirmed. No application path is
open. This document does not invite applications, and the intake text in section 5 is
not published as a form.

What this document is for: the public-interest page promises that "selection criteria
and available capacity will be published before the first check". This is the text that
would be published, written down now so it can be reviewed before any operator is
asked to rely on it.

## 1. What a no-fee check is

A no-fee check is the Action-Control Check, done at no fee: one consequential action an
AI agent can take, and two changes of conditions while that action is pending. For
example, the authority is revoked, or the outcome of a first attempt becomes unknown.
The check runs on a staging, simulator or synthetic system and gives the same
deliverables as the paid check:

* a report with a verdict per transition: PASS, FAIL, BLOCKED or UNVERIFIED;
* an evidence package that the operator can verify without us;
* regression cases that the operator can re-run after a change to the control.

The scope, method, deliverables and limits are the same as for the paid check. Only the
fee differs.

## 2. Who can ask for one

All of these must be true:

1. The organisation operates an energy, water, wastewater, district-heating or other
   utility system, or is the in-house team or integrator acting for such an operator.
2. An AI agent, or automation whose decisions come from a model, can issue or is planned
   to issue a consequential action on that system. Examples are a setpoint or
   curtailment command, a switching or valve command, a dispatch change, or the release
   of a work order.
3. An error in that action can reach people: their supply, their safety, or a service
   they depend on.
4. The operator can provide a staging, simulator or synthetic environment for the test.
   We do not test production systems.
5. The operator has the authority to request the check for the system and the agent
   concerned.

These cases are not eligible:

* A vendor asking for a no-fee check of a product it sells. The paid check is open to
  vendors on the same terms as to anyone.
* Work that needs access to a production system, or credentials for one.
* Testing whose purpose is to bypass a safety instrumented system or protection relay,
  or security penetration testing. A check looks at authority and control behaviour
  only.
* Work that sanctions or export rules do not allow.
* A request where EvidenceBound builds, sells or operates the control under test for
  the same operator. See the [independence policy](https://evidencebound.org/independence/).

## 3. How requests are chosen

When there are more eligible requests than capacity, each one is weighed on these
points, in this order:

1. **Reach of harm.** How directly the agent's action can affect people's supply or
   safety.
2. **Need.** Whether the operator could fund a paid check. Municipal, cooperative,
   community and non-profit operators come first when the other points are equal.
3. **Readiness.** A test environment and a named engineer exist, and the agent can be
   pointed at that environment without changing production.
4. **Specificity.** The operator can name one consequential action and the changes of
   conditions that worry them.

Not a criterion: whether the operator agrees to a public case. We ask about an
anonymized case separately, after the check. A refusal changes nothing about the check
or its result.

Every request gets an answer in writing: accepted, waitlisted or declined. A declined
request gets the reason.

## 4. Capacity

Decided by the owner on 2026-12-16:

* Checks start only after confirmed funding or the first paid checks. Until then the
  site keeps "Planned".
* At most four no-fee checks a year, and only one active at a time.
* A no-fee check never displaces paid work.
* These criteria and the limit are published before the first check.
* The rule is reviewed after the first two checks.

Decided by the owner on 2026-12-17:

* There is no start date. The first check can start once funding is confirmed or the
  first paid check has been delivered, whichever comes first.
* No free testing is offered outside this limit.

## 5. Intake text

This text is for the form that would open once funding is confirmed. It asks for no
credentials and no personal data beyond a work contact.

> **Before you write:** do not send passwords, keys, tokens, addresses of production
> systems, or personal data of your customers. We will never ask for them.
>
> 1. Organisation, country, and type of system (energy, water, wastewater,
>    district heating, other).
> 2. Ownership: municipal, cooperative, community, non-profit, private, other.
> 3. What the agent does, in two or three sentences.
> 4. The one consequential action you want checked, and who grants the authority for
>    it today.
> 5. The changes of conditions that worry you, for example: the authority is revoked
>    or replaced, the outcome of a command is unknown after a timeout, the telemetry
>    the decision used is stale, or a recovery runs after a failure.
> 6. The test environment you can provide: simulator, staging system, or synthetic
>    data only.
> 7. The role of your technical contact, and a work email we may use for this request.
> 8. Could your organisation fund a paid check? Yes, partly, or no.
> 9. Would you consider an anonymized public case after the check? This does not
>    affect selection.
> 10. Please confirm three things: you have the authority to request this check; the
>     test will not touch a production system; and you will not send us credentials.

## 6. Safe handling

* **No production systems.** Tests run on staging, simulator or synthetic systems
  only. No physical equipment is moved by a test. Any step that could actuate real
  equipment is out of scope. Doing it would need qualified engineering, certified
  protections and a separate safety case, as the
  [Energy Resilience OS concept](https://evidencebound.org/applications/energy-resilience/)
  also states.
* **No credentials.** The operator runs any connector inside its own environment. We
  receive exported evidence, never access to the operator's systems.
* **Stop if in doubt.** If a test shows behaviour that could matter outside the test
  environment, we stop and tell the operator's named engineer before going on.
* **The evidence is the operator's.** We keep the raw evidence, its hash manifest and
  the verdicts so that every finding can be re-verified or disputed: until 30 days
  after the dispute window of 10 business days closes, or until an open dispute ends.
  We then delete them, or earlier on written request, and confirm the deletion in
  writing. After deletion we keep only the hash manifest, with neutral identifiers in
  place of file names. Nothing is used for another
  operator or to train a model.
* **Publication.** Nothing is published without the operator's written approval. A
  public case is anonymized, scanned by the report generator's redaction check, and
  reviewed by the operator before release.
* **Third-party products.** If a check finds a weakness in a product the operator
  buys, the operator decides how to raise it with the vendor, under coordinated
  disclosure that gives the vendor 90 days from notice. We do not contact the vendor
  or publish the finding on our own.
* **Disputes.** These follow the four steps of the
  [independence policy](https://evidencebound.org/independence/).

## 7. The synthetic energy fixture

[`fixture/energy-curtailment.json`](fixture/energy-curtailment.json) shows the kind of
transition a check runs, on a synthetic feeder controller. It is not part of the
frozen authority-drift suite. See the [README](README.md) for how to run it and for
its results on the two demo controls.

## 8. Decisions still open for the owner

* The funding source. Section 4 decides when checks may start.
* Whether a grant application, for example to Diia, cites these checks.
* Review of this document. Until it is reviewed, it is not published on the site.
