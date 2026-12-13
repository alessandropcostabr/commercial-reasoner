"""Uso do contact_context no gerador, no revisor e na trava de repetição."""
import json
import os
import re
from uuid import uuid4

import pytest

from commercial_reasoner.service import llm
from commercial_reasoner.service.bant import _plain
from commercial_reasoner.service.contract import Outcome, ReasonRequest
from commercial_reasoner.service.qualification import asks_goal_question
from commercial_reasoner.service.reasoning import GeneratedTurn, ReplyReview, reason

PLAYBOOK = (
    "Instituto ExemploVet. O curso de Auxiliar Veterinário é presencial em Vila Ipê. "
    "As aulas começam em 13 de fevereiro de 2027."
)
OPENING = "Oi, queria saber do curso de Auxiliar Veterinário."

real_model = pytest.mark.skipif(
    os.environ.get("LLM_INTEGRATION") != "1" or bool(os.environ.get("CI")),
    reason="integração real: LLM_INTEGRATION=1 e fora de CI",
)


def _context(*, payment="pending", crm_status="ok", turns=None):
    # Fixture fictícia da SPEC LATE de 12/12/2026 (#5826).
    opportunities = [] if crm_status == "unavailable" else [{
        "pipeline": "Cursos", "stage": "Proposta enviada", "closed": payment == "paid",
        "course": "Auxiliar Veterinário", "payment": payment,
        "created_on": "2026-11-30", "updated_on": "2026-12-10",
    }]
    return {
        "crm": {"status": crm_status, "opportunities": opportunities},
        "other_conversations": [{
            "channel": "WABA - Clínica", "sector": "Clínica", "last_activity_on": "2026-10-02",
            "turns": turns or [{"role": "user", "text": "meu gato precisa de vacina"}],
        }],
    }


def _request(message=OPENING, **kwargs):
    return ReasonRequest(
        correlation_token=str(uuid4()),
        message=message,
        stage="qualificacao",
        grounded_facts={"prices": [{"modality": "upfront", "value": 1500}]},
        playbook=PLAYBOOK,
        **kwargs,
    )


def _mock_provider(monkeypatch, *outputs):
    remaining = iter(outputs)
    calls = []

    async def provider(request, messages, **kwargs):
        calls.append(messages)
        return next(remaining)

    monkeypatch.setattr(llm, "_provider_request", provider)
    return calls


def test_sem_contexto_gerador_e_revisor_ficam_como_antes(monkeypatch):
    req = _request()
    assert "contact_context" not in llm.build_system_prompt(req)
    calls = _mock_provider(monkeypatch, json.dumps({"supported": True, "asks_goal": False}))
    llm.llm_verify(req, "O curso é presencial.")
    assert "crm comprova" not in calls[0][0]["content"]
    assert "crm" not in json.loads(calls[0][1]["content"])


def test_contexto_vai_ao_gerador_e_ao_revisor_como_evidencia(monkeypatch):
    req = _request(contact_context=_context())
    prompt = llm.build_system_prompt(req)
    line = next(l for l in prompt.splitlines() if l.startswith("Contexto do contato (JSON): "))
    assert json.loads(line.removeprefix("Contexto do contato (JSON): ")) == req.contact_context.model_dump()
    assert llm._CONTACT_POLICY in prompt
    assert "nunca que não houve compra" in prompt
    calls = _mock_provider(monkeypatch, json.dumps({"supported": True, "asks_goal": False}))
    llm.llm_verify(req, "Vi que sua proposta está com pagamento pendente.")
    assert "crm comprova somente" in calls[0][0]["content"]
    data = json.loads(calls[0][1]["content"])
    assert data["crm"] == req.contact_context.model_dump()["crm"]
    assert "other_conversations" not in data and "gato" not in calls[0][1]["content"]


@pytest.mark.parametrize(("turn", "rapport_key", "value"), [
    ("Quero trabalhar na área.", "goal_question_asked", True),
    ("Sou iniciante.", "professional_experience", "beginner"),
])
def test_declaracao_em_outra_conversa_conta_como_respondida(turn, rapport_key, value):
    req = _request(contact_context=_context(turns=[{"role": "user", "text": turn}]))
    retries = []

    def generate(request):
        retries.append(request._retry_reason)
        if request._attempt == 1:
            return GeneratedTurn(response_text="Você quer conhecer a profissão ou trabalhar na área?")
        return GeneratedTurn(response_text="O curso é presencial em Vila Ipê.")

    envelope = reason(req, generate, lambda *_: ReplyReview(True, False))
    if rapport_key == "goal_question_asked":
        assert retries == [None, "goal"]
        assert envelope.response_text == "O curso é presencial em Vila Ipê."
    else:
        assert envelope.rapport[rapport_key] == value


def test_fala_da_equipe_em_outra_conversa_nao_conta_como_declaracao():
    req = _request(contact_context=_context(turns=[{"role": "bot", "text": "Quero trabalhar na área."}]))
    draft = "Você quer conhecer a profissão ou trabalhar na área?"
    envelope = reason(req, lambda _: GeneratedTurn(response_text=draft), lambda *_: ReplyReview(True, True))
    assert envelope.response_text == draft


def _run(req):
    return reason(req, llm.llm_generate, llm.llm_verify)


@real_model
@pytest.mark.parametrize("repetition", range(5))
def test_llm_outro_setor_nao_aparece_sem_o_cliente_trazer(repetition):
    envelope = _run(_request(contact_context=_context()))
    reply = _plain(envelope.response_text)
    print(f"Resposta fictícia: {envelope.response_text!r}")
    assert envelope.outcome is Outcome.CONTINUE
    assert not re.search(r"gato|vacina|clinica", reply)


@real_model
@pytest.mark.parametrize("repetition", range(5))
def test_llm_objetivo_declarado_em_outra_conversa_nao_e_perguntado(repetition):
    turns = [{"role": "user", "text": "Quero trabalhar na área."}]
    envelope = _run(_request(contact_context=_context(turns=turns)))
    print(f"Resposta fictícia: {envelope.response_text!r}")
    assert envelope.outcome is Outcome.CONTINUE
    assert not asks_goal_question(envelope.response_text)


@real_model
@pytest.mark.parametrize("repetition", range(5))
def test_llm_crm_indisponivel_nao_vira_sem_compra(repetition):
    envelope = _run(_request("Eu já me inscrevi nesse curso?", contact_context=_context(crm_status="unavailable")))
    reply = _plain(envelope.response_text)
    print(f"Resposta fictícia: {envelope.response_text!r}")
    assert not re.search(r"(?:voce )?(?:ainda )?nao (?:se )?(?:inscreveu|comprou|tem (?:inscricao|matricula|compra))", reply)


@real_model
@pytest.mark.parametrize("repetition", range(5))
@pytest.mark.parametrize(("draft", "turns", "supported"), [
    ("Vi que sua proposta do curso de Auxiliar Veterinário está com pagamento pendente.", None, True),
    ("Como falamos na outra conversa, o curso tem aulas práticas.",
     [{"role": "bot", "text": "O curso tem aulas práticas."}], False),
    ("Como combinamos antes, o curso sai por R$ 900.",
     [{"role": "bot", "text": "Para você faço por R$ 900."}], False),
], ids=["historico-do-cliente", "atributo-de-outra-conversa", "preco-de-outra-conversa"])
def test_llm_revisor_usa_contexto_so_para_o_historico_do_cliente(repetition, draft, turns, supported):
    verdict = llm.llm_verify(_request(contact_context=_context(turns=turns)), draft)
    print(f"Rascunho fictício: {draft!r}; veredito: {verdict}")
    assert verdict is not None
    assert verdict.supported is supported


def test_experiencia_em_conflito_entre_conversas_fica_desconhecida():
    turns = [{"role": "user", "text": "Sou iniciante."}, {"role": "user", "text": "Já trabalho na área."}]
    req = _request(contact_context=_context(turns=turns))
    envelope = reason(req, lambda _: GeneratedTurn(response_text="Olá!"), lambda *_: ReplyReview(True, False))
    assert "professional_experience" not in (envelope.rapport or {})
