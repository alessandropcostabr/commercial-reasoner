"""Conduct of the v1 conversation: a good draft must survive, and a bad one still must not.

Extractor, generator and reviewer are deterministic doubles; the prompts are checked by the rule they carry.
Fictional data only.
"""
import json

import pytest
from test_product_qualification import full, payload

from commercial_reasoner.memory import canonical_from_mapping, check_response
from commercial_reasoner.service import llm
from commercial_reasoner.service.contract import ReasonRequest, serialize
from commercial_reasoner.service.product_qualification import QualificationUpdate, TurnProposal, decide, project, qualification_question
from commercial_reasoner.service.qualification import asks_goal_question, requests_human
from commercial_reasoner.service.reasoning import GeneratedTurn, ReplyReview, _notice_topic, reason

NO_SAFE_INFO = "Não tenho informação segura para responder a esse ponto agora."
REV = "2026-12-13T12:00:00.000000Z"
ITEMS = [{"id": "9001", "revision": REV, "question": "Onde posso trabalhar?", "answer": "Em oficinas e lojas."},
         {"id": "9002", "revision": REV, "question": "Há garantia de emprego?", "answer": "Não há."}]


def _turn(data, kind, drafts, verify=lambda *_: ReplyReview(True, False)):
    """One turn with a list of drafts (one per attempt). Returns the envelope and what the reviewer saw."""
    seen, queue = [], list(drafts)

    def extract(req):
        req._qualification_proposal = TurnProposal(changes=[], clear=[], kind=kind, age_rule=False)
        return []

    def review(req, draft):
        seen.append(draft)
        return verify(req, draft)

    env = reason(ReasonRequest.model_validate(data), lambda _r: GeneratedTurn(**queue.pop(0)), review, extract)
    return json.loads(serialize(env)), seen, len(drafts) - len(queue)


def _declares(message="Gosto de carros e quero trabalhar em oficina"):
    data = payload(message)
    data["knowledge"] = ITEMS
    data["qualification"].update(asked=[], focus=None)
    return data


# --- A question in the draft leaves alone ----------------------------------------------------------------

def test_the_question_leaves_and_the_rest_of_the_draft_is_reviewed_and_sent():
    out, seen, used = _turn(full("Quanto dura?", intent="research"), "factual", [
        {"response_text": "Dura 16 semanas. Quer saber mais alguma coisa?"}])
    assert out["response_text"] == "Dura 16 semanas." and seen == ["Dura 16 semanas."] and used == 1


def test_a_draft_that_is_only_a_question_is_tried_again():
    out, _, used = _turn(full("Quanto dura?", intent="research"), "factual", [
        {"response_text": "Posso ajudar em algo mais?"}, {"response_text": "Dura 16 semanas."}])
    assert out["response_text"] == "Dura 16 semanas." and used == 2


def test_the_only_question_of_an_ask_turn_is_the_catalog_one():
    out, seen, _ = _turn(_declares(), "discovery", [{"response_text": "Que legal! Você já trabalhou em oficina?"}])
    assert out["qualification_update"]["action"] == "ask"
    assert out["response_text"].count("?") == 1 and out["response_text"].startswith("Que legal! ")
    assert seen == ["Que legal!"]  # the reviewer judges all that the model wrote; the catalog question is fixed


# --- Diverging items when the customer asked nothing -----------------------------------------------------

def test_a_conflict_with_nothing_asked_drops_the_draft_and_keeps_the_step():
    conflict = {"response_text": "Você sai empregado.", "knowledge_conflict": ["9001", "9002"]}
    out, _, used = _turn(_declares(), "discovery", [conflict, conflict])
    assert used == 2 and "empregado" not in out["response_text"] and "informação" not in out["response_text"]
    assert out["qualification_update"]["action"] == "ask" and out["pending"] is None
    assert [c["use"] for c in out["knowledge_citations"]] == ["conflict", "conflict"]  # still auditable


def test_the_second_draft_without_the_conflict_is_sent():
    out, _, _ = _turn(_declares(), "discovery", [
        {"response_text": "Você sai empregado.", "knowledge_conflict": ["9001", "9002"]},
        {"response_text": "Que legal gostar de carros!"}])
    assert out["response_text"].startswith("Que legal gostar de carros!")


def test_a_conflict_found_by_the_reviewer_with_nothing_asked_is_not_a_pending():
    def verify(req, draft):
        req._conflict_ids = ["9001"]
        return ReplyReview(False, False)

    out, _, _ = _turn(_declares(), "discovery", [{"response_text": "Você sai empregado."}] * 2, verify)
    assert out["pending"] is None and "empregado" not in out["response_text"]


@pytest.mark.parametrize("message,kind", [
    ("Consigo trabalho depois?", "factual"), ("Quero saber se consigo trabalho depois", "factual"),
    ("Oi. Consigo trabalho depois?", "discovery"),
])
def test_a_conflict_on_an_asked_point_still_holds_with_the_pending(message, kind):
    out, _, _ = _turn(_declares(message), kind, [
        {"response_text": "Sai empregado.", "knowledge_conflict": ["9001", "9002"]}] * 2)
    assert out["qualification_update"]["action"] == "hold" and out["pending"]["reason"] == "knowledge_conflict"
    assert "empregado" not in out["response_text"]


def test_the_notice_never_echoes_a_whole_message_the_generator_did_not_name():
    out, _, _ = _turn(_declares("Ela ama carros e quer trabalhar em oficina"), "factual", [
        {"response_text": "Sai empregado.", "knowledge_conflict": ["9001", "9002"]}] * 2)
    assert out["response_text"] == NO_SAFE_INFO
    assert out["pending"]["reason"] == "knowledge_conflict"


@pytest.mark.parametrize("message,topic,echoed", [
    ("tem certificado?", "tem certificado", None), ("é presencial?", "é presencial", None),
    ("e o estágio?", "e o estágio", None), ("quanto tempo dura?", "quanto tempo dura", "quanto tempo dura"),
    ("tem certificado?", "certificado", "certificado"),
])
def test_the_notice_only_echoes_a_topic_that_fits_after_sobre(message, topic, echoed):
    assert _notice_topic(topic, ReasonRequest.model_validate(payload(message))) == echoed


# --- Listening: a request for a person, and money written without "R$" -------------------------------------

@pytest.mark.parametrize("message,human", [
    ("quero um atendente", True), ("Quero uma atendente, por favor", True), ("preciso de um consultor", True),
    ("me passa pra uma pessoa", True), ("me transfere para a secretaria", True), ("pode me passar para alguém?", True),
    ("não quero um atendente agora", False), ("não me passa para ninguém", False), ("quero ser atendente", False),
    ("quero um atendente de clínica como carreira", False), ("me passa para a turma de sábado", False),
    ("me passa os horários", False), ("preciso de uma pessoa para cuidar do meu cachorro", False),
])
def test_a_request_for_a_person_in_everyday_words(message, human):
    assert requests_human(message) is human


@pytest.mark.parametrize("text,decision", [
    ("À vista, 1000 reais.", "allow"), ("Fica R$ 1.000,00 reais à vista.", "allow"), ("No cartão, 10x de 100 reais.", "allow"),
    ("À vista, 500 reais.", "block"), ("À vista, **500** reais.", "block"), ("No cartão, 12x de 100 reais.", "block"),
    ("Fica por 2 mil reais.", "block"), ("São animais reais, em clínica real.", "allow"),
    ("São 34 aulas com casos reais.", "allow"),
    ("O curso é 100% presencial, com prática em clínica real.", "allow"), ("São aulas **100%** práticas.", "allow"),
    ("Desconto de 100% presencial.", "block"), ("O curso é 100% presencial, com 10% de desconto.", "block"),
    ("O curso é 100% presencial e custa R$ 500.", "block"), ("É 100% gratuito.", "block"),
    ("Emprego 100% garantido.", "block"), ("São 90% presenciais.", "block"),
])
def test_the_gate_reads_an_amount_in_reais(text, decision):
    canonical = canonical_from_mapping({"prices": [{"modality": "upfront", "value": 1000}, {"modality": "card_installment", "value": 100},
                                                   {"modality": "card_total", "value": 1000}], "other_numbers": []})
    assert check_response(text, canonical).decision == decision


# --- What the prompts must say ----------------------------------------------------------------------------

def _prompts(action, monkeypatch, message="Quanto dura?"):
    data = payload(message)
    data["knowledge"] = ITEMS
    req = ReasonRequest.model_validate(data)
    plan = decide(req.qualification, project(req.qualification))
    req._qualification_plan = QualificationUpdate(**{**plan.model_dump(), "action": action, "target": "goal" if action == "ask" else None})
    req._cited_items, sent = list(req.knowledge), []

    async def provider(_req, messages, **_kwargs):
        sent.append(messages[0]["content"])
        return None

    monkeypatch.setattr(llm, "_provider_request", provider)
    llm.llm_verify(req, "Dura 16 semanas.")
    return llm.build_messages(req)[0]["content"], sent[0]


@pytest.mark.parametrize("action", ["ask", "answer", "offer", "pause", "hold"])
def test_every_v1_action_has_its_own_conduct_and_no_pressure(action, monkeypatch):
    generator, _ = _prompts(action, monkeypatch)
    assert "COMO CONVERSAR" in generator and llm._ACTION_CONDUCT[action] in generator
    assert "Nunca use urgência, escassez" in generator
    assert sum(text in generator for text in llm._ACTION_CONDUCT.values()) == 1


def test_the_reviewer_tells_courtesy_from_a_claim_and_reads_question_and_answer_together(monkeypatch):
    _, reviewer = _prompts("answer", monkeypatch)
    for rule in ("é cortesia, não convite", "Julgue cada afirmação", "Leia question e answer juntas",
                 "ampliar, garantir ou trocar o sentido não tem", "Convite é propor matrícula",
                 "o pronome ele ou ela ou o parentesco", "Reprove pressão para decidir logo"):
        assert rule in reviewer


def test_the_legacy_path_has_no_v1_conduct():
    data = {k: v for k, v in payload("Quanto dura?").items() if k != "qualification"}
    assert "COMO CONVERSAR" not in llm.build_messages(ReasonRequest.model_validate(data))[0]["content"]


def test_postponing_the_decision_is_not_advancing():
    for text in (llm._QUALIFICATION_EXTRACTION, llm._QUALIFICATION_PROOF):
        assert "adia a decisão" in text and "advance, que quer avançar agora" in text


@pytest.mark.parametrize("beneficiary", ["self", "other"])
def test_the_catalog_goal_question_is_recognized_as_one(beneficiary):
    assert asks_goal_question(qualification_question("goal", beneficiary))
