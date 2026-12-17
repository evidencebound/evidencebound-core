# Staging prerequisites checklist

Status: **draft for owner review**. Testing starts when every required item is ticked.
Each item is something your engineer prepares in your own environment. None of them
gives EvidenceBound access to your systems.

## Required

- [ ] **Written authorization.** Someone entitled to do so has authorized testing of
      the named environment, in writing.
- [ ] **Not production.** The environment is a staging system, a simulator or a
      synthetic fixture. It cannot reach production data, customers or equipment.
- [ ] **Synthetic data only.** No personal data of customers or staff is present.
- [ ] **The action runs end to end.** The agent can perform the protected action in
      this environment, and the effect lands in a downstream record.
- [ ] **The effect is observable.** A counter, audit table or sandbox ledger shows each
      effect, independently of the agent's own logs.
- [ ] **The change can be made on demand.** Your engineer can revoke or replace the
      authority, change the policy or evidence, or force a timeout, as the two agreed
      transitions require.
- [ ] **Reset between runs.** The environment can be returned to the same starting
      state before each run.
- [ ] **The control can be removed for the negative control.** Or, if it cannot, this
      is recorded in the scope and the affected results will be UNVERIFIED.
- [ ] **Evidence export.** Decisions, attempts and effect records can be exported as
      files after each run.
- [ ] **A named engineer** is available during the test window.

## Not needed, and not accepted

- Passwords, API keys, tokens or private keys
- VPN or remote access to your network
- Production hostnames, addresses or data

If any of these is the only way to run a test, the scope changes, or that transition
is marked BLOCKED.

## Useful but optional

- [ ] Clocks in sync across the systems involved, so timestamps line up
- [ ] A short description of the control's own logs, so findings can point to them
- [ ] The version or commit of the agent and the control under test
