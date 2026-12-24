"""Modelo e effort so do papel de revisao (LLM_REVIEW_MODEL / LLM_REVIEW_EFFORT).

Transporte falso (AsyncClient.post substituido): nenhuma chamada a provedor real.
"""
import asyncio
import json
import logging
import uuid

import httpx
import pytest

import commercial_reasoner.service.llm as _L
from commercial_reasoner.service.contract import ReasonRequest

_OPENAI = "https://api.openai.com/v1"
_OPENROUTER = "https://openrouter.ai/api/v1"
_LOGGER = "uvicorn.error.commercial_reasoner"
_SECRET = "sk-segredo-nao-pode-vazar"
_VERDICT = '{"supported": true, "asks_goal": false}'
_ITEM = {"id": "104", "revision": "2026-12-01T10:00:00.000000Z",
         "question": "Qual a duração do curso?", "answer": "O curso tem 85 horas."}


def _req(knowledge=None) -> ReasonRequest:
    return ReasonRequest(
        correlation_token=str(uuid.UUID(int=7)),
        message="mensagem-do-cliente-sigilosa",
        playbook="Instituto ExemploVet. Turmas: quarta 19h.",
        knowledge=knowledge,
        stage="qualificacao",
    )


def _ok(url, content=_VERDICT, finish="stop"):
    body = {"model": "devolvido", "choices": [{"finish_reason": finish, "message": {"content": content}}]}
    return httpx.Response(200, json=body, request=httpx.Request("POST", url))


def _install(monkeypatch, base, model, responder=None, review_model=None, effort=None):
    monkeypatch.setenv("LLM_API_KEY", _SECRET)
    monkeypatch.setenv("LLM_BASE_URL", base)
    monkeypatch.setenv("LLM_MODEL", model)
    for name, value in (("LLM_REVIEW_MODEL", review_model), ("LLM_REVIEW_EFFORT", effort)):
        if value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, value)
    monkeypatch.setattr(_L, "_BACKOFF_SECONDS", (0, 0, 0))
    _L._warn_review_effort_ignored.cache_clear()
    sent = []

    async def fake_post(self, url, **kwargs):
        sent.append(kwargs["json"])
        return (responder or (lambda u, n: _ok(u)))(url, len(sent))

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    return sent


def _call(role, req=None, temperature=0, max_tokens=96):
    return asyncio.run(_L._provider_request(
        req or _req(), [{"role": "user", "content": "x"}],
        temperature=temperature, max_tokens=max_tokens, role=role,
    ))


@pytest.mark.parametrize(("base", "model"), [
    (_OPENAI, "gpt-6-luna"), (_OPENAI, "gpt-5.4-mini"), (_OPENAI, "gpt-4.1-mini"),
    (_OPENROUTER, "qwen/qwen3-30b-a3b-instruct-2507"),
])
def test_sem_variaveis_o_payload_da_revisao_e_o_de_sempre(monkeypatch, base, model):
    sent = _install(monkeypatch, base, model)
    _call("review")
    _call("basic")
    review, basic = sent
    assert json.dumps(review) == json.dumps(basic)  # byte a byte
    assert review["model"] == model and review["temperature"] == 0
    assert review["max_completion_tokens" if base == _OPENAI else "max_tokens"] == 96


@pytest.mark.parametrize(("model", "effort"), [
    ("gpt-6-luna", "low"), ("gpt-6-luna", "medium"), ("gpt-5.4-mini", "low"),
    ("gpt-6-luna-2027-01-15", "low"),
])
def test_effort_do_revisor_omite_temperature_e_da_folga(monkeypatch, model, effort):
    sent = _install(monkeypatch, _OPENAI, "gpt-4.1-mini", review_model=model, effort=effort)
    _call("review")
    (payload,) = sent
    assert payload == {
        "model": model,
        "messages": [{"role": "user", "content": "x"}],
        "response_format": {"type": "json_object"},
        "max_completion_tokens": 2048,
        "reasoning_effort": effort,
    }


def test_effort_usa_o_modelo_padrao_quando_so_o_effort_e_configurado(monkeypatch):
    sent = _install(monkeypatch, _OPENAI, "gpt-6-luna", effort="low")
    _call("review", max_tokens=120)  # conflito de fontes: mesmo tratamento
    assert sent[0]["model"] == "gpt-6-luna" and sent[0]["reasoning_effort"] == "low"
    assert "temperature" not in sent[0] and sent[0]["max_completion_tokens"] == 2048


def test_so_o_modelo_do_revisor_troca_o_modelo_e_mantem_o_perfil(monkeypatch):
    sent = _install(monkeypatch, _OPENAI, "gpt-4.1-mini", review_model="gpt-5.4-mini")
    _call("review")
    assert sent[0]["model"] == "gpt-5.4-mini"
    assert sent[0]["reasoning_effort"] == "none" and sent[0]["temperature"] == 0
    assert sent[0]["max_completion_tokens"] == 96


def test_effort_none_e_igual_a_nao_configurar_mesmo_em_gpt_41(monkeypatch):
    sent = _install(monkeypatch, _OPENAI, "gpt-4.1-mini", effort="none")
    _call("review")
    assert "reasoning_effort" not in sent[0] and sent[0]["temperature"] == 0


@pytest.mark.parametrize("role_args", [
    dict(role="basic", temperature=0.4, max_tokens=500),
    dict(role="basic", temperature=0, max_tokens=60),  # pertinencia de topico
])
def test_papeis_basicos_nao_mudam_quando_so_o_revisor_e_configurado(monkeypatch, role_args):
    base = _install(monkeypatch, _OPENAI, "gpt-6-luna")
    _call(**role_args)
    configured = _install(monkeypatch, _OPENAI, "gpt-6-luna", review_model="gpt-5.4-mini", effort="medium")
    _call(**role_args)
    assert json.dumps(base[0]) == json.dumps(configured[0])
    assert configured[0]["model"] == "gpt-6-luna" and configured[0]["reasoning_effort"] == "none"


def test_papeis_do_servico_so_a_revisao_e_o_conflito_usam_o_revisor(monkeypatch):
    sent = _install(monkeypatch, _OPENAI, "gpt-6-luna", review_model="gpt-5.4-mini", effort="low",
                    responder=lambda u, n: _ok(u, [
                        _VERDICT, '{"conflict": false, "item_ids": []}', '{"items": [{"id": "104", "on_topic": true}]}',
                        '{"facts": []}', '{"response_text": "oi", "outcome": "continue"}',
                    ][n - 1]))
    req = _req([_ITEM])
    req._cited_items = list(req.knowledge)
    assert _L.llm_verify(req, "O curso tem 85 horas.").supported is True
    review, conflict, relevance = sent
    for payload in (review, conflict):
        assert payload["model"] == "gpt-5.4-mini" and payload["reasoning_effort"] == "low"
        assert "temperature" not in payload and payload["max_completion_tokens"] == 2048
    assert relevance["model"] == "gpt-6-luna" and relevance["reasoning_effort"] == "none"
    assert relevance["temperature"] == 0 and relevance["max_completion_tokens"] == 300
    state = {"interest": {"course": "Auxiliar Veterinário"}, "facts": []}
    _L.llm_extract(ReasonRequest.model_validate({**_req().model_dump(), "commercial_state": state}))
    _L.llm_generate(req)
    for payload in sent[3:]:
        assert payload["model"] == "gpt-6-luna" and payload["reasoning_effort"] == "none"
    assert [p["max_completion_tokens"] for p in sent[3:]] == [400, 500]


@pytest.mark.parametrize(("model", "review_model", "effort"), [
    ("gpt-4.1-mini", None, "low"),
    ("gpt-6-luna", "gpt-4.1-mini", "medium"),
    ("qwen/qwen3-30b-a3b-instruct-2507", None, "low"),
])
def test_effort_em_modelo_sem_suporte_e_erro_de_configuracao_visivel(
    monkeypatch, caplog, model, review_model, effort,
):
    sent = _install(monkeypatch, _OPENAI, model, review_model=review_model, effort=effort)
    with caplog.at_level(logging.INFO, logger=_LOGGER):
        with pytest.raises(RuntimeError, match="LLM_REVIEW_EFFORT"):
            _L.llm_settings()  # a aceitacao do /reason (503) e a partida chamam isto
        with pytest.raises(RuntimeError):
            _call("review")
    assert "llm_config_invalid LLM_REVIEW_EFFORT=" + effort in caplog.text
    assert sent == []  # nunca chega ao provedor para tomar 400 silencioso


@pytest.mark.parametrize("effort", ["high", "LOW", "xlow", "1"])
def test_effort_invalido_e_erro_de_configuracao(monkeypatch, effort):
    _install(monkeypatch, _OPENAI, "gpt-6-luna", effort=effort)
    with pytest.raises(RuntimeError, match="invalido"):
        _L.llm_settings()


def test_servico_nao_aceita_trabalho_com_config_do_revisor_invalida(monkeypatch):
    from commercial_reasoner.service import app as appmod

    _install(monkeypatch, _OPENAI, "gpt-4.1-mini", effort="low")
    monkeypatch.setenv("COMMERCIAL_REASONER_LLM", "llm")
    with pytest.raises(RuntimeError):  # o /reason responde 503 (RuntimeError de _providers)
        appmod._providers()


def test_variaveis_vazias_equivalem_a_ausentes(monkeypatch):
    sent = _install(monkeypatch, _OPENAI, "gpt-6-luna", review_model=" ", effort="")
    _call("review")
    assert sent[0]["model"] == "gpt-6-luna" and sent[0]["temperature"] == 0


def test_host_compativel_usa_o_modelo_do_revisor_e_ignora_effort_com_aviso(monkeypatch, caplog):
    sent = _install(monkeypatch, _OPENROUTER, "qwen/qwen3-30b-a3b-instruct-2507",
                    review_model="openai/gpt-6-luna", effort="low")
    with caplog.at_level(logging.INFO, logger=_LOGGER):
        _L.llm_settings()
        _call("review")
        _call("review")
    for payload in sent:
        assert payload == {
            "model": "openai/gpt-6-luna",
            "messages": [{"role": "user", "content": "x"}],
            "temperature": 0,
            "response_format": {"type": "json_object"},
            "max_tokens": 96,
        }
    warnings = [r for r in caplog.records if r.getMessage().startswith("llm_review_effort_ignored")]
    assert len(warnings) == 1 and warnings[0].levelno == logging.WARNING  # uma vez, nao por chamada


def test_resposta_truncada_do_revisor_e_indisponivel_sem_repetir(monkeypatch, caplog):
    # Mesmo um JSON completo e valido com finish_reason=length nao vira aprovacao.
    for content in ('{"supported": tr', _VERDICT, '{"supported": false, "asks_goal": false}'):
        sent = _install(monkeypatch, _OPENAI, "gpt-6-luna", effort="low",
                        responder=lambda u, n, c=content: _ok(u, c, finish="length"))
        caplog.clear()
        with caplog.at_level(logging.INFO, logger=_LOGGER):
            assert _L.llm_verify(_req(), "O curso tem 85 horas.") is None
        assert len(sent) == 1  # sem retry
        assert "decision=review_unavailable" in caplog.text
        assert "llm_review_truncated" in caplog.text and "finish_reason=length" in caplog.text
        assert "mensagem-do-cliente-sigilosa" not in caplog.text


def test_conflito_de_fontes_truncado_e_indisponivel(monkeypatch):
    _install(monkeypatch, _OPENAI, "gpt-6-luna", effort="low", responder=lambda u, n: (
        _ok(u) if n == 1 else _ok(u, '{"conflict": false, "item_ids": []}', finish="length")))
    req = _req([_ITEM])
    assert _L.llm_verify(req, "O curso tem 85 horas.") is None  # verificacao inconclusiva, como antes


def test_truncamento_nos_papeis_basicos_segue_como_antes(monkeypatch):
    _install(monkeypatch, _OPENAI, "gpt-6-luna", responder=lambda u, n: _ok(u, "parcial", finish="length"))
    assert _call("basic") == "parcial"


def test_telemetria_traz_papel_e_effort_sem_dados_do_cliente(monkeypatch, caplog):
    _install(monkeypatch, _OPENAI, "gpt-6-luna", effort="low")
    with caplog.at_level(logging.INFO, logger=_LOGGER):
        _call("review")
        _call("basic")
    review, basic = [r.getMessage() for r in caplog.records if r.getMessage().startswith("llm_call")]
    assert "role=review effort=low" in review and "model=gpt-6-luna" in review
    assert "role=basic effort=none" in basic
    assert "mensagem-do-cliente-sigilosa" not in caplog.text and _SECRET not in caplog.text


def test_telemetria_de_erro_traz_papel_e_effort(monkeypatch, caplog):
    _install(monkeypatch, _OPENAI, "gpt-6-luna", effort="medium", responder=lambda u, n: httpx.Response(
        400, json={"error": {"type": "invalid_request_error"}}, request=httpx.Request("POST", u)))
    with caplog.at_level(logging.INFO, logger=_LOGGER):
        assert _call("review") is None
        assert _call("basic") is None
    first, second = [r.getMessage() for r in caplog.records if r.getMessage().startswith("llm_provider_error")]
    assert "role=review effort=medium" in first and "role=basic effort=none" in second


def test_telemetria_em_host_compativel_nao_inventa_effort(monkeypatch, caplog):
    _install(monkeypatch, _OPENROUTER, "qwen/qwen3-30b-a3b-instruct-2507", effort="low")
    with caplog.at_level(logging.INFO, logger=_LOGGER):
        _call("review")
    assert "role=review effort=None" in caplog.text
