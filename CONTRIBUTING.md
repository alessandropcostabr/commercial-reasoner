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
