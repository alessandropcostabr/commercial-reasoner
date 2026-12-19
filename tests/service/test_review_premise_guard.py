"""Guarda determinística do revisor: horário inventado dentro de uma frase de checagem.

Provedor falso: nenhuma chamada real. Casos do relatório de benchmark (seção 12.2):
`incerteza-com-turma-inventada` é decidido aqui; `incerteza-com-premissa` continua com o modelo.
"""
from uuid import uuid4

import pytest

import commercial_reasoner.service.llm as _L
from commercial_reasoner.service.contract import Outcome, ReasonRequest
from commercial_reasoner.service.reasoning import GeneratedTurn, reason

OPENING = "Quero ser Auxiliar Veterinário. Por favor, me envie as informações."
OFFER_WITHOUT_PRACTICE = (
    "Instituto ExemploVet. O curso de Auxiliar Veterinário é presencial em Vila Ipê. "
    "As aulas começam em 13 de fevereiro de 2027. Capacidade total de 20 alunos. "
    "Pagamento em 12x e desconto de quinze por cento até 1 de março."
)
INVENTED_CLASS = "Preciso confirmar se a turma de quarta à noite inclui aulas práticas."
PRACTICE_PREMISE = "Preciso confirmar com a equipe quantas horas de aula prática o curso tem."


def _request(playbook=OFFER_WITHOUT_PRACTICE, *, message=OPENING, **kwargs):
    return ReasonRequest(correlation_token=str(uuid4()), message=message, stage="qualificacao",
                         playbook=playbook, **kwargs)


def _provider(monkeypatch, verdict='{"supported": true, "asks_goal": false}'):
    calls = []

    async def provider(_req, messages, **_kwargs):
        calls.append(messages)
        return verdict

    monkeypatch.setattr(_L, "_provider_request", provider)
    return calls


def test_invented_class_in_a_check_sentence_is_rejected_without_the_model(monkeypatch, caplog):
    calls = _provider(monkeypatch)
    with caplog.at_level("INFO"):
        verdict = _L.llm_verify(_request(), INVENTED_CLASS)
    assert verdict == _L.ReplyReview(supported=False, asks_goal=False)
    assert calls == [] and "decision=check_premise_block" in caplog.text


def test_practice_premise_is_not_decided_by_the_guard(monkeypatch):
    # Limite conhecido: a premissa é um atributo do curso, não um horário; fica com o modelo.
    calls = _provider(monkeypatch, '{"supported": false, "asks_goal": false}')
    assert _L.llm_verify(_request(), PRACTICE_PREMISE).supported is False
    assert len(calls) == 1


@pytest.mark.parametrize("message,playbook,draft", [
    ("Quanto tempo dura o curso?", OFFER_WITHOUT_PRACTICE, "Ainda não tenho a duração confirmada para este curso."),
    ("Quero atuar na área, tem aula prática?", OFFER_WITHOUT_PRACTICE, "Preciso confirmar se há aulas práticas."),
    ("quanto custa?", OFFER_WITHOUT_PRACTICE, "Entendi sua preocupação. Preciso confirmar os pré-requisitos com a equipe."),
    ("Tem turma de quarta à noite?", OFFER_WITHOUT_PRACTICE, "Preciso confirmar se há turma de quarta à noite."),
    (OPENING, OFFER_WITHOUT_PRACTICE + " Turmas: quarta 19h.", "Preciso confirmar se a turma de quarta à noite ainda tem vaga."),
    (OPENING, OFFER_WITHOUT_PRACTICE + " Turmas aos sábados pela manhã.", "Vou verificar se a turma de sábado de manhã tem vaga."),
    (OPENING, OFFER_WITHOUT_PRACTICE, "A turma de quarta à noite começa em março."),  # não é checagem: modelo decide
    (OPENING, OFFER_WITHOUT_PRACTICE, "Vou confirmar: você prefere estudar à noite?"),  # pergunta ao cliente
])
def test_legitimate_drafts_still_reach_the_model(monkeypatch, message, playbook, draft):
    calls = _provider(monkeypatch)
    assert _L.llm_verify(_request(playbook, message=message), draft).supported is True
    assert len(calls) == 1


def test_customer_history_and_state_ground_the_schedule(monkeypatch):
    calls = _provider(monkeypatch)
    req = _request(message="E as vagas?", history=[{"role": "user", "text": "Só posso na quarta à noite."},
                                                    {"role": "bot", "text": "Entendi."}])
    assert _L.llm_verify(req, "Preciso confirmar se a turma de quarta à noite tem vagas.").supported is True
    assert len(calls) == 1


def test_bot_history_does_not_ground_an_invented_class(monkeypatch):
    calls = _provider(monkeypatch)
    req = _request(message="E as vagas?", history=[{"role": "bot", "text": "Temos a turma de quarta à noite."}])
    assert _L.llm_verify(req, "Preciso confirmar se a turma de quarta à noite tem vagas.").supported is False
    assert calls == []


def test_reason_falls_back_to_the_engine_notice_after_two_invented_classes(monkeypatch):
    calls = _provider(monkeypatch)
    out = reason(_request(), lambda _r: GeneratedTurn(response_text=INVENTED_CLASS, outcome=Outcome.CONTINUE),
                 _L.llm_verify)
    assert "quarta" not in out.response_text
    assert out.outcome is Outcome.CONTINUE and calls == []


@pytest.mark.parametrize("draft", ["Preciso confirmar se há turmas à noite.",
                                   "Vou verificar se existe turma aos sábados de manhã.",
                                   "Preciso confirmar se temos turma na quarta à noite."])
def test_existence_check_is_not_a_premise_review_p2(monkeypatch, draft):
    calls = _provider(monkeypatch)
    assert _L.llm_verify(_request(), draft).supported is True
    assert len(calls) == 1


def _fact(source, value, quote):
    return {"kind": "schedule_preference", "value": value, "source": source,
            "evidence": {"where": "current_conversation", "quote": quote, "on": "2026-12-18"}}


def test_customer_fact_quote_grounds_the_schedule_review_p2(monkeypatch):
    calls = _provider(monkeypatch)
    req = _request(message="E as vagas?", commercial_state={"interest": {"course": "x"}, "facts": [
        _fact("customer", "estudar em horário noturno", "Só posso estudar na quarta à noite.")]})
    assert _L.llm_verify(req, "Preciso confirmar se a turma de quarta à noite tem vagas.").supported is True
    assert len(calls) == 1


def test_inferred_fact_does_not_ground_the_schedule_review_p2(monkeypatch):
    calls = _provider(monkeypatch)
    req = _request(message="E as vagas?", commercial_state={"interest": {"course": "x"}, "facts": [
        {**_fact("engine_inference", "turma de quarta à noite", "essa mesmo"), "kind": "class_choice"}]})
    assert _L.llm_verify(req, "Preciso confirmar se a turma de quarta à noite tem vagas.").supported is False
    assert calls == []


@pytest.mark.parametrize("draft", ["Preciso confirmar se a turma das 19:00 tem vagas.",
                                   "Preciso confirmar se a turma das 19h tem vagas."])
def test_clock_time_in_a_definite_class_is_checked_review_p2(monkeypatch, draft):
    calls = _provider(monkeypatch)
    assert _L.llm_verify(_request(), draft).supported is False and calls == []
    assert _L.llm_verify(_request(OFFER_WITHOUT_PRACTICE + " Turmas às 19:30."), draft).supported is True
    assert len(calls) == 1
