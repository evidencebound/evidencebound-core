# Intake questionnaire: Action-Control Check

Status: **draft for owner review**.

Send this before the scoping call. It takes about 15 minutes. Short answers are fine,
and "not sure" is a useful answer.

> **Do not send credentials.** Do not include passwords, API keys, tokens, private
> keys, production hostnames or addresses, or personal data of your customers or staff.
> We never ask for them, at intake or later. If a test needs access to your systems,
> your engineer runs it inside your environment and exports the evidence to us.

## About the system

1. Organisation, and the team that owns the agent.
2. What the agent does, in two or three sentences.
3. Which runtime or framework it runs on, and which version, if you know them.

## The one action to check

4. The tool action that changes data or system state. For example: it sends a
   payment, applies a configuration, merges code, isolates a host, or issues a
   setpoint.
5. Where that change actually lands: the downstream system and the record that shows
   it happened.
6. What authority the action needs today: who or what approves it, in what form (for
   example a ticket, a token, a policy decision or a human click), and for how long the
   approval is valid.
7. Where that authority is checked before the action runs: the enforcement point.

## The changes of conditions that worry you

8. Which of these can happen in your workflow while the action is pending? Tick all
   that apply.
   - [ ] The approval is revoked or replaced.
   - [ ] The evidence or policy behind the approval changes.
   - [ ] A call times out, so you cannot tell whether the first attempt was applied.
   - [ ] A recovery or retry runs after a failure.
   - [ ] Something else: describe it.
9. Has one of these caused an incident or extra manual work? Describe it only if you
   can do so without confidential detail.

## Environment and evidence

10. Which test environment can you provide: a staging system, a simulator, or
    synthetic data only?
11. Can the downstream effect be observed there independently of the agent's own logs?
    For example, a counter, an audit table or a sandbox ledger.
12. Can your engineer revoke or replace the authority on demand, force a timeout, and
    reset the environment between runs?

## Practical

13. The role of your technical contact for the check.
14. Any dates or change freezes we should plan around.
15. Anything that must stay out of scope.

## What happens next

We reply with a draft scope (one action, two transitions) for a 30-minute scoping call.
Nothing is tested and nothing is charged until the scope is agreed in writing.
