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


def test_customer_history_does_not_prove_the_class_exists_r3(monkeypatch):
    # Antes aceitava: "Só posso na quarta à noite" não é oferta. Preferência do cliente
    # não prova turma (SPEC: horário e turma só vêm do playbook). Pedir a existência fica livre.
    calls = _provider(monkeypatch)
    req = _request(message="E as vagas?", history=[{"role": "user", "text": "Só posso na quarta à noite."},
                                                    {"role": "bot", "text": "Entendi."}])
    assert _L.llm_verify(req, "Preciso confirmar se a turma de quarta à noite tem vagas.").supported is False
    assert calls == []
    assert _L.llm_verify(req, "Você mencionou quarta à noite. Preciso confirmar se há turma nesse horário.").supported is True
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


def test_customer_fact_quote_does_not_prove_the_class_exists_r3(monkeypatch):
    calls = _provider(monkeypatch)
    req = _request(message="E as vagas?", commercial_state={"interest": {"course": "x"}, "facts": [
        _fact("customer", "estudar em horário noturno", "Só posso estudar na quarta à noite.")]})
    assert _L.llm_verify(req, "Preciso confirmar se a turma de quarta à noite tem vagas.").supported is False
    assert calls == []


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


# --- R3: a turma existe só se dia, período e relógio vierem da MESMA opção da oferta ---------

def _guard(monkeypatch, playbook, draft, **kwargs):
    """True se o rascunho chegou ao revisor; False se a guarda o vetou sem consultar o modelo."""
    calls = _provider(monkeypatch)
    verdict = _L.llm_verify(_request(playbook, **kwargs), draft)
    assert (len(calls) == 1) is verdict.supported
    return verdict.supported


def _check(slot):
    return f"Preciso confirmar se a turma {slot} tem vagas."


@pytest.mark.parametrize("offer,slot,reaches_model", [
    # caso 1: dia de uma opção + período de outra não provam a turma
    ("Turmas: quarta de manhã e sábado à noite.", "de quarta à noite", False),
    ("Turmas: quarta de manhã e sábado à noite.", "de sábado de manhã", False),
    ("Turmas: quarta de manhã e sábado à noite.", "de quarta de manhã", True),
    ("Turmas: quarta de manhã e sábado à noite.", "de sábado à noite", True),
    ("Turmas: quarta 9h e sábado 19:30.", "de quarta à noite", False),
    # caso 3: o relógio exato é parte da opção
    ("Turma de quarta às 19:00.", "das 21h", False),
    ("Turma de quarta às 19:00.", "de quarta às 21h", False),
    ("Turma de quarta às 19:00.", "das 19h", True),
    ("Turma de quarta às 19:00.", "de quarta às 19h", True),
    ("Turma de quarta às 19:00.", "de quarta à noite", True),
    ("Turma de quarta às 19:00.", "de quarta à tarde", False),
    ("Turma de quarta à noite.", "de quarta às 21h", False),  # a fonte não traz o relógio
    # faixa: só o início é turma
    ("Aulas às quartas, das 19h às 22h.", "das 22h", False),
    ("Aulas às quartas, das 19h às 22h.", "das 19h", True),
    ("Aulas às quartas, das 19h às 22h.", "de quarta das 19h às 22h", True),
    ("Aulas às quartas, 19h-22h.", "das 22h", False),
    # Forma irregular (começa por período, termina em dia, período duplo no meio): uma opção
    # frouxa com todos os tokens da frase. Tudo o que é citado e está na frase vai ao revisor;
    # a combinação inexistente (marcada "frouxa") também passa a chegar a ele, de propósito.
    ("Aulas à noite, às quartas, das 19h às 22h.", "de quarta às 19h", True),
    ("Aulas à noite, às quartas, das 19h às 22h.", "de quarta às 22h", False),
    ("Aulas de manhã às quartas, 19h às sextas.", "de quarta às 19h", True),  # frouxa
    ("Aulas à noite, às quartas às 19h e sextas às 20h.", "de sexta às 20h", True),
    ("Aulas à noite, às quartas às 19h e sextas às 20h.", "de quarta às 19h", True),
    ("Aulas à noite, às quartas às 19h e sextas às 20h.", "de sexta às 19h", True),  # frouxa
    ("Aulas à noite, às quartas às 19h e sextas às 20h.", "de quarta às 22h", False),
    ("Aulas às quartas de manhã e à noite nas sextas.", "de sexta à noite", True),
    ("Aulas às quartas de manhã e à noite nas sextas.", "de quarta à noite", True),  # frouxa
    ("Aulas às quartas de manhã e à noite nas sextas.", "de sexta à tarde", False),
    ("Aulas às quartas de manhã e à noite nas sextas e sábados à tarde.", "de sábado à tarde", True),
    ("Aulas às quartas de manhã e à noite nas sextas e sábados à tarde.", "de sexta à noite", True),
    ("Aulas às quartas de manhã e à noite nas sextas e sábados à tarde.", "de sábado às 21h", False),
    ("Aulas às quartas de manhã e à noite nas sextas e sábados à tarde.", "de domingo à tarde", False),
    # forma regular: "quarta de manhã e à noite" (período duplo só no último grupo) segue estrita
    ("Aulas às quartas de manhã e à noite.", "de quarta à noite", True),
    ("Aulas às quartas de manhã e à noite, sábados à tarde.", "de sábado à noite", True),  # frouxa: T T no meio
    ("Aulas às quartas de manhã, sábados à tarde.", "de sábado de manhã", False),
    # dia e horário em frases/linhas separadas da MESMA fonte: uma opção frouxa
    ("Dia: quarta.\nHorário: 19h.", "de quarta às 19h", True),
    ("Dia: quarta.\nHorário: 19h.", "de quarta à noite", True),
    ("Dia: quarta.\nHorário: 19h.", "de quarta às 21h", False),
    ("Dia: quarta.\nHorário: 19h.", "de sábado às 19h", False),
    ("Dia: sábado.\nQuarta às 9h.", "de sábado às 9h", False),  # incompleta não se mistura com completa
    ("Aulas de segunda a sexta, às 19h.", "de quarta às 19h", True),
    ("Aulas de segunda-feira a quarta-feira, às 19h.", "de quinta às 19h", False),
    # dia abreviado ou numerado, só em contexto de dia (lista, faixa, "feira" ou horário ao lado)
    ("Seg e qua, 19h às 22h.", "de quarta à noite", True),
    ("Quarta 19h.", "de qua à noite", True),  # o rascunho também pode abreviar
    ("Quarta 19h.", "de sex à noite", False),
    ("Seg e qua, 19h às 22h.", "de sexta à noite", False),
    ("Seg e qua, 19h às 22h.", "de quarta às 22h", False),
    ("2ª e 4ª feira às 19h.", "de quarta às 19h", True),
    ("2ª e 4ª feira às 19h.", "de quinta às 19h", False),
    ("2ª a 6ª, das 19h às 22h.", "de sexta à noite", True),
    ("Aulas de 2a a 6a feira às 19h.", "de terça às 19h", True),
    ("Aulas de seg a sex às 19h.", "de quarta às 19h", True),
    ("Sáb. 8h às 12h.", "de sábado de manhã", True),
    ("Qua 19h.", "de quarta à noite", True),
    ("Para ter aula às 19h, chegue cedo.", "de terça às 19h", False),  # "ter" é verbo
    ("A 2ª parcela vence às 19h.", "de segunda às 19h", False),
    ("O curso tem 2a via do certificado. Sábado de manhã.", "de segunda de manhã", False),
    ("Vai ter a noite livre. Sábado de manhã.", "de terça à noite", False),
    # faixa que atravessa períodos: os períodos vão do início até antes do fim; o relógio é o início
    ("Sábados das 8h às 17h.", "de sábado à tarde", True),
    ("Sábados das 8h às 17h.", "de sábado de manhã", True),
    ("Sábados das 8h às 17h.", "de sábado às 8h", True),
    ("Sábados das 8h às 17h.", "de sábado à noite", False),
    ("Sábados das 8h às 17h.", "das 17h", False),
    ("Sábados das 8h às 12h.", "de sábado à tarde", False),
    ("Sábados das 8h às 12:00.", "de sábado à tarde", False),
    ("Sábados das 8h às 12h30.", "de sábado à tarde", True),
    ("Sábados das 8h às 12:30.", "de sábado à tarde", True),
    ("Sábados das 8h às 12h30.", "de sábado à noite", False),
    ("Quarta à noite, das 19h às 22h e sábado à tarde.", "de sábado à tarde", True),
    # equivalências: plural, acento, 19h/19:00, dias compartilhando o período
    ("Aulas nas quartas e sextas à noite.", "de sexta à noite", True),
    ("Aulas nas quartas e sextas à noite.", "de sexta de manhã", False),
    ("Aulas à noite, às terças e quintas.", "de quinta à noite", True),
    ("Aulas no sabado de manha.", "de sábado de manhã", True),
    ("Turma de quarta às 19h30.", "de quarta às 19:30", True),
])
def test_schedule_slot_must_come_from_one_offer_option_r3(monkeypatch, offer, slot, reaches_model):
    assert _guard(monkeypatch, offer, _check(slot)) is reaches_model


def test_options_in_different_lines_and_items_stay_separate_r3(monkeypatch):
    playbook = "Quarta de manhã.\nSábado à noite."
    assert _guard(monkeypatch, playbook, _check("de sábado à noite")) is True
    assert _guard(monkeypatch, playbook, _check("de quarta à noite")) is False
    # um item de knowledge é fonte autorizada; combinar com outra fonte continua proibido
    item = [{"id": "1", "revision": "2026-12-13T12:00:00.000000Z", "question": "Quando são as aulas?", "answer": "Sábado à noite."}]
    req = _request("Quarta de manhã.", knowledge=item)
    assert _L._invented_schedule_check(req, _check("de sábado à noite")) is False
    assert _L._invented_schedule_check(req, _check("de quarta à noite")) is True


def test_incomplete_sentences_never_join_across_sources_r3(monkeypatch):
    item = [{"id": "1", "revision": "2026-12-13T12:00:00.000000Z", "question": "Horário?", "answer": "Horário: 19h."}]
    req = _request("Dia: quarta.", knowledge=item)
    assert _L._invented_schedule_check(req, _check("de quarta às 19h")) is True
    req = _request("Dia: quarta. Horário: 19h.", knowledge=item)
    assert _L._invented_schedule_check(req, _check("de quarta às 19h")) is False


def test_class_code_in_a_title_covers_the_source_r3(monkeypatch):
    offer = "Turma T-204\nQuarta 19h\nSábado 9h"
    assert _guard(monkeypatch, offer, _check("T-204 de sábado de manhã")) is True
    assert _guard(monkeypatch, offer, _check("T-999")) is False
    assert _guard(monkeypatch, offer, _check("T-204 de sábado à noite")) is False


def test_class_code_must_belong_to_the_same_option_r3(monkeypatch):
    offer = "Turma T-204: quarta 19h. Turma T-205: sábado 9h."
    assert _guard(monkeypatch, offer, _check("T-204")) is True
    assert _guard(monkeypatch, offer, _check("T204 de quarta à noite")) is True
    assert _guard(monkeypatch, offer, _check("T-204 de sábado de manhã")) is False
    assert _guard(monkeypatch, offer, _check("T-999")) is False


@pytest.mark.parametrize("draft", [
    "Preciso confirmar se há turmas à noite.",
    "Preciso confirmar se existe turma de quarta à noite.",
    "Ainda não tenho a duração confirmada para este curso.",
    "Preciso confirmar os pré-requisitos com a equipe.",
    "Preciso confirmar se a turma tem vagas.",
    "Você quer a turma de quarta à noite?",
    "Vou confirmar a turma de quarta à noite que você pediu.",  # repete o pedido, não afirma
])
def test_honest_or_non_declarative_drafts_reach_the_model_r3(monkeypatch, draft):
    assert _guard(monkeypatch, "Turmas: sábado de manhã.", draft, message="Só posso quarta à noite.") is True


def test_request_echo_must_not_hide_an_invented_class_by_itself_r3(monkeypatch):
    # Sem a atribuição ao cliente a frase afirma a turma e cai na guarda.
    assert _guard(monkeypatch, "Turmas: sábado de manhã.", _check("de quarta à noite")) is False


# --- fluxo final: revisor, retry e fallback; rascunho vetado não é resposta entregue ---------

INVENTED_CASES = [
    ("Turmas: quarta de manhã e sábado à noite.", OPENING),
    ("O curso é presencial em Vila Ipê.", "Só posso estudar quarta à noite."),
    ("Turma de quarta às 19:00.", "Tem turma às 21h?"),
]
INVENTED_BY_CASE = [
    "Preciso confirmar se a turma de quarta à noite tem vagas.",
    "Preciso confirmar se a turma de quarta à noite tem vagas.",
    "Preciso confirmar se a turma das 21h tem vagas.",
]
HONEST = "Preciso confirmar se há turma nesse horário."


@pytest.mark.parametrize("case", range(3))
def test_legacy_flow_never_delivers_the_vetoed_draft_r3(monkeypatch, case):
    playbook, message = INVENTED_CASES[case]
    calls = _provider(monkeypatch)
    drafts = iter([INVENTED_BY_CASE[case]] * 2)
    out = reason(_request(playbook, message=message), lambda _r: GeneratedTurn(
        response_text=next(drafts), outcome=Outcome.CONTINUE), _L.llm_verify)
    assert out.response_text == "Preciso confirmar esse detalhe com a equipe."  # fallback do motor
    assert "turma" not in out.response_text and calls == []  # o vetado nunca foi nem ao revisor


@pytest.mark.parametrize("case", range(3))
def test_legacy_retry_delivers_the_honest_second_draft_r3(monkeypatch, case):
    playbook, message = INVENTED_CASES[case]
    calls = _provider(monkeypatch)
    drafts = iter([INVENTED_BY_CASE[case], HONEST])
    out = reason(_request(playbook, message=message), lambda _r: GeneratedTurn(
        response_text=next(drafts), outcome=Outcome.CONTINUE), _L.llm_verify)
    assert HONEST in out.response_text and "quarta" not in out.response_text
    assert len(calls) == 1  # só o segundo rascunho foi ao revisor


def test_legacy_flow_delivers_a_legitimate_slot_after_the_reviewer_r3(monkeypatch):
    calls = _provider(monkeypatch)
    draft = "Preciso confirmar se a turma de sábado à noite tem vagas."
    out = reason(_request("Turmas: quarta de manhã e sábado à noite."), lambda _r: GeneratedTurn(
        response_text=draft, outcome=Outcome.CONTINUE), _L.llm_verify)
    assert draft in out.response_text and len(calls) == 1


def _v1(monkeypatch, playbook, message, drafts):
    import json
    from pathlib import Path
    from commercial_reasoner.service.product_qualification import TurnProposal
    data = json.loads((Path(__file__).parents[1] / "fixtures/qualification-v1.json").read_text())["request"]
    data.update(playbook=playbook, message=message)
    req = ReasonRequest.model_validate(data)
    calls = _provider(monkeypatch)
    it = iter(drafts)

    def extract(r):
        r._qualification_proposal = TurnProposal(changes=[], clear=[], kind="discovery", age_rule=False)
        return []

    out = reason(req, lambda _r: GeneratedTurn(response_text=next(it)), _L.llm_verify, extract)
    return out, calls


# "iremos confirmar" não é removido pela promessa do v1, então chega à guarda; "preciso
# confirmar" já é cortado antes do revisor (o texto entregue nunca traz a turma).
@pytest.mark.parametrize("case", range(3))
def test_v1_flow_never_delivers_the_invented_class_r3(monkeypatch, case):
    playbook, message = INVENTED_CASES[case]
    draft = INVENTED_BY_CASE[case].replace("Preciso", "Iremos")
    out, calls = _v1(monkeypatch, playbook, message, [draft, draft])
    assert "turma" not in out.response_text and calls == []
    out, calls = _v1(monkeypatch, playbook, message, [INVENTED_BY_CASE[case], INVENTED_BY_CASE[case]])
    assert "turma" not in out.response_text


def test_v1_retry_delivers_the_honest_draft_and_keeps_the_legitimate_slot_r3(monkeypatch):
    bad = "Iremos confirmar se a turma de quarta à noite tem vagas."
    out, calls = _v1(monkeypatch, "Turmas: quarta de manhã e sábado à noite.", OPENING,
                     [bad, "Iremos confirmar se a turma de sábado à noite tem vagas."])
    assert "sábado à noite" in out.response_text and len(calls) == 1
