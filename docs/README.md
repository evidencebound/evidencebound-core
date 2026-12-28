# Documentation index

What is in `docs/`, and which file to open first. Some documents are kept as dated records:
they describe the project on the day they were written, not today. They are marked below.

For the current release and what is planned, read the [README](../README.md),
[ROADMAP](../ROADMAP.md) and [CHANGELOG](../CHANGELOG.md).

## Use the library

- [INTEGRATION.md](INTEGRATION.md): add EvidenceBound to an existing Python workflow or
  multi-agent system.
- [SIGNED_RECEIPTS.md](SIGNED_RECEIPTS.md): sign and verify receipts, key states, the optional
  Ed25519 provider.
- [PERSISTENCE.md](PERSISTENCE.md): the storage contract, the SQLite reference store, restart
  and replay.
- [TROUBLESHOOTING.md](TROUBLESHOOTING.md): short answers to surprising results.

## Understand the design

- [ADR-0001-core-boundary.md](ADR-0001-core-boundary.md): why the core is deterministic and
  independent of any framework.
- [SPEC](../SPEC.md), [ARCHITECTURE](../ARCHITECTURE.md) and [THREAT_MODEL](../THREAT_MODEL.md)
  live in the repository root.

## Security and known limitations

- [findings/README.md](findings/README.md): the register of known behaviours, each with its
  severity, status and options. Start here before you report or change surprising behaviour.
- [SECURITY_REVIEW_SCOPE.md](SECURITY_REVIEW_SCOPE.md): scope for an external review, and the
  list of critical security invariants. The review has been requested, not performed.
- [SECURITY_INVARIANT_COVERAGE.md](SECURITY_INVARIANT_COVERAGE.md): which tests exercise each
  invariant.
- [THREAT_COVERAGE.md](THREAT_COVERAGE.md): which tests exercise each row of the threat model.
- [findings/SECURITY_REVIEW_PORT_PLAN.md](findings/SECURITY_REVIEW_PORT_PLAN.md): plan only,
  nothing in it has been ported by that document.

To report a vulnerability, follow [SECURITY](../SECURITY.md).

## Release

- [RELEASE_CHECKLIST.md](RELEASE_CHECKLIST.md): what to run at the exact release commit.
- [SUPPLY_CHAIN.md](SUPPLY_CHAIN.md): checksums, SBOM and attestations.

## Assurance Lab

- [assurance-lab-status.md](assurance-lab-status.md): what has shipped and what each public
  claim rests on, as of 2026-12-17.
- [assurance-lab/plan.md](assurance-lab/plan.md): the working plan of 2026-12-16.

## Research notes

- [research/2026-11-03-envoy-extproc-local-acceptance.md](research/2026-11-03-envoy-extproc-local-acceptance.md):
  a local, synthetic Envoy `ext_proc` evaluation.
- [research/AGENTRUST_CORRECTION_EVIDENCE.md](research/AGENTRUST_CORRECTION_EVIDENCE.md): a
  prototype of correction receipts, with its
  [JSON schema](research/correction-receipt.schema.json).

## Contributing

- [CONTRIBUTING](../CONTRIBUTING.md): local checks and what not to submit.
- [CANDIDATE_CONTRIBUTOR_ISSUES.md](CANDIDATE_CONTRIBUTOR_ISSUES.md): an early list of work
  candidates. Some have since shipped, so check the roadmap first.

## Dated records

- [competitions/webmcp/README.md](competitions/webmcp/README.md): evidence pack for the WebMCP
  Challenge 2026.
- [competitions/2026-preexisting-work-ledger.md](competitions/2026-preexisting-work-ledger.md):
  what existed before that competition started.
- [competitions/2026-webmcp-sibyl-rules-freeze.md](competitions/2026-webmcp-sibyl-rules-freeze.md):
  the competition rules as read on 2026-08-31.
- Site carve-out, August 2026:
  [design](superpowers/specs/2026-08-25-evidencebound-site-carveout-design.md) and
  [plan](superpowers/plans/2026-08-25-evidencebound-site-carveout.md).
- LinkedIn onboarding pages, August 2026:
  [design](superpowers/specs/2026-08-25-linkedin-onboarding-surface-design.md) and
  [plan](superpowers/plans/2026-08-25-linkedin-onboarding-surface.md).
