# Contributing to Commercial Reasoner

Contributions are welcome. Keep the reasoning library portable: integrators own
durable conversation state, authorized facts, delivery and external actions.
Avoid coupling the core to any one product, business, model provider or CRM.

## Local development

Use Python 3.11 or later and [uv](https://docs.astral.sh/uv/). From a clean
checkout of your own branch, run:

```sh
uv sync --locked --extra service
uv run --locked --extra service pytest -q
```

The default test suite does not require live model credentials. Real-model
journeys are opt-in; use a dedicated development key, fictional inputs and
an explicit budget. Never enable paid model calls in untrusted PR workflows.

## Test coverage and SonarQube Cloud

Use the same offline suite and locked development dependencies as CI:

```sh
uv run --locked --extra service pytest -q --cov --cov-report=term-missing --cov-report=xml:coverage.xml
```

CI installs the locked test dependencies using wheels only (`uv sync
--frozen --extra service --no-build --no-install-project`), then runs with
`PYTHONPATH=src` and `uv run --no-sync --no-build`. This avoids dependency
and local package build scripts during CI installation. The same imports and
tests are exercised from source; package build/install validation remains a
separate local development check.

The XML report contains line and branch coverage of `src/` with relative
paths. CI uploads `python-coverage` for every successful test run, without
requiring a Sonar token or a live-model API key. Skipped real-model tests are
not evidence of coverage. No coverage threshold is enforced yet.

The separate Sonar job scans only the upstream default branch and same-repository
PRs targeting it, not fork or Dependabot PRs. It uses the report from the same
workflow run, with read-only GitHub permissions. There is no `pull_request_target`
workflow or external LLM call.

**Maintainer setup (once, for this project only):**

1. In SonarQube Cloud, generate an analysis token with the least available
   permissions. Store it in this repository's Actions secrets as
   `SONAR_TOKEN`. Never paste it into a PR, issue, chat or tracked file.
2. Verify the project key in `sonar-project.properties` and note the Sonar
   organization key (not the display name). Under Administration > Analysis
   Method, disable Automatic Analysis: scanner-based and automatic analyses
   cannot run together.
3. In the repository's Settings > Secrets and variables > Actions > Variables,
   create `SONAR_ORGANIZATION` with that organization key. This enables the
   Sonar job. Leave it unset to keep coverage artifacts without sending them.
4. Run the tests workflow on the default branch after merge, or rerun a
   trusted PR's workflow. Confirm successful coverage XML import and nonempty
   coverage measures in Sonar before considering mandatory quality gates.
   If the integration fails, remove `SONAR_ORGANIZATION` and re-enable
   Automatic Analysis. Tests and coverage artifacts still work.

Fork contributors can run the test suite and read its coverage artifacts.
A fork that wants its own Sonar integration must select its own project and
adapt the project/workflow configuration; the upstream scanner is deliberately
disabled in forks. No contribution requires a Sonar credential.

## Submitting changes

1. Discuss behavior/contract changes in an issue and agree on the design first.
2. Work in a dedicated branch; do not directly modify the default branch.
3. Include a focused regression test for a bug or new capability. Preserve
   compatibility and existing assertions. Keep unrelated refactoring separate.
4. Run the relevant tests and the full suite, and report pass/fail/skip counts
   and known limitations. Document configuration and contract changes.
5. Open a pull request with issue references, rationale, validation commands,
   and evidence. Resolve review findings and wait for successful checks on
   the latest head; do not bypass required checks.

Use documented public interfaces. Do not introduce real customer data,
credentials, private service endpoints or infrastructure details into the
repository or public issue/PR text. Follow the
[security reporting policy](SECURITY.md) for vulnerability disclosures.

The project is licensed under [MIT](LICENSE).
