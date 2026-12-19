"""Escolher, consultar e desfazer uma escolha são atos diferentes do cliente."""
import json
from uuid import uuid4

import pytest

from commercial_reasoner.service import llm
from commercial_reasoner.service.contract import ReasonRequest
from commercial_reasoner.service.reasoning import GeneratedTurn, ReplyReview, reason

SATURDAY = "turma de sábado de manhã"
OFFER = "Recomendo a turma de sábado de manhã."
OPTIONS = "Temos a turma de quarta à noite e a de sábado de manhã."
CORRECTION = "Calma, eu ainda não escolhi nenhuma turma."


def _fact(kind, value, quote, source="customer"):
    return {"kind": kind, "value": value, "source": source,
            "evidence": {"where": "current_conversation", "quote": quote, "on": "2026-12-01"}}


def _request(message, offer=None, *, chosen=False):
    facts = [
        _fact("schedule_preference", "sábado de manhã", "Prefiro sábado de manhã."),
        _fact("goal", "mudar de área", "Quero mudar de área."),
    ]
    if chosen:
        facts.append(_fact("class_choice", SATURDAY, "Qual turma combina comigo?", "engine_inference"))
    return ReasonRequest(
        correlation_token=str(uuid4()), message=message, stage="qualificacao", playbook=OPTIONS,
        history=[{"role": "bot", "text": offer}] if offer else [],
        commercial_state={"interest": {"course": "Curso fictício"}, "facts": facts},
    )


def _proposal(quote, value, source="customer"):
    return {"kind": "class_choice", "value": value, "quote": quote, "source": source}


@pytest.mark.parametrize("message,offer,value,source,accepted", [
    ("Qual turma combina comigo agora?", OFFER, SATURDAY, "engine_inference", False),
    ("Qual turma combina comigo agora", OFFER, SATURDAY, "engine_inference", False),
    ("Tem vaga no sábado de manhã?", OFFER, SATURDAY, "customer", False),
    ("Só posso estudar no sábado de manhã.", OFFER, SATURDAY, "customer", False),
    ("Ainda não escolhi a turma de sábado.", OFFER, SATURDAY, "customer", False),
    ("Escolho a turma de sábado de manhã.", None, SATURDAY, "customer", True),
    ("Escolho a turma de sábado. Como faço a inscrição?", OFFER, SATURDAY, "customer", True),
    ("Essa mesmo.", OFFER, SATURDAY, "engine_inference", True),
    ("Essa mesmo.", OFFER, "turma de quarta", "engine_inference", False),
    ("Essa mesmo.", OPTIONS, SATURDAY, "engine_inference", False),
    ("Essa mesmo.", "A secretaria abre sábado de manhã.", SATURDAY, "engine_inference", False),
    ("Essa mesmo.", None, SATURDAY, "engine_inference", False),
    ("Essa mesmo.", "Certo.", SATURDAY, "engine_inference", False),
    ("Essa mesmo.", "Temos atendimento sábado de manhã.", SATURDAY, "engine_inference", False),
    ("Essa mesmo.", "Turma de sábado de manhã, das 9h às 11h30.", SATURDAY, "engine_inference", True),
    ("Sábado de manhã.", "Você prefere sábado de manhã?", SATURDAY, "customer", False),
    ("Sábado à noite.", OPTIONS, "sábado à noite", "customer", False),
    ("Escolhi a turma de quarta.", OFFER, SATURDAY, "customer", False),
    ("Escolhi AV-12.", None, "turma AV-12", "customer", True),
    ("às quartas-feiras", OPTIONS, "turma de quarta", "customer", True),
    ("às quartas-feiras", None, "turma de quarta", "customer", False),
])
@pytest.mark.parametrize("approved", [True, False])
def test_so_aceite_da_turma_proposta_vira_escolha(message, offer, value, source, accepted, approved):
    req = _request(message, offer)
    out = reason(req, extract=lambda _: [_proposal(message, value, source)],
                 generate=lambda _: GeneratedTurn(response_text="Entendi."),
                 verify=lambda *_: ReplyReview(approved, False))

    expected = [value] if accepted else []
    assert [f["value"] for f in out.state_update["set"]] == expected
    assert out.state_update["clear"] == []
    assert [f.value for f in req._state_facts if f.kind == "class_choice"] == expected


def test_citacao_recortada_nao_transforma_negacao_em_aceite():
    quote = "escolho a turma de sábado de manhã"
    req = _request("Não " + quote + ".", OFFER)
    out = reason(req, extract=lambda _: [_proposal(quote, SATURDAY)])
    assert out.state_update == {"set": [], "clear": []}
    assert req._state_facts == req.commercial_state.facts


def _unexpected(*_):
    pytest.fail("A resposta sobre a própria escolha dispensa geração e revisão.")


@pytest.mark.parametrize("chosen", [True, False])
@pytest.mark.parametrize("negative", [True, False])
def test_retratacao_so_limpa_escolha_existente(chosen, negative):
    req = _request(CORRECTION + " Estou apenas pesquisando.", chosen=chosen)
    proposed = [_proposal(CORRECTION, "ainda não escolheu nenhuma turma")] if negative else []
    out = reason(req, extract=lambda _: proposed, generate=_unexpected, verify=_unexpected)

    assert out.state_update == {"set": [], "clear": ["class_choice"] if chosen else []}
    assert req._state_facts == [f for f in req.commercial_state.facts if f.kind != "class_choice"]
    assert "não escolheu" in out.response_text.lower()
    assert out.pending is None


@pytest.mark.parametrize("approved", [True, False])
def test_retratacao_antes_de_gerar_e_revisar_a_resposta_a_outra_pergunta(approved):
    req = _request(CORRECTION + " Quais são os dias das aulas?", chosen=True)
    expected = [f for f in req.commercial_state.facts if f.kind != "class_choice"]
    seen = set()

    def generate(current):
        assert current._state_facts == expected
        seen.add("generate")
        return GeneratedTurn(response_text=OPTIONS)

    def verify(current, _draft):
        assert current._state_facts == expected
        seen.add("verify")
        return ReplyReview(approved, False)

    out = reason(req, generate=generate, verify=verify)
    assert seen == {"generate", "verify"}
    assert req._state_facts == expected
    assert out.state_update == {"set": [], "clear": ["class_choice"]}


def test_troca_explicita_substitui_sem_limpar_a_nova_escolha():
    quote = "Escolho a turma de quarta."
    req = _request("Desfaço a minha escolha de turma. " + quote, chosen=True)
    out = reason(req, extract=lambda _: [_proposal(quote, "turma de quarta")])
    assert out.state_update["clear"] == []
    assert [f["value"] for f in out.state_update["set"]] == ["turma de quarta"]
    assert [f.value for f in req._state_facts if f.kind == "class_choice"] == ["turma de quarta"]


@pytest.mark.parametrize("message", ["Não.", "Estou só pesquisando.", "Eu não escolhi nenhuma turma?"])
def test_sem_retratacao_explicita_preserva_a_escolha(message):
    req = _request(message, chosen=True)
    out = reason(req, generate=lambda _: GeneratedTurn(response_text="Entendi."))
    assert req._state_facts == req.commercial_state.facts
    assert out.state_update == {"set": [], "clear": []}


def test_consulta_sem_escolha_nao_cria_uma():
    req = _request("Eu já escolhi alguma turma?", OFFER)
    out = reason(req, extract=lambda _: [_proposal(req.message, SATURDAY, "engine_inference")],
                 generate=_unexpected, verify=_unexpected)
    assert req._state_facts == req.commercial_state.facts
    assert out.state_update == {"set": [], "clear": []}
    assert "não" in out.response_text.lower() and "turma" in out.response_text.lower()
    assert out.pending is None


def test_retratacao_posterior_na_mesma_mensagem_invalida_o_primeiro_aceite():
    quote = "Escolho a turma de quarta."
    req = _request(quote + " Na verdade, não escolhi nenhuma turma.", chosen=True)
    out = reason(req, extract=lambda _: [_proposal(quote, "turma de quarta")])
    assert out.state_update == {"set": [], "clear": ["class_choice"]}


def test_trecho_recortado_de_uma_pergunta_nao_e_aceite():
    req = _request("Como escolho a turma de sábado de manhã?", OFFER)
    out = reason(req, extract=lambda _: [_proposal("escolho a turma de sábado de manhã", SATURDAY)])
    assert out.state_update == {"set": [], "clear": []}


def test_recomendacao_e_revisao_veem_a_disponibilidade_sem_inventar_escolha(monkeypatch):
    req = _request("Qual turma combina comigo agora?", OFFER)
    prompts, reviews = [], []

    def generate(current):
        prompts.append(llm.build_messages(current))
        return GeneratedTurn(response_text="Vaga garantida." if len(prompts) == 1 else OFFER)

    async def provider(request, messages, **kwargs):
        reviews.append(json.loads(messages[1]["content"]))
        return json.dumps({"supported": len(reviews) == 2, "asks_goal": False})

    monkeypatch.setattr(llm, "_provider_request", provider)
    out = reason(req, generate, llm.llm_verify, lambda _: [_proposal(req.message, SATURDAY, "engine_inference")])
    assert out.response_text == OFFER and out.pending is None
    assert out.state_update == {"set": [], "clear": []}
    assert len(prompts) == len(reviews) == 2
    for generated, reviewed in zip(prompts, reviews):
        note = generated[-2]["content"]
        assert "Prefiro sábado de manhã." in note and "turma escolhida" not in note
        facts = {f["kind"]: f["quote"] for f in reviewed["customer_declarations"]}
        assert facts["schedule_preference"] == "Prefiro sábado de manhã."
        assert "class_choice" not in facts


@pytest.mark.parametrize("value,accepted", [
    ("sábado às 9h", True),
    ("turma de sábado de manhã, das 9h às 11h30", True),
    ("sábado às 11h30", False),  # término não é início
    ("sábado às 10h", False),
])
def test_intervalo_e_uma_so_oferta_com_horario_de_inicio(value, accepted):
    req = _request("Essa mesmo.", "Turma de sábado de manhã, das 9h às 11h30.")
    out = reason(req, extract=lambda _: [_proposal(req.message, value, "engine_inference")])
    assert [f["value"] for f in out.state_update["set"]] == ([value] if accepted else [])


@pytest.mark.parametrize("last,accepted", [
    ("Não quero a turma de quarta.", False),
    ("Na verdade, não quero mais a de quarta.", False),
    ("Eu não escolhi a turma de quarta.", False),
    ("Não quero a turma de sábado.", True),
    ("Não quero saber os preços agora.", True),
])
def test_recusa_posterior_so_invalida_a_opcao_contestada(last, accepted):
    quote = "Escolho a turma de quarta."
    req = _request(quote + " " + last)
    out = reason(req, extract=lambda _: [_proposal(quote, "turma de quarta")])
    assert [f["value"] for f in out.state_update["set"]] == (["turma de quarta"] if accepted else [])
    assert out.state_update["clear"] == []


def test_intervalo_sem_dia_tambem_identifica_uma_unica_turma():
    req = _request("Essa mesmo.", "Turma das 9h às 11h30.")
    out = reason(req, extract=lambda _: [_proposal(req.message, "turma das 9h", "engine_inference")])
    assert [f["value"] for f in out.state_update["set"]] == ["turma das 9h"]


TWO_WEDNESDAYS = "Temos a turma de quarta de manhã e a de quarta à noite."


@pytest.mark.parametrize("offer,value,accepted", [
    ("Turma de quarta à noite.", "turma de quarta", True),
    (OPTIONS, "turma de quarta", True),
    (None, "turma de quarta", False),  # resumo sem oferta que o identifique
    (None, "turma de quarta à noite", True),
    (TWO_WEDNESDAYS, "turma de quarta", False),  # o resumo designaria duas turmas
    (TWO_WEDNESDAYS, "turma de quarta à noite", True),
    (OPTIONS, "turma de sábado", False),
    (OPTIONS, "turma da noite", True),
])
def test_valor_resumido_de_escolha_explicita_review_pr40(offer, value, accepted):
    # Review P2 da #40: o extrator pode resumir a turma escolhida por extenso.
    quote = "Escolho a turma de quarta à noite."
    req = _request(quote, offer)
    out = reason(req, extract=lambda _: [_proposal(quote, value)])
    assert [f["value"] for f in out.state_update["set"]] == ([value] if accepted else [])


def test_valor_resumido_nao_ignora_recusa_posterior():
    quote = "Escolho a turma de quarta à noite."
    req = _request(quote + " Não quero a turma de quarta.", OPTIONS)
    out = reason(req, extract=lambda _: [_proposal(quote, "turma de quarta")])
    assert out.state_update["set"] == []


TWO_EVENINGS = ("Temos a turma de quarta à noite, das 19h às 20h "
                "e a de quarta à noite, das 21h às 22h.")


@pytest.mark.parametrize("value", ["turma de quarta", "turma da noite", "turma de quarta à noite"])
def test_escolha_sem_opcao_unica_na_oferta_nao_vira_escolha_review_pr40(value):
    quote = "Escolho a turma de quarta à noite."
    req = _request(quote, TWO_EVENINGS)
    out = reason(req, extract=lambda _: [_proposal(quote, value)])
    assert out.state_update["set"] == []


@pytest.mark.parametrize("value", ["turma de quarta", "turma da noite", "turma de quarta à noite"])
def test_recusa_posterior_vale_contra_a_selecao_completa_review_pr40(value):
    quote = "Escolho a turma de quarta à noite."
    req = _request(quote + " Não quero a turma de quarta.", OPTIONS)
    out = reason(req, extract=lambda _: [_proposal(quote, value)])
    assert out.state_update["set"] == []
