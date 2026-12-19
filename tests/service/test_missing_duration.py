"""Pergunta sem fonte, revisão inconclusiva e resposta verificada são decisões distintas."""
import logging
from uuid import uuid4

import pytest

from commercial_reasoner.service.contract import CommitmentCategory, Outcome, ReasonRequest
from commercial_reasoner.service.reasoning import GeneratedTurn, ReplyReview, reason

QUESTION = "Quanto tempo de duração tem o curso?"
ITEM = {"id": "9001", "revision": "2026-12-01T12:00:00.000000Z",
        "question": "Qual a duração do curso?", "answer": "O curso dura 16 semanas."}
REJECTED = ReplyReview(False, False)


def _request(**changes):
    fields = dict(message=QUESTION, playbook="Há aula de quarta à noite e de sábado de manhã.",
                  commercial_state={"interest": {"course": "Curso fictício"}, "facts": []},
                  knowledge=[])
    fields.update(changes)
    return ReasonRequest(correlation_token=str(uuid4()), stage="qualificacao", **fields)


def _draft(_req):
    return GeneratedTurn(response_text="Inclui um brinde.", pending_topic="a duração")


@pytest.mark.parametrize("topic", ["a duração", None, "garantia vitalícia"])
def test_recupera_so_o_assunto_da_pergunta_apos_dois_vetos(topic, caplog):
    caplog.set_level(logging.INFO, logger="uvicorn.error.commercial_reasoner")
    reviews = []

    def generate(req):
        return GeneratedTurn(response_text="Inclui um brinde.", pending_topic=topic,
                             cited_item_ids=["9001"], rapport={"nao_verificado": True})

    def reject(req, text):
        reviews.append(text)
        return REJECTED

    out = reason(_request(), generate, reject)
    assert reviews == ["Inclui um brinde."] * 2
    assert out.pending == {"topic": QUESTION.rstrip("?"), "reason": "missing_source"}
    assert out.response_text == "Ainda não tenho a duração confirmada para este curso."
    assert out.outcome is Outcome.CONTINUE and out.commitment_category is CommitmentCategory.OUTRO
    assert out.knowledge_citations == [] and out.rapport is None
    assert "decision=missing_course_duration" in caplog.text
    assert "brinde" not in caplog.text and QUESTION not in caplog.text


@pytest.mark.parametrize("items", [[], [{**ITEM, "question": "Onde?", "answer": "No centro."}]])
def test_topico_isolado_nao_promete_contato_nem_exige_revisao(items):
    def generate(_req):
        return GeneratedTurn(response_text="", pending_topic="a duração", cited_item_ids=["9001"])

    out = reason(_request(knowledge=items), generate, lambda *_: pytest.fail("Não há afirmação a revisar"))
    assert out.pending == {"topic": QUESTION.rstrip("?"), "reason": "missing_source"}
    assert out.knowledge_citations == []
    assert "duração" in out.response_text and "equipe" not in out.response_text


@pytest.mark.parametrize("changes", [{"knowledge": [ITEM]}, {"playbook": "O curso tem 24 aulas."}])
def test_topico_isolado_nao_basta_quando_ha_indicio_na_fonte(changes):
    out = reason(_request(**changes), lambda _: GeneratedTurn(response_text="", pending_topic="a duração"))
    assert out.pending is None and out.knowledge_citations == []
    assert out.commitment_category is CommitmentCategory.OUTRO and out.outcome is Outcome.CONTINUE
    assert "equipe" not in out.response_text


@pytest.mark.parametrize("question", ["Qual a duração do curso?", "O curso dura quanto tempo?",
                                      "Quanto tempo dura esse curso"])
def test_horario_da_aula_endereco_e_preco_nao_informam_duracao(question):
    req = _request(message=question, playbook=(
        "Turma 12. Aulas de quarta das 19h às 21h30. Sábado, 9h. Rua Exemplo, 345. R$ 780,00."
    ))
    out = reason(req, _draft, lambda *_: REJECTED)
    assert out.pending == {"topic": question.rstrip("?"), "reason": "missing_source"}


@pytest.mark.parametrize("changes", [
    {"playbook": "O curso dura 16 semanas."},
    {"playbook": "O programa é semestral."},
    {"playbook": "São quatro meses."},
    {"playbook": "De janeiro a abril."},
    {"playbook": "De 20/02 a 15/06."},
    {"playbook": "São 32 aulas de sábado."},
    {"playbook": "São doze aulas de sábado."},
    {"playbook": "Das 9h às 11h. Curso de 24h."},
    {"playbook": "O curso tem 16semanas."},
    {"playbook": "Formação de 8 sábados."},
    {"playbook": "São 16 sem."},
    {"knowledge": [ITEM]},
    {"message": "Qual turma combina comigo agora?"},
    {"message": "Ainda não escolhi nenhuma turma. Quais são as opções?"},
    {"message": "Quanto tempo dura o acesso ao curso?"},
    {"message": "Qual a duração do curso e qual o valor?"},
])
def test_vetos_nao_provam_falta_de_fonte(changes):
    out = reason(_request(**changes), _draft, lambda *_: REJECTED)
    assert out.pending is None and out.knowledge_citations == []
    assert out.outcome is Outcome.CONTINUE and out.commitment_category is CommitmentCategory.OUTRO
    assert "equipe" not in out.response_text and "brinde" not in out.response_text


@pytest.mark.parametrize("results", [[None], [REJECTED, None]])
def test_revisor_indisponivel_mesmo_sem_fonte_nao_cria_pendencia(results):
    reviews = iter(results)
    out = reason(_request(), _draft, lambda *_: next(reviews))
    assert out.pending is None and out.commitment_category is CommitmentCategory.OUTRO
    assert "equipe" not in out.response_text


def test_legado_sem_consulta_a_base_preserva_revisao():
    out = reason(_request(knowledge=None), _draft, lambda *_: REJECTED)
    assert out.pending is None and out.response_text == "Preciso confirmar esse detalhe com a equipe."


def test_repetir_sondagem_depois_reprovar_nao_sao_dois_vetos():
    req = _request(rapport={"goal_question_asked": True})
    drafts = iter(["Qual é o seu objetivo com o curso?", "Inclui um brinde."])
    verdicts = iter([ReplyReview(True, True), REJECTED])
    out = reason(req, lambda _: GeneratedTurn(response_text=next(drafts)), lambda *_: next(verdicts))
    assert out.pending is None and out.commitment_category is CommitmentCategory.OUTRO


def test_bloqueio_financeiro_tem_prioridade_sobre_pendencia():
    out = reason(_request(), lambda _: GeneratedTurn(response_text="Custa R$ 123.", pending_topic="duração"),
                 lambda *_: pytest.fail("A trava financeira deveria agir antes da revisão"))
    assert out.outcome is Outcome.ESCALATE and out.pending is None
    assert "123" not in out.response_text


def test_duracao_com_fonte_aprovada_preserva_citacao():
    def generate(_req):
        return GeneratedTurn(response_text=ITEM["answer"], cited_item_ids=[ITEM["id"]])

    out = reason(_request(knowledge=[ITEM]), generate, lambda *_: ReplyReview(True, False))
    assert out.response_text == ITEM["answer"] and out.pending is None
    assert out.knowledge_citations == [{"id": "9001", "revision": ITEM["revision"], "use": "support"}]


@pytest.mark.parametrize("available", [True, False])
def test_fala_parcial_aprovada_nao_promete_contato_ou_mantem_citacao_sem_uso(available):
    def generate(_req):
        return GeneratedTurn(response_text="Há aula no sábado.", pending_topic="a duração",
                             cited_item_ids=[ITEM["id"]])

    reviewed = []

    def approve(_req, draft):
        reviewed.append(draft)
        return ReplyReview(True, False)

    out = reason(_request(knowledge=[ITEM] if available else []), generate, approve)
    assert reviewed == ["Há aula no sábado."]
    assert out.knowledge_citations == []
    assert out.pending == (None if available else {"reason": "missing_source", "topic": QUESTION.rstrip("?")})
    assert "equipe" not in out.response_text and "sábado" not in out.response_text
    assert out.commitment_category is CommitmentCategory.OUTRO


def test_conflito_de_duracao_preserva_o_motivo_e_a_referencia():
    def generate(_req):
        return GeneratedTurn(response_text=ITEM["answer"], knowledge_conflict=[ITEM["id"]])

    out = reason(_request(knowledge=[ITEM], playbook="Curso de dez semanas."), generate)
    assert out.pending["reason"] == "knowledge_conflict"
    assert out.knowledge_citations == [{"id": ITEM["id"], "revision": ITEM["revision"], "use": "conflict"}]
    assert "16" not in out.response_text
