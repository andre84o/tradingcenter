# Manual backend release review

Use **Actions → Backend release approval (plan only) → Run workflow**
on `main`. Paste the exact full SHA displayed on GitHub's main commit and
provide a meaningful review note. The job reads the VPS commit, compares it
to the acknowledged GitHub commit, and writes a release-impact summary.

This **does not deploy anything**. Even after a successful run, classification
`BLOCKED` or `REVIEW_REQUIRED` is not an override and cannot trigger
a deploy. Required follow-on work is a locked dependency environment,
per-service restart topology, health checks and a safe rollback strategy.
Database migrations remain independently blocked while the historical ledger
is unverified. PAPER/LIVE switches remain unchanged.

The `vps-paper` environment provides branch restrictions; environment reviewer
approvals only occur if they have been configured separately in GitHub.
The SHA acknowledgement is a deliberate human review step, **not** a
cryptographic authorization or permission escalation.
