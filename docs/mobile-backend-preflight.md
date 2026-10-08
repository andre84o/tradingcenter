# Mobile backend preflight workflow

In GitHub Mobile open **Actions → Backend release preflight → Run workflow** on **main**.

The read-only workflow uses the existing `vps-paper` environment and the
repository SSH secrets to read the current VPS HEAD commit through the
restricted `tc-deploy` account. It then checks that commit against GitHub
`main` using `deploy/backend_release_preflight.py` on the GitHub runner.

- Success: no backend files changed in the compared revisions.
- Failure with `REVIEW_REQUIRED`: backend code has changed; explicit review
  and service-impact planning are needed.
- Failure with `BLOCKED`: migrations, dependencies, systemd or deployment
  files require a separately controlled procedure.

A red workflow can therefore be an *expected safety result*, not an SSH error.
Inspect the JSON report in the job logs.

This workflow **never** pulls files on the VPS, executes SQL, installs Python
packages, restarts services or grants deployment authority. It requires that
the VPS commit remains an ancestor of GitHub main. It does not validate live
configuration drift or the health of workers. The existing `Deploy VPS`
workflow is separate and unchanged.
