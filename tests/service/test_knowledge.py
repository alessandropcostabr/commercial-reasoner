"""Itens aprovados da base de conhecimento do setor: contrato, citação, revisor e conflito."""
import asyncio
import json
from uuid import uuid4

import pytest
from pydantic import ValidationError

from commercial_reasoner.service import llm
from commercial_reasoner.service.contract import Outcome, ReasonRequest, serialize
from commercial_reasoner.service.reasoning import GeneratedTurn, ReplyReview, reason

OLD_KEYS = [
    "event_id", "timestamp", "correlation_token", "response_text", "technique",
    "rapport", "stage", "bant", "commitment_category", "outcome",
]
REV = "2026-12-01T10:00:00.000000Z"
DURATION = {"id": "104", "revision": REV, "question": "Qual a duração do curso?",
            "answer": "O curso tem 34 aulas e 85 horas."}
MONTHS = {"id": "984", "revision": "2026-11-20T08:30:00.123456Z", "question": "Em quanto tempo termino?",
          "answer": "A conclusão leva de 6 a 8 meses."}
OTHER_MONTHS = {"id": "916", "revision": REV, "question": "Qual o prazo de conclusão?",
                "answer": "A conclusão leva cerca de 10 meses."}


def _request(knowledge=None, message="quanto tempo dura o curso?", **kwargs):
    return ReasonRequest(
        correlation_token=str(uuid4()), message=message, stage="qualificacao",
        playbook="Instituto ExemploVet. Turmas: quarta 19h.", knowledge=knowledge, **kwargs,
    )


def _state():
    return {"interest": {"course": "Auxiliar Veterinário"}, "facts": []}


def _ok(_req, _draft):
    return ReplyReview(True, False)


def _body(env):
    return json.loads(serialize(env))


def test_sem_knowledge_o_envelope_e_o_contrato_anterior():
    env = reason(_request(), lambda _r: GeneratedTurn(response_text="Olá."), _ok)
    assert list(_body(env)) == OLD_KEYS


def test_knowledge_vazio_liga_a_chave_nova():
    env = reason(_request([]), lambda _r: GeneratedTurn(response_text="Olá."), _ok)
    assert list(_body(env)) == OLD_KEYS + ["knowledge_citations"]
    assert _body(env)["knowledge_citations"] == []


@pytest.mark.parametrize("knowledge", [
    [DURATION] * 2,  # id repetido
    [{**DURATION, "id": str(i)} for i in range(1, 7)],  # mais de 5 itens
    [{**DURATION, "extra": 1}],  # campo fora do contrato
    [{**DURATION, "id": 104}],  # id deve ser string decimal
    [{**DURATION, "id": "0104"}],
    [{**DURATION, "revision": "2026-12-01T10:00:00Z"}],  # sem microssegundos
    [{**DURATION, "revision": "2026-02-30T10:00:00.000000Z"}],  # instante inexistente
    [{**DURATION, "question": "q" * 301}],
    [{**DURATION, "answer": "a" * 1501}],
    [{**DURATION, "id": str(i), "answer": "é" * 1500} for i in range(1, 4)],  # acima de 8 KiB
])
def test_knowledge_fora_do_contrato_e_recusado(knowledge):
    with pytest.raises(ValidationError):
        _request(knowledge)


def test_limites_contam_code_points():
    _request([{**DURATION, "question": "é" * 300, "answer": "ç" * 1500}])


def test_so_itens_enviados_contam_como_citados():
    seen = []

    def verify(req, _draft):
        seen.append([item.id for item in req._cited_items])
        return ReplyReview(True, False)

    gen = lambda _r: GeneratedTurn(response_text="O curso tem 85 horas.", cited_item_ids=["104", "999", "104"])
    env = reason(_request([DURATION, MONTHS]), gen, verify)
    assert seen == [["104"]]
    assert _body(env)["knowledge_citations"] == [{"id": "104", "revision": REV, "use": "support"}]


def test_conflito_vira_citacao_de_conflito_e_pending_com_estado():
    gen = lambda _r: GeneratedTurn(response_text="", pending_topic="tempo dura o curso",
                                   cited_item_ids=["984"], knowledge_conflict=["984", "916", "777"])
    env = reason(_request([DURATION, MONTHS, OTHER_MONTHS], commercial_state=_state()), gen, _ok)
    body = _body(env)
    assert body["knowledge_citations"] == [
        {"id": "984", "revision": "2026-11-20T08:30:00.123456Z", "use": "conflict"},
        {"id": "916", "revision": REV, "use": "conflict"},
    ]
    assert body["pending"] == {"topic": "tempo dura o curso", "reason": "knowledge_conflict"}
    assert body["response_text"] == "Sobre tempo dura o curso, preciso confirmar com a equipe."


def test_conflito_sem_estado_fica_so_na_citacao():
    gen = lambda _r: GeneratedTurn(response_text="", pending_topic="tempo dura o curso",
                                   knowledge_conflict=["984", "916"])
    body = _body(reason(_request([MONTHS, OTHER_MONTHS]), gen, _ok))
    assert "pending" not in body
    assert [c["use"] for c in body["knowledge_citations"]] == ["conflict", "conflict"]


def test_conflito_nomeado_tira_a_fala_mesmo_com_texto():
    # Divergência item x playbook: um id basta, e nenhum valor sai na fala.
    gen = lambda _r: GeneratedTurn(response_text="O curso tem 60 horas, mas um item diz 85.",
                                   cited_item_ids=["104"], knowledge_conflict=["104"])
    body = _body(reason(_request([DURATION], commercial_state=_state()), gen, _ok))
    assert body["response_text"] == "Sobre quanto tempo dura o curso, preciso confirmar com a equipe."
    assert body["knowledge_citations"] == [{"id": "104", "revision": REV, "use": "conflict"}]
    assert body["pending"]["reason"] == "knowledge_conflict"


def test_divergencia_achada_pela_conferencia_vira_conflito_no_envelope():
    # O gerador não nomeia a divergência; a conferência do revisor aponta os itens.
    def verify(req, _draft):
        req._conflict_ids = ["984", "916"]
        return ReplyReview(False, False)

    gen = lambda _r: GeneratedTurn(response_text="Leva cerca de 10 meses.", cited_item_ids=["916"])
    body = _body(reason(_request([MONTHS, OTHER_MONTHS], commercial_state=_state()), gen, verify))
    # Na segunda tentativa os ids já estão em conflito: só a frase do ponto pendente sai.
    assert body["response_text"] == "Sobre quanto tempo dura o curso, preciso confirmar com a equipe."
    assert [(c["id"], c["use"]) for c in body["knowledge_citations"]] == [("984", "conflict"), ("916", "conflict")]
    assert body["pending"] == {"topic": "quanto tempo dura o curso", "reason": "knowledge_conflict"}


def test_fala_apoiada_em_item_em_conflito_nao_sai():
    # O gerador afirma pelo item 984 e também o aponta em conflito: ele não conta como citado.
    def verify(req, _draft):
        return ReplyReview(any(item.id == "984" for item in req._cited_items), False)

    gen = lambda _r: GeneratedTurn(response_text="Leva de 6 a 8 meses.",
                                   cited_item_ids=["984"], knowledge_conflict=["984", "916"])
    env = reason(_request([MONTHS, OTHER_MONTHS]), gen, verify)
    assert env.response_text == "Sobre quanto tempo dura o curso, preciso confirmar com a equipe."
    assert [c["use"] for c in _body(env)["knowledge_citations"]] == ["conflict", "conflict"]


def test_escalate_nao_cita_itens():
    gen = lambda _r: GeneratedTurn(response_text="Vou encaminhar.", outcome=Outcome.ESCALATE, cited_item_ids=["104"])
    env = reason(_request([DURATION], message="quero falar com uma pessoa"), gen, _ok)
    assert _body(env)["knowledge_citations"] == []


def test_gerador_recebe_todos_os_itens_e_a_regra_so_com_knowledge():
    prompt = llm.build_system_prompt(_request([DURATION, MONTHS]))
    assert '"id": "104"' in prompt and '"id": "984"' in prompt
    assert "cited_item_ids" in prompt and "nunca de preço ou pagamento" in prompt
    plain = llm.build_system_prompt(_request())
    assert "cited_item_ids" not in plain and "knowledge" not in plain


def test_parse_do_gerador_normaliza_ids():
    raw = json.dumps({"response_text": "O curso tem 85 horas.", "cited_item_ids": [104, "984", True, 2.0, "x", 0],
                      "knowledge_conflict": None})
    parsed = llm._parse_generated(raw, json.loads(raw))
    assert parsed["cited_item_ids"] == ["104", "984"]
    assert "knowledge_conflict" not in parsed


def test_revisor_ve_so_os_itens_citados(monkeypatch):
    calls = []

    async def provider(request, messages, **kwargs):
        calls.append(messages)
        return json.dumps({"supported": True, "asks_goal": False})

    monkeypatch.setattr(llm, "_provider_request", provider)
    req = _request([DURATION, MONTHS])
    req._cited_items = [req.knowledge[0]]
    llm.llm_verify(req, "O curso tem 85 horas.")
    data = json.loads(calls[0][1]["content"])
    # Item não citado não chega ao revisor: não pode sustentar a fala (E1).
    assert [item["id"] for item in data["knowledge"]] == ["104"]
    assert "outro curso, minicurso, evento ou produto não tem suporte" in calls[0][0]["content"]
    # A conferência de divergência continua vendo todos os itens.
    conflict = json.loads(calls[1][1]["content"])
    assert [item["id"] for item in conflict["knowledge"]] == ["104", "984"]
    # Sem knowledge no request, o revisor não ganha a chave nem a regra.
    calls.clear()
    llm.llm_verify(_request(), "O curso tem 85 horas.")
    assert "knowledge" not in json.loads(calls[0][1]["content"])


def _review_provider(monkeypatch, answers):
    calls = []

    async def provider(request, messages, **kwargs):
        calls.append(messages)
        return answers.pop(0)

    monkeypatch.setattr(llm, "_provider_request", provider)
    return calls


def test_conferencia_de_divergencia_reprova_e_guarda_os_ids(monkeypatch):
    calls = _review_provider(monkeypatch, [
        json.dumps({"supported": True, "asks_goal": False}),
        json.dumps({"conflict": True, "item_ids": ["984", "916", "555"]}),
    ])
    req = _request([MONTHS, OTHER_MONTHS])
    review = llm.llm_verify(req, "Leva de 6 a 8 meses.")
    assert review == ReplyReview(False, False)
    assert req._conflict_ids == ["984", "916"]
    data = json.loads(calls[1][1]["content"])
    assert [item["id"] for item in data["knowledge"]] == ["984", "916"] and "playbook" in data


def test_parecer_e_divergencia_rodam_ao_mesmo_tempo(monkeypatch):
    """As duas chamadas nao dependem uma da outra: em serie, o cliente esperava a soma."""
    started = []

    async def provider(request, messages, **kwargs):
        started.append(messages)
        async with asyncio.timeout(1):
            while len(started) < 2:
                await asyncio.sleep(0)
        return json.dumps({"supported": True, "asks_goal": False} if messages is started[0]
                          else {"conflict": False, "item_ids": []})

    monkeypatch.setattr(llm, "_provider_request", provider)
    assert llm.llm_verify(_request([DURATION]), "O curso tem 85 horas.") == ReplyReview(True, False)


def test_conferencia_sem_divergencia_mantem_o_parecer(monkeypatch):
    _review_provider(monkeypatch, [json.dumps({"supported": True, "asks_goal": True}),
                                   json.dumps({"conflict": False, "item_ids": []})])
    req = _request([DURATION])
    assert llm.llm_verify(req, "O curso tem 85 horas.") == ReplyReview(True, True)
    assert req._conflict_ids == []


@pytest.mark.parametrize("answer", [None, "nada", json.dumps({"conflict": "sim", "item_ids": []})])
def test_conferencia_indisponivel_ou_invalida_falha_fechada(monkeypatch, answer):
    _review_provider(monkeypatch, [json.dumps({"supported": True, "asks_goal": False}), answer])
    assert llm.llm_verify(_request([DURATION]), "O curso tem 85 horas.") is None


@pytest.mark.parametrize("answer", [None, "nada", json.dumps({"items": "984"}), json.dumps({"ids": []}),
                                    json.dumps({"items": []}), json.dumps({"items": [{"id": "916", "on_topic": True}]}),
                                    json.dumps({"items": [{"id": "984", "on_topic": "sim"}]})])
def test_classificacao_de_assunto_indisponivel_ou_invalida_falha_fechada(monkeypatch, answer):
    _review_provider(monkeypatch, [json.dumps({"supported": True, "asks_goal": False}), json.dumps({"conflict": False, "item_ids": []}), answer])
    req = _request([DURATION])
    req._cited_items = [req.knowledge[0]]
    assert llm.llm_verify(req, "O curso tem 85 horas.") is None


def test_sem_itens_nao_ha_conferencia(monkeypatch):
    calls = _review_provider(monkeypatch, [json.dumps({"supported": True, "asks_goal": False})])
    assert llm.llm_verify(_request([]), "Olá.") == ReplyReview(True, False)
    assert len(calls) == 1


def test_conflito_nomeado_tira_tambem_as_citacoes_de_apoio():
    gen = lambda _r: GeneratedTurn(response_text="Tem 85 horas e leva 12 meses.",
                                   cited_item_ids=["104", "984"], knowledge_conflict=["984", "916"])
    body = _body(reason(_request([DURATION, MONTHS, OTHER_MONTHS]), gen, _ok))
    assert [c["use"] for c in body["knowledge_citations"]] == ["conflict", "conflict"]


def test_conferencia_roda_mesmo_apos_reprovacao_geral(monkeypatch):
    _review_provider(monkeypatch, [json.dumps({"supported": False, "asks_goal": False}),
                                   json.dumps({"conflict": True, "item_ids": ["984", "916"]})])
    req = _request([MONTHS, OTHER_MONTHS])
    assert llm.llm_verify(req, "Leva 12 meses.") == ReplyReview(False, False)
    assert req._conflict_ids == ["984", "916"]


def test_reprovacao_geral_se_mantem_com_conferencia_indisponivel(monkeypatch):
    _review_provider(monkeypatch, [json.dumps({"supported": False, "asks_goal": True}), None])
    assert llm.llm_verify(_request([DURATION]), "Leva 12 meses.") == ReplyReview(False, True)


def test_item_citado_passa_pela_trava_sem_playbook(monkeypatch):
    calls = _review_provider(monkeypatch, [json.dumps({"supported": True, "asks_goal": False}),
                                           json.dumps({"conflict": False, "item_ids": []}), json.dumps({"items": [{"id": "104", "on_topic": True}, {"id": "984", "on_topic": True}]})])
    online = {**DURATION, "answer": "O curso é online."}
    req = ReasonRequest(correlation_token=str(uuid4()), message="é online?", stage="qualificacao",
                        knowledge=[online])
    req._cited_items = [req.knowledge[0]]
    assert llm.llm_verify(req, "O curso é online.") == ReplyReview(True, False)
    assert len(calls) == 3  # parecer semântico, divergência e assunto continuam rodando
    # Sem item citado, a trava sem playbook segue reprovando sem chamar o modelo.
    calls.clear()
    req._cited_items = []
    assert llm.llm_verify(req, "O curso é online.") == ReplyReview(False, False)
    assert calls == []


def test_item_citado_fora_do_assunto_reprova_a_fala(monkeypatch):
    calls = _review_provider(monkeypatch, [json.dumps({"supported": True, "asks_goal": False}),
                                           json.dumps({"conflict": False, "item_ids": []}), json.dumps({"items": [{"id": i, "on_topic": False} for i in ("984", 916)]})])
    req = _request([DURATION, MONTHS])
    req._cited_items = [req.knowledge[1]]
    assert llm.llm_verify(req, "O certificado sai depois dos 6 a 8 meses do curso.") == ReplyReview(False, False)
    assert req._conflict_ids == []  # fora do assunto não é conflito: não vira citação
    assert req._off_topic_ids == ["984"]  # 916 não foi citado: não vale
    # A classificação de assunto vê só os itens citados, a pergunta e o playbook; não o draft.
    data = json.loads(calls[2][1]["content"])
    assert [i["id"] for i in data["items"]] == ["984"] and data["customer_message"] == req.message
    assert set(data) == {"playbook", "customer_message", "items"}


def test_fora_do_assunto_sem_item_citado_nao_reprova(monkeypatch):
    calls = _review_provider(monkeypatch, [json.dumps({"supported": True, "asks_goal": False}), json.dumps({"conflict": False, "item_ids": []})])
    assert llm.llm_verify(_request([DURATION]), "Olá! Como posso ajudar?") == ReplyReview(True, False)
    assert len(calls) == 2  # sem item citado, nem consulta o assunto


def test_item_ja_apontado_fora_do_assunto_reprova_sem_nova_consulta(monkeypatch):
    calls = _review_provider(monkeypatch, [])
    req = _request([DURATION, MONTHS])
    req._cited_items = [req.knowledge[1]]
    req._off_topic_ids = ["984"]
    assert llm.llm_verify(req, "O certificado sai depois dos 6 a 8 meses.") == ReplyReview(False, False)
    assert calls == []


def test_segunda_tentativa_com_o_mesmo_item_fora_do_assunto_cai_no_texto_neutro(monkeypatch):
    answers = [json.dumps({"supported": True, "asks_goal": False}),
               json.dumps({"conflict": False, "item_ids": []}), json.dumps({"items": [{"id": "984", "on_topic": False}]})]
    calls = _review_provider(monkeypatch, answers)
    gen = lambda _r: GeneratedTurn(response_text="O certificado sai depois dos 6 a 8 meses.", cited_item_ids=["984"])
    body = _body(reason(_request([DURATION, MONTHS]), gen, llm.llm_verify))
    assert body["response_text"] == "Preciso confirmar esse detalhe com a equipe."
    assert body["knowledge_citations"] == []
    assert len(calls) == 3  # a segunda tentativa nem consulta o modelo
