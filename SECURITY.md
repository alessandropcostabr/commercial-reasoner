# Security policy

## Scope

Commercial Reasoner is a reasoning engine. Security reports are welcome for
the library, HTTP service, request and callback validation, state isolation,
dependency risks, and safeguards against ungrounded or unauthorized output.
Report vulnerabilities in third-party projects to their respective maintainers.

The project is under active development. Please identify the affected commit
or version; when practical, reproduce against the current default branch.
No support lifetime or response-time guarantee is implied.

## Reporting a vulnerability

Use [GitHub private vulnerability reporting](https://github.com/alessandropcostabr/commercial-reasoner/security/advisories/new)
if the repository offers it. Do not open a public issue containing an
undisclosed vulnerability, exploit details, secrets, or customer information.
If private reporting is not yet available, contact a maintainer privately
to arrange a confidential channel before sharing details.

Include the affected version, a minimal synthetic reproduction, expected
and actual behavior, impact, and any relevant mitigation. Do not include
credentials, live endpoints, private network details or personal data.
Do not test against deployments you do not own or have permission to test.
Use a local isolated instance and fictional inputs.

Maintainers will triage reports, coordinate a fix and validate it before
coordinated disclosure as appropriate. Acknowledgment and timelines depend
on severity, reproducibility, and maintainer availability.

## Safe development

- Use only synthetic fixtures in public code, issues, logs and tests.
- Keep provider credentials and signing secrets local; never commit them.
- Do not expose private integrations or give untrusted workflows access to
  deployment credentials.
- Preserve the existing test, leak-scan and code-scanning checks.
- Treat automated security findings as leads for review, not automatic proofs
  of exploitability or of safety.

See [CONTRIBUTING.md](CONTRIBUTING.md) for local validation.
