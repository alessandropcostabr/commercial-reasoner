"""Perfil por modelo no caminho OpenAI, erro 4xx visivel e telemetria por chamada (C5).

Transporte falso (AsyncClient.post substituido): nenhuma chamada a provedor real.
"""
import asyncio
import json
import logging
import uuid

import httpx
import pytest

import commercial_reasoner.service.llm as _L
from commercial_reasoner.service.contract import Outcome, ReasonRequest

_OPENAI = "https://api.openai.com/v1"
_OPENROUTER = "https://openrouter.ai/api/v1"
_LOGGER = "uvicorn.error.commercial_reasoner"
_SECRET = "sk-segredo-nao-pode-vazar"
_BODY = '{"response_text": "oi", "outcome": "continue"}'


def _req() -> ReasonRequest:
    return ReasonRequest(
        correlation_token=str(uuid.UUID(int=7)),
        message="mensagem-do-cliente-sigilosa",
        history=[],
        grounded_facts={"prices": [{"modality": "upfront", "value": 1000}]},
        rapport={"heat": "quente"},
        stage="closing",
    )


def _ok(url, usage=..., headers=None, **extra):
    body = {
        "model": "modelo-devolvido-2026-01-01",
        "choices": [{"finish_reason": "stop", "message": {"content": _BODY}}],
        **extra,
    }
    if usage is not ...:
        body["usage"] = usage
    return httpx.Response(200, json=body, headers=headers, request=httpx.Request("POST", url))


def _install(monkeypatch, base, model, responder):
    monkeypatch.setenv("LLM_API_KEY", _SECRET)
    monkeypatch.setenv("LLM_BASE_URL", base)
    monkeypatch.setenv("LLM_MODEL", model)
    monkeypatch.setattr(_L, "_BACKOFF_SECONDS", (0, 0, 0))
    sent = []

    async def fake_post(self, url, **kwargs):
        sent.append(kwargs["json"])
        return responder(url, len(sent))

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    return sent


@pytest.mark.parametrize(("base", "model", "limit_key", "effort"), [
    (_OPENAI, "gpt-4.1-mini", "max_completion_tokens", None),
    (_OPENAI, "gpt-4.1-mini-2025-04-14", "max_completion_tokens", None),
    (_OPENAI, "gpt-5.4-mini", "max_completion_tokens", "none"),
    (_OPENAI, "gpt-6-luna", "max_completion_tokens", "none"),
    (_OPENAI, "gpt-6-luna-2027-01-15", "max_completion_tokens", "none"),
    (_OPENROUTER, "openai/gpt-6-luna", "max_tokens", None),
    (_OPENROUTER, "qwen/qwen3-30b-a3b-instruct-2507", "max_tokens", None),
])
def test_payload_por_modelo_c5(monkeypatch, base, model, limit_key, effort):
    sent = _install(monkeypatch, base, model, lambda url, n: _ok(url))
    text = asyncio_run(_req(), temperature=0.4, max_tokens=500)
    assert text == _BODY
    (payload,) = sent
    assert payload["model"] == model
    assert payload["temperature"] == 0.4
    assert payload.get("reasoning_effort") == effort
    assert payload[limit_key] == 500
    assert ({"max_tokens", "max_completion_tokens"} & payload.keys()) == {limit_key}


def asyncio_run(req, **kw):
    return asyncio.run(_L._provider_request(req, [{"role": "user", "content": "x"}], **kw))


@pytest.mark.parametrize("status", [400, 401, 403, 404])
def test_4xx_de_configuracao_fica_visivel_sem_vazar_dados(monkeypatch, caplog, status):
    error = {"error": {"type": "invalid_request_error", "code": "unsupported_value",
                       "param": "temperature",
                       "message": "mensagem-do-cliente-sigilosa " + _SECRET}}
    sent = _install(monkeypatch, _OPENAI, "gpt-6-luna", lambda url, n: httpx.Response(
        status, json=error, request=httpx.Request("POST", url)))
    with caplog.at_level(logging.INFO, logger=_LOGGER):
        turn = _L.llm_generate(_req())
    assert turn == {"response_text": "", "outcome": Outcome.ESCALATE}  # cliente continua seguro
    assert len(sent) == 1  # nao repete como transitorio
    records = [r for r in caplog.records if r.getMessage().startswith("llm_provider_error")]
    assert len(records) == 1 and records[0].levelno == logging.WARNING
    line = records[0].getMessage()
    for expected in (f"status={status}", "model=gpt-6-luna", "error_type=invalid_request_error",
                     "error_code=unsupported_value", "error_param=temperature",
                     f"correlation_token={_req().correlation_token}"):
        assert expected in line
    assert "mensagem-do-cliente-sigilosa" not in caplog.text
    assert _SECRET not in caplog.text and "Bearer" not in caplog.text
    assert "decision=generation_unavailable" in caplog.text  # fallback segue distinguivel


def test_4xx_sem_corpo_json_registra_campos_ausentes(monkeypatch, caplog):
    _install(monkeypatch, _OPENAI, "gpt-6-luna", lambda url, n: httpx.Response(
        401, content=b"<html>nope</html>", request=httpx.Request("POST", url)))
    with caplog.at_level(logging.INFO, logger=_LOGGER):
        asyncio_run(_req(), temperature=0, max_tokens=10)
    assert "status=401 host=api.openai.com model=gpt-6-luna" in caplog.text
    assert "error_type=None error_code=None error_param=None" in caplog.text
    assert "nope" not in caplog.text


def test_valores_do_provedor_nao_quebram_a_linha_de_log(monkeypatch, caplog):
    error = {"error": {"type": "x\nllm_call forjado", "code": 5, "param": "a" * 500}}
    _install(monkeypatch, _OPENAI, "gpt-6-luna", lambda url, n: httpx.Response(
        400, json=error, request=httpx.Request("POST", url)))
    with caplog.at_level(logging.INFO, logger=_LOGGER):
        asyncio_run(_req(), temperature=0, max_tokens=10)
    (line,) = [r.getMessage() for r in caplog.records if r.getMessage().startswith("llm_provider_error")]
    assert "\n" not in line and len(line) < 400


def test_transitorio_continua_repetindo_e_nao_vira_erro_de_configuracao(monkeypatch, caplog):
    sent = _install(monkeypatch, _OPENAI, "gpt-6-luna", lambda url, n: (
        httpx.Response(429, json={}, request=httpx.Request("POST", url)) if n == 1 else _ok(url)))
    with caplog.at_level(logging.INFO, logger=_LOGGER):
        assert asyncio_run(_req(), temperature=0, max_tokens=10) == _BODY
    assert len(sent) == 2
    assert "llm_provider_error" not in caplog.text


def test_telemetria_com_usage_completo(monkeypatch, caplog):
    usage = {"prompt_tokens": 120, "completion_tokens": 30, "total_tokens": 150,
             "prompt_tokens_details": {"cached_tokens": 64},
             "completion_tokens_details": {"reasoning_tokens": 0}}
    _install(monkeypatch, _OPENAI, "gpt-6-luna",
             lambda url, n: _ok(url, usage=usage, headers={"x-request-id": "req_abc123"}))
    with caplog.at_level(logging.INFO, logger=_LOGGER):
        assert asyncio_run(_req(), temperature=0, max_tokens=10) == _BODY
    (line,) = [r.getMessage() for r in caplog.records if r.getMessage().startswith("llm_call")]
    for expected in ("model=gpt-6-luna", "returned_model=modelo-devolvido-2026-01-01",
                     "request_id=req_abc123", "finish_reason=stop", "input_tokens=120",
                     "cached_tokens=64", "output_tokens=30", "reasoning_tokens=0",
                     f"correlation_token={_req().correlation_token}", "duration_ms="):
        assert expected in line
    assert "mensagem-do-cliente-sigilosa" not in caplog.text and _SECRET not in caplog.text


@pytest.mark.parametrize("usage", [..., None, {}, {"prompt_tokens": "x", "prompt_tokens_details": None}])
def test_telemetria_com_usage_ausente_e_none_nao_zero(monkeypatch, caplog, usage):
    _install(monkeypatch, _OPENAI, "gpt-4.1-mini", lambda url, n: _ok(url, usage=usage))
    with caplog.at_level(logging.INFO, logger=_LOGGER):
        assert asyncio_run(_req(), temperature=0, max_tokens=10) == _BODY
    (line,) = [r.getMessage() for r in caplog.records if r.getMessage().startswith("llm_call")]
    assert ("input_tokens=None cached_tokens=None output_tokens=None "
            "reasoning_tokens=None") in line
    assert "request_id=None" in line


def test_telemetria_registra_escrita_de_cache_so_quando_o_provedor_informa(monkeypatch, caplog):
    usage = {"prompt_tokens": 120, "prompt_tokens_details": {"cached_tokens": 64, "cache_write_tokens": 40}}
    _install(monkeypatch, _OPENAI, "gpt-6-luna", lambda url, n: _ok(url, usage=usage))
    with caplog.at_level(logging.INFO, logger=_LOGGER):
        asyncio_run(_req(), temperature=0, max_tokens=10)
    (line,) = [r.getMessage() for r in caplog.records if r.getMessage().startswith("llm_call")]
    assert "cached_tokens=64" in line and "cache_write_tokens=40" in line


@pytest.mark.parametrize("details", [{"cached_tokens": 64}, {"cache_write_tokens": "x"},
                                     {"cache_write_tokens": None}, {"cache_write_tokens": True}, None])
def test_telemetria_sem_escrita_de_cache_informada_fica_none_nao_zero(monkeypatch, caplog, details):
    usage = {"prompt_tokens": 120, "prompt_tokens_details": details}
    _install(monkeypatch, _OPENAI, "gpt-6-luna", lambda url, n: _ok(url, usage=usage))
    with caplog.at_level(logging.INFO, logger=_LOGGER):
        asyncio_run(_req(), temperature=0, max_tokens=10)
    (line,) = [r.getMessage() for r in caplog.records if r.getMessage().startswith("llm_call")]
    assert "cache_write_tokens=None" in line and "cache_write_tokens=0" not in line


def test_telemetria_com_2xx_malformado_nao_quebra(monkeypatch, caplog):
    _install(monkeypatch, _OPENAI, "gpt-6-luna", lambda url, n: httpx.Response(
        200, content=b"nao e json", request=httpx.Request("POST", url)))
    with caplog.at_level(logging.INFO, logger=_LOGGER):
        assert asyncio_run(_req(), temperature=0, max_tokens=10) == ""
    assert "finish_reason=None" in caplog.text and "input_tokens=None" in caplog.text


@pytest.mark.parametrize("cause", ["ConnectError", "status=503"])
def test_provedor_fora_do_ar_deixa_a_causa_no_log(monkeypatch, caplog, cause):
    def respond(url, _n):
        if cause == "ConnectError":
            raise httpx.ConnectError("segredo na mensagem")
        return httpx.Response(503, json={}, request=httpx.Request("POST", url))

    _install(monkeypatch, "https://api.openai.com/v1", "gpt-6-luna", respond)
    req = _req()
    with caplog.at_level("WARNING", logger="uvicorn.error.commercial_reasoner"):
        assert asyncio_run(req, temperature=0, max_tokens=5) is None
    line, = [r.getMessage() for r in caplog.records if "llm_provider_unavailable" in r.getMessage()]
    assert req.correlation_token in line and f"last={cause}" in line and "calls=4" in line
    assert "segredo" not in caplog.text


@pytest.mark.parametrize("modality,explained", [("card_total", True), ("installment_plan_total", True), ("upfront", False)])
def test_revisor_recebe_o_nome_das_formas_parceladas(monkeypatch, modality, explained):
    sent = []

    async def provider(_req, messages, **_kw):
        sent.append(messages[0]["content"])
        return json.dumps({"supported": True, "asks_goal": False})

    monkeypatch.setattr(_L, "_provider_request", provider)
    req = _req().model_copy(update={"grounded_facts": _req().grounded_facts.model_validate(
        {"prices": [{"modality": modality, "value": 1000}]})})
    _L.llm_verify(req, "Sim.")
    assert ("no boleto parcelado" in sent[0]) is explained


def test_prazo_esgotado_durante_a_chamada_nao_culpa_a_falha_anterior(monkeypatch, caplog):
    answers = iter([httpx.Response(503, json={}, request=httpx.Request("POST", "https://x"))])

    async def post(self, url, **kwargs):
        return next(answers, None) or await asyncio.sleep(5)

    _install(monkeypatch, "https://api.openai.com/v1", "gpt-6-luna", None)
    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    with caplog.at_level("WARNING", logger="uvicorn.error.commercial_reasoner"):
        assert asyncio_run(_req(), temperature=0, max_tokens=5, time_limit=0.05) is None
    assert "calls=2 last=timeout" in caplog.text
