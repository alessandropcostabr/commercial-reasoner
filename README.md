# Commercial Reasoner

A Python reasoning engine for lead qualification and sales conversations. It
uses the conversation stage, verified business facts, and a playbook to guide
the model. The integrating application owns message delivery.

## HTTP service

1. A caller such as LATE sends a signed `POST /reason` with the current message,
   a correlation token, and any verified facts or playbook for that conversation.
2. The service returns `202 Accepted` and generates a reply in the background.
3. After applying the financial gate, the engine sends a signed callback. LATE
   correlates it with the conversation, handles any approval or handoff, and
   controls delivery.

In LLM mode, the engine uses an OpenAI-compatible API. The default provider URL
points to [OpenRouter](https://openrouter.ai). Set `COMMERCIAL_REASONER_LLM=llm`
and provide `LLM_API_KEY` to use this mode. The default stub lets callers test
the contract without a model call.

For the direct OpenAI API, set `LLM_BASE_URL=https://api.openai.com/v1`,
`LLM_MODEL=gpt-5.4-mini-2026-03-17`, and supply an OpenAI project key in
`LLM_API_KEY`. Both generation and review use this configuration. On this
host, `gpt-5.4-mini` and `gpt-6-luna` (and dated snapshots) are sent with
`reasoning_effort: "none"`, which keeps `temperature` valid. A non-transient
provider error (HTTP 400, 401, 403, 404) is logged as `llm_provider_error`
with the status, model, and `error.type`/`code`/`param`; each successful call
logs `llm_call` with the returned model, request id, `finish_reason`, and
token usage. Both go to the `uvicorn.error.commercial_reasoner` logger.

Optionally, the review calls (draft review and source-conflict check) can use their
own model and reasoning effort; every other call keeps `LLM_MODEL` and is sent
exactly as before. Without these variables nothing changes.

- `LLM_REVIEW_MODEL` (default: `LLM_MODEL`): model for review calls only.
- `LLM_REVIEW_EFFORT` (default: unset; `none`, `low` or `medium`): on
  `api.openai.com`, review calls send this `reasoning_effort`, omit `temperature`
  (the API rejects it with effort other than `none`) and use
  `max_completion_tokens=2048` instead of 96/120, because reasoning tokens count
  against that limit (measured maximum: 150 in `low`, 520 in `medium`). `none` is
  the same as unset. Only models with an effort profile (`gpt-5.4-mini`,
  `gpt-6-luna` and dated snapshots) accept `low`/`medium`; with any other model,
  such as `gpt-4.1*`, or an unknown value, the service fails closed: `/reason`
  answers 503 and logs `llm_config_invalid`. On other hosts (for example
  OpenRouter) the review model applies, the effort is ignored and
  `llm_review_effort_ignored` is logged once.
- A review response with `finish_reason=length` is never read as a verdict: the
  review is treated as unavailable (same path as a timeout) and
  `llm_review_truncated` is logged.
- `llm_call` and `llm_provider_error` now carry `role=review|basic` and the
  `effort` sent (`None` when the field is not sent), never prompts or customer data.

The HTTP engine is stateless. The caller owns conversation state, the verified
business facts, and durable processing of callbacks. The engine accepts bounded
history as conversational context. The Python memory package contains structured
extraction and audit primitives for applications that need them.

See the [HTTP contract](./API_CONTRACT_LATE.md) for request fields, signing,
timeouts, and callback delivery semantics. The optional [product qualification v1](./API_QUALIFICATION_V1.md)
extension is active only for requests that carry `qualification`; other requests keep the
base contract.

## Business facts and safeguards

- The prompt tells the model to use the verified facts supplied by the caller.
  The playbook guides the sales approach. The HTTP service uses a generic
  voice by default. `LLM_SOUL_PATH` can supply optional tone guidance.
- The deterministic gate checks supported `R$` and percentage formats against
  `grounded_facts`. It also checks installment arithmetic when the required
  totals are present.
- A blocked reply becomes an `escalate` callback with neutral text. The
  integrating application can hand off the conversation without sending the
  rejected reply.
- Dates, availability, free-text claims, and the association between a price
  and a specific product require separate validation by the integrating
  application. The financial gate validates values and payment modalities.

## Experimental gateway and memory stacks

[Hermes](https://github.com/NousResearch/hermes-agent) is an optional
conversational gateway used by the persona and skill experiments in
[`hermes-alma/`](./hermes-alma/). The repository also contains separate
deployment examples that explore [claude-mem](https://github.com/thedotmack/claude-mem)
in [`docker/`](./docker/) and [Honcho](https://github.com/plastic-labs/honcho)
in [`docker-honcho-distribuido/`](./docker-honcho-distribuido/).

The HTTP integration runs with LATE as the caller and uses neither
experimental stack. The examples use fictional business data.

## Local development

Run the test suite with [uv](https://docs.astral.sh/uv/):

```sh
uv run --locked --extra service pytest -q
```

With a configured LLM provider, run the opt-in synthetic journeys with
`LLM_INTEGRATION=1 uv run --locked --extra service pytest -qs -k jornada_sintetica`.
Review the printed turns for tone, relevance, and conversational progression.

To start the local HTTP service, set `LATE_ENGINE_INGRESS_SECRET` and a separate
`LATE_WEBHOOK_SECRET` in your environment. Without either of them `/reason` answers
503. Set `LATE_WEBHOOK_URL` to receive the callbacks. Then run:

```sh
uv run --locked --extra service uvicorn commercial_reasoner.service.app:app --host 127.0.0.1
```

The service verifies the raw bytes, so send exactly the body you signed. This request
works with the default stub (no model call) and returns `202`:

```sh
body='{"correlation_token":"00000000-0000-4000-8000-000000000001","message":"Quanto custa o curso?","stage":"qualificacao","playbook":"","grounded_facts":{"prices":[{"modality":"upfront","value":1200}]}}'
signature=$(printf '%s' "$body" | openssl dgst -sha256 -hmac "$LATE_ENGINE_INGRESS_SECRET" -binary | base64)
curl -sS http://127.0.0.1:8000/reason -H "Webhook-Signature: $signature" --data-binary "$body"
```

The callback goes to `LATE_WEBHOOK_URL`, signed the same way with
`LATE_WEBHOOK_SECRET` in the `x-webhook-signature` header. `GET /healthz` reports that
the process is up. Logs that need attention: `turn_failed` and
`qualification_turn_failed` (technical failure; a neutral callback was still built),
`llm_provider_unavailable` (the provider stayed down after the retries, with the last
status or error type) and `callback recusado` / `callback indisponivel` /
`callback desligado` (nothing was delivered), all with the `correlation_token` and no
customer text.

## License

[MIT](./LICENSE)
