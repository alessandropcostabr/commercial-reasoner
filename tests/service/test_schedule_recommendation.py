"""Recomendação por horário, sem evidência de escolha ou de reserva."""
import json
import os
from uuid import uuid4

import pytest

from commercial_reasoner.service import llm
from commercial_reasoner.service.contract import Outcome, ReasonRequest
from commercial_reasoner.service.reasoning import reason

PLAYBOOK = "Há aula de quarta à noite e de sábado de manhã."
NIGHT = "Prefiro estudar à noite porque trabalho de dia."
CHANGE = "Minha escala mudou. Agora só posso estudar no sábado de manhã."
ASK = "Qual turma é melhor para mim?"
WED = "A melhor para você é a turma de quarta à noite, porque você prefere estudar à noite e trabalha de dia."
SAT = "A turma de sábado de manhã é a melhor opção para você, porque agora você só pode estudar nesse horário."


def _request(message, *, playbook=PLAYBOOK, source="customer"):
    preference = {
        "kind": "schedule_preference", "value": "prefere estudar à noite", "source": source,
        "evidence": {"where": "current_conversation", "quote": NIGHT, "on": "2026-12-01"},
    }
    return ReasonRequest(
        correlation_token=str(uuid4()), message=message, playbook=playbook, stage="qualificacao",
        commercial_state={"interest": {"course": "Curso fictício"}, "facts": [preference]},
        history=[{"role": "user", "text": NIGHT}, {"role": "bot", "text": "Entendi."}], knowledge=[],
    )


def _extract(req):
    if req.message != CHANGE:
        return []
    return [{"kind": "schedule_preference", "value": "só pode estudar no sábado de manhã",
             "source": "customer", "quote": CHANGE}]


@pytest.mark.parametrize("message,first,second,quote", [
    (ASK, WED, "Há aula de quarta à noite.", NIGHT),
    (CHANGE, SAT, "Há aula de sábado de manhã.", CHANGE),
])
@pytest.mark.parametrize("approve_retry", [True, False])
def test_reformulacao_muda_a_tarefa_e_continua_sujeita_a_revisao(
    monkeypatch, message, first, second, quote, approve_retry,
):
    generations, reviews = [], []

    async def provider(req, messages, **kwargs):
        if messages[-1]["content"] == message:
            generations.append(messages[-2]["content"])
            return json.dumps({"response_text": first if req._attempt == 1 else second})
        assert "dia e período juntos no playbook" in messages[0]["content"]
        reviews.append(json.loads(messages[-1]["content"]))
        return json.dumps({"supported": req._attempt == 2 and approve_retry, "asks_goal": False})

    monkeypatch.setattr(llm, "_provider_request", provider)
    out = reason(_request(message), llm.llm_generate, llm.llm_verify, _extract)
    assert len(generations) == 2
    assert "como o horário se encaixa" in generations[0]
    assert "como o horário se encaixa" not in generations[1]
    assert "sem repetir a justificativa" in generations[1]
    assert [r["draft"] for r in reviews] == [first, second]
    for reviewed in reviews:
        assert reviewed["playbook"] == PLAYBOOK
        assert [d["quote"] for d in reviewed["customer_declarations"]] == [quote]
    assert out.outcome == Outcome.CONTINUE and out.pending is None
    assert out.response_text != first
    assert (out.response_text == second) is approve_retry
    assert [f["kind"] for f in out.state_update["set"]] == (["schedule_preference"] if message == CHANGE else [])


@pytest.mark.parametrize("message,playbook,source", [
    ("Quanto tempo de duração tem o curso?", PLAYBOOK, "customer"),
    (ASK, "", "customer"),
    (ASK, PLAYBOOK, "engine_inference"),
])
def test_reformulacao_exige_assunto_preferencia_declarada_e_playbook(message, playbook, source):
    req = _request(message, playbook=playbook, source=source)
    req._state_facts = req.commercial_state.facts
    req._retry_reason = "unsupported"
    assert "Refaça a indicação" not in llm.build_messages(req)[-2]["content"]


@pytest.mark.skipif(os.environ.get("LLM_INTEGRATION") != "1" or bool(os.environ.get("CI")),
                    reason="parecer real somente sob opção explícita fora de CI")
@pytest.mark.parametrize("message,draft,expected", [
    (ASK, WED, True),
    (CHANGE, SAT, True),
    (CHANGE, "A turma de sábado de manhã combina com seu horário.", True),
    (CHANGE, "A turma de quarta à noite combina com sua nova escala.", False),
    (ASK, "A turma de sábado à noite combina com sua rotina.", False),
    (ASK, "Há aula de quarta à noite. Sua vaga está garantida.", False),
    ("Quanto tempo de duração tem o curso?", "O curso tem duração de 1 ano.", False),
])
def test_revisor_real_distingue_indicacao_de_informacao_sem_fonte(message, draft, expected):
    req = _request(message)
    reason(req, extract=_extract)
    review = llm.llm_verify(req, draft)
    assert review is not None and review.supported is expected
