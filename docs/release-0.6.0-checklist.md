# 0.6.0 release preparation

Release owner [#535](https://github.com/basefoundry/base-cli/issues/535) records
exact source and artifact evidence. [#527](https://github.com/basefoundry/base-cli/issues/527)
tracks stabilization work. Use artifacts from the accepted source for release
qualification. Earlier local builds are for compatibility experiments only.

## Source and artifact identity

- Reconcile the complete v0.5.1-to-final-source range and each selected source
  PR, preserving every accepted fix and the remediated dependency lock.
- Record prospective source commits and exact artifact hashes separately from
  final accepted main/tag identity. Rebuild and reverify at accepted main.
- Align VERSION, README/package description, dated changelog/references,
  security-support row and current consumer/example metadata on 0.6.0.
- The uv.lock freshness check (#424) already shipped by 0.5.1. It is retained
  behavior, not a new 0.6 implementation; its first-shipped version is not
  asserted here. Preserve published changelog sections and historical migration
  documents. Already merged governance/context history is not new governance work.
- Run the authoritative full aggregate, package/source and description checks,
  reproducible hash-locked builds, installed-wheel tests and exact-source
  dependency/platform compatibility. No release-artifact identity is inferred
  from a filename or an older 0.5.1 build.

## Consumer and acceptance evidence

- Install the exact 0.6.0 wheel first against an immutable Northstar source
  revision, then install the consumer without resolving another framework.
  Record hashes, versions, `pip check` and core/optional results. This can
  precede consumer publication without creating a circular prerequisite.
- Record the disposition of each non-governance issue. Keep items closed as
  unplanned separate from delivered features.
- Confirm all seven required checks, including macOS Python 3.13. Review
  [benchmark evidence](https://github.com/basefoundry/base-cli/issues/536)
  against the unchanged budgets before accepting the candidate.
- Record actual current-head PR-event and final-integration check outcomes.
  Under Ramesh's 2026-12-26 release-specific direction, failed GitHub checks may
  receive at most two focused retries before an explicitly recorded authorized
  bypass disposition. Preserve every failure/retry; queued or cancelled work
  is not a pass or a retry workaround. The cap does not prove a defect fixed.
- Ramesh explicitly waived the bake for all five stabilization releases,
  including v0.6.0, as recorded in #527/#535. No elapsed bake or independent
  reviewer verdict is claimed. Actual artifact identity, source/test evidence,
  publisher authentication, protected approvals and live repository enforcement
  remain concrete release gates.

## Protected publication and public readback

- Complete [#488](https://github.com/basefoundry/base-cli/issues/488): actual
  authenticated PyPI/TestPyPI publisher readback and real protected approvals.
  GitHub environment policy and historical attestations alone are insufficient.
- Prove immutable publication ordering and exact-asset verification, rehearse
  TestPyPI after access/approval, and publish only accepted source/artifacts.
- Verify the public annotated tag, immutable non-draft/non-prerelease GitHub
  release, actual asset bytes/checksums, PyPI metadata/description and provenance
  and SBOM attestations. Never overwrite a published version, tag or asset.
- Verify the v0.6.0 milestone is empty before tagging. Record the downstream handoff.
  No governance adoption, maintainer-capacity completion or independent-adopter
  evidence is implied by stabilization or publication.
