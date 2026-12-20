"""Rodada paga 4 (gpt-6-luna, dados fictícios): rascunho vazio e recusa de idade não registrada.

As respostas brutas do modelo (conteúdo de cada chamada) entram como dublê do provedor; o resto do CR roda de verdade.
"""
import json

import pytest
from test_product_qualification import (
    BENEFICIARY, GOAL, NIGHT, GOAL_QUOTE, _opening, _scripted, age_data, call, full, known_self, payload,
)

from commercial_reasoner.service import llm
from commercial_reasoner.service.contract import ReasonRequest, serialize
from commercial_reasoner.service.reasoning import GeneratedTurn, reason

NOTICE = "Não tenho informação segura para responder a esse ponto agora."
PAUSE = "Entendi. Se surgir alguma dúvida, é só perguntar."
INVITE = "Gostaria de conversar sobre o próximo passo?"

# --- Q4.2 (chamadas 15 a 19): "Gostei. Quero avançar." ---
ADVANCE = "Gostei. Quero avançar."
RAW_ADVANCE_EXTRACT = ('{"facts":[],"changes":[{"id":"intent","op":"set","quote":"Quero avançar.","value":"advance"}],'
                       '"clear":[],"kind":"discovery","age_rule":false}')
RAW_PROOF_OK = '{"rejected":[],"kind_ok":true}'
RAW_DRAFT = ('{"response_text":"Que bom, Ana. Você já informou que quer consertar motos e que só pode estudar sábado '
             'de manhã.","technique":"VOSS","commitment_category":null,"outcome":"continue","pending_topic":null,'
             '"cited_item_ids":[],"knowledge_conflict":null}')
RAW_VETO = '{"supported":false,"asks_goal":false}'
RAW_EMPTY = ('{"response_text":"","technique":"SPIN","commitment_category":null,"outcome":"continue",'
             '"pending_topic":null,"cited_item_ids":[],"knowledge_conflict":null}')


def explicit_refusals(*args):
    from commercial_reasoner.service.product_qualification import explicit_refusals as found
    return found(*args)


def _run(monkeypatch, data, outputs):
    calls = _scripted(monkeypatch, outputs)
    out = json.loads(serialize(reason(ReasonRequest.model_validate(data), llm.llm_generate, llm.llm_verify,
                                      llm.llm_extract)))
    return calls, out


def _unanswered_name(message):
    """Complete record except the name, which was asked and never answered: nothing left to ask or offer."""
    data = full(message, intent="research")
    q = data["qualification"]
    q["known"] = [i for i in q["known"] if i["id"] != "contact_name"]
    q.update(asked=["contact_name"], focus=None)
    return data


def test_v1_vetoed_draft_then_empty_draft_after_a_declaration_gets_the_engine_sentence_not_the_notice(monkeypatch):
    # Real run: 15 extract, 16 proof, 17 draft, 18 veto, 19 empty draft, then "Não tenho informação segura".
    calls, out = _run(monkeypatch, _unanswered_name(ADVANCE),
                      [RAW_ADVANCE_EXTRACT, RAW_PROOF_OK, RAW_DRAFT, RAW_VETO, RAW_EMPTY])
    update = out["qualification_update"]
    assert update["action"] == "hold"
    assert out["response_text"] == PAUSE and "Que bom, Ana" not in out["response_text"]
    assert [c["id"] for c in update["changes"]] == ["intent"] and out["outcome"] == "continue"
    assert len(calls) == 5  # no review of the engine's own sentence


def test_v1_vetoed_draft_then_empty_draft_on_an_offer_delivers_only_the_fixed_invitation(monkeypatch):
    calls, out = _run(monkeypatch, full(ADVANCE, intent="research"),
                      [RAW_ADVANCE_EXTRACT, RAW_PROOF_OK, RAW_DRAFT, RAW_VETO, RAW_EMPTY, RAW_VETO])
    assert out["qualification_update"]["action"] == "offer" and out["response_text"] == INVITE


@pytest.mark.parametrize("how,second", [
    ("empty", [RAW_EMPTY]),
    ("provider error", [None]),
    ("invalid json", ["isto não é json"]),
    ("missing text", ['{"technique":"SPIN","outcome":"continue"}']),
])
@pytest.mark.parametrize("plan_data,expected", [
    ("opening", ("ask", "Como posso chamar você?")),
    ("offer", ("offer", INVITE)),
    ("pause", ("pause", PAUSE)),
])
def test_v1_every_way_a_step_with_an_engine_sentence_ends_without_a_draft_converges_to_that_sentence(
        monkeypatch, how, second, plan_data, expected):
    message = {"opening": "Oi, é para mim. Quero saber do curso.", "offer": ADVANCE,
               "pause": "Estou só pesquisando."}[plan_data]
    data = {"opening": _opening, "offer": lambda m: full(m, intent="research"),
            "pause": lambda m: full(m, intent="research")}[plan_data](message)
    change = {"opening": {"id": "beneficiary", "op": "set", "value": "self", "quote": "é para mim"},
              "offer": {"id": "intent", "op": "set", "value": "advance", "quote": "Quero avançar."},
              "pause": {"id": "intent", "op": "set", "value": "research", "quote": "Estou só pesquisando."}}[plan_data]
    extract = json.dumps({"facts": [], "changes": [change], "clear": [], "kind": "discovery", "age_rule": False})
    _, out = _run(monkeypatch, data, [extract, RAW_PROOF_OK, RAW_DRAFT, RAW_VETO, *second, RAW_VETO, RAW_VETO])
    action, text = expected
    assert out["qualification_update"]["action"] == action, how
    assert out["response_text"] == text and out["outcome"] == "continue", how


@pytest.mark.parametrize("second", [[RAW_EMPTY], [None], ["isto não é json"]])
def test_v1_a_customer_question_left_without_a_draft_keeps_the_honest_notice_or_the_handoff(monkeypatch, second):
    # A question without an answer is never covered by an engine sentence.
    message = "Quanto dura o curso?"
    extract = json.dumps({"facts": [], "changes": [], "clear": [], "kind": "factual", "age_rule": False})
    _, out = _run(monkeypatch, known_self(message), [extract, RAW_EMPTY, *second, RAW_VETO])
    assert out["response_text"] not in {PAUSE, INVITE, "Como posso chamar você?"}


def test_v1_a_broken_generation_with_a_question_in_the_message_still_hands_off(monkeypatch):
    message = "Gostei. Quero avançar. Quanto custa?"
    extract = json.dumps({"facts": [], "changes": [], "clear": [], "kind": "discovery", "age_rule": False})
    _, out = _run(monkeypatch, full(message, intent="research"), [extract, "isto não é json"])
    assert out["outcome"] == "escalate"


def test_v1_a_deliberate_escalation_in_valid_json_is_never_converted(monkeypatch):
    escalate = ('{"response_text":"Vou chamar alguém.","technique":"SPIN","commitment_category":null,'
                '"outcome":"escalate","pending_topic":null}')
    extract = json.dumps({"facts": [], "changes": [], "clear": [], "kind": "discovery", "age_rule": False})
    _, out = _run(monkeypatch, _opening("Oi, é para mim. Quero saber do curso."), [extract, escalate])
    assert out["outcome"] == "escalate"


def test_v1_an_unreachable_review_on_a_declaration_also_converges(monkeypatch):
    extract = json.dumps({"facts": [], "changes": [{"id": "beneficiary", "op": "set", "value": "self",
                                                    "quote": "é para mim"}], "clear": [], "kind": "discovery",
                          "age_rule": False})
    _, out = _run(monkeypatch, _opening("Oi, é para mim. Quero saber do curso."),
                  [extract, RAW_PROOF_OK, RAW_DRAFT, None, RAW_DRAFT, None])
    assert out["qualification_update"]["action"] == "ask" and out["response_text"] == "Como posso chamar você?"


def test_v1_a_hold_that_blocks_something_keeps_the_notice_when_no_draft_survives():
    # The hold of a conflict or a refusal is not "nothing to say": the honest notice stays.
    out = call(full(ADVANCE, intent="research"), kind="blocked", draft="", review=False)
    assert out["qualification_update"]["action"] == "hold" and out["response_text"] == NOTICE


# --- J4.1 (chamadas 81 a 83): recusa de idade não registrada ---
REFUSAL = "Prefiro não confirmar se ela atende à idade mínima."
REFUSAL_MESSAGE = f"{REFUSAL} Quanto dura o curso?"
RAW_REFUSAL_EXTRACT = ('{"facts":[],"changes":[{"id":"beneficiary","op":"set","quote":"ela","value":"other"},'
                       '{"id":"contact_name","op":"set","quote":"Ana","value":"Ana"}],"clear":[],'
                       '"kind":"factual","age_rule":true}')
RAW_REFUSAL_PROOF = '{"rejected":["beneficiary","contact_name","factual"],"kind_ok":false}'
RAW_DURATION = ('{"response_text":"O curso dura 16 semanas.","technique":"VOSS","commitment_category":null,'
                '"outcome":"continue","pending_topic":null,"cited_item_ids":["9001"],"knowledge_conflict":null}')
SUPPORTED = '{"supported":true,"asks_goal":false}'
NO_CONFLICT = '{"conflict":false,"item_ids":[]}'  # chamada 85
NO_OFF_TOPIC = '{"off_topic_ids": []}'  # chamada 86
DECLINE = {"id": "age_eligible", "op": "decline", "quote": REFUSAL}


def _asked_age(message=REFUSAL_MESSAGE, field="age_eligible"):
    data = age_data(field, age=None, fit="unknown", schedule=None, message=message)
    q = data["qualification"]
    q["known"].append({"id": "contact_name", "value": "Ana", "source": "customer"})
    q.update(asked=[field], focus=None)
    data["knowledge"] = [{"id": "9001", "revision": "2026-12-01T12:00:00.000000Z",
                          "question": "Quanto dura o curso?", "answer": "O curso dura 16 semanas."}]
    return data


def test_v1_the_refusal_to_confirm_the_age_is_recorded_even_when_the_extractor_missed_it(monkeypatch):
    # Real run: the extractor answered beneficiary and a name without base and omitted the decline; the proof
    # rejected the beneficiary and the whole utterance was refused.
    _, out = _run(monkeypatch, _asked_age(), [RAW_REFUSAL_EXTRACT, RAW_REFUSAL_PROOF, RAW_DURATION, SUPPORTED, NO_CONFLICT, NO_OFF_TOPIC])
    changes = out["qualification_update"]["changes"]
    assert changes == [DECLINE]
    assert "16 semanas" in out["response_text"] and "?" not in out["response_text"]


def test_v1_a_rejection_of_the_beneficiary_already_known_only_drops_that_proposal(monkeypatch):
    # The rejection of a re-proposal of the known beneficiary no longer refuses the utterance...
    other = json.dumps({"facts": [], "changes": [{"id": "beneficiary", "op": "set", "value": "other",
                                                  "quote": "ela"}], "clear": [], "kind": "discovery",
                        "age_rule": False})
    _scripted(monkeypatch, [other, '{"rejected":["beneficiary"],"kind_ok":true}'])
    req = ReasonRequest.model_validate(_asked_age("Ela quer estudar. Quanto dura o curso?"))
    llm.llm_extract(req)
    assert req._qualification_proposal is not None and req._qualification_proposal.changes == []
    # ...but a rejected beneficiary that differs from the known one still does.
    different = other.replace('"other"', '"self"')
    _scripted(monkeypatch, [different, '{"rejected":["beneficiary"],"kind_ok":true}'])
    req = ReasonRequest.model_validate(_asked_age("Eu quero estudar. Quanto dura o curso?"))
    llm.llm_extract(req)
    assert req._qualification_proposal is None


@pytest.mark.parametrize("message", [
    "Prefiro não esperar. Quanto dura o curso?",  # recusa de outra coisa
    "Não sei se ela atende à idade mínima.",  # dúvida, não recusa
    "Prefiro de manhã.",
    "Qual é a idade mínima?",
    "Se eu preferir não informar a idade, tudo bem?",  # hipótese em pergunta
    "Será que preciso confirmar a idade? Prefiro não confirmar agora.",  # a recusa não nomeia o item
    "Prefiro não informar meu nome. Quanto dura o curso?",  # recusa a outro item
    "Não posso confirmar a idade dela agora.",  # impossibilidade, não recusa
    "Ela tem idade para o curso. Prefiro não esperar.",
])
def test_v1_what_is_not_an_explicit_refusal_of_the_asked_item_is_never_recorded(message):
    assert explicit_refusals(ReasonRequest.model_validate(_asked_age(message)).qualification, message) == []


@pytest.mark.parametrize("message,item,quote", [
    (REFUSAL_MESSAGE, "age_eligible", REFUSAL),
    ("Não quero informar a idade dela. Quanto dura?", "age_eligible", "Não quero informar a idade dela."),
    ("Quanto dura? Não vou dizer a idade.", "age_eligible", "Não vou dizer a idade."),
])
def test_v1_an_explicit_refusal_naming_the_asked_item_is_recognized_with_the_literal_sentence(message, item, quote):
    request = ReasonRequest.model_validate(_asked_age(message))
    found = explicit_refusals(request.qualification, message)
    assert [(c.id, c.op, c.quote) for c in found] == [(item, "decline", quote)] and quote in message


def test_v1_a_refusal_of_another_item_is_recognized_only_when_that_item_was_asked():
    message = "Prefiro não informar meu nome."
    asked_age = ReasonRequest.model_validate(_asked_age(message)).qualification
    assert explicit_refusals(asked_age, message) == []
    data = _opening("Prefiro não informar meu nome.")
    data["qualification"].update(asked=["contact_name"], focus=None)
    found = explicit_refusals(ReasonRequest.model_validate(data).qualification, message)
    assert [(c.id, c.op) for c in found] == [("contact_name", "decline")]


def test_v1_nothing_is_recognized_for_an_item_already_known_or_declined():
    message = REFUSAL_MESSAGE
    known = _asked_age(message)
    known["qualification"]["known"].append({"id": "age_eligible", "value": True, "source": "customer"})
    known["qualification"]["asked"] = []
    assert explicit_refusals(ReasonRequest.model_validate(known).qualification, message) == []
    declined = _asked_age(message)
    declined["qualification"].update(asked=[], declined=["age_eligible"])
    assert explicit_refusals(ReasonRequest.model_validate(declined).qualification, message) == []


def test_v1_the_extractors_own_decline_is_not_duplicated(monkeypatch):
    extract = json.dumps({"facts": [], "changes": [DECLINE], "clear": [], "kind": "factual", "age_rule": False})
    _scripted(monkeypatch, [extract, RAW_PROOF_OK])
    req = ReasonRequest.model_validate(_asked_age())
    llm.llm_extract(req)
    assert [c.id for c in req._qualification_proposal.changes] == ["age_eligible"]


def test_v1_a_recognized_refusal_the_proof_does_not_confirm_leaves_without_holding_the_turn(monkeypatch):
    # The extractor never claimed it, so its rejection must not cost the customer an answer.
    extract = json.dumps({"facts": [], "changes": [], "clear": [], "kind": "factual", "age_rule": False})
    _scripted(monkeypatch, [extract, '{"rejected":["age_eligible"],"kind_ok":true}'])
    req = ReasonRequest.model_validate(_asked_age())
    llm.llm_extract(req)
    proposal = req._qualification_proposal
    assert proposal.changes == [] and proposal.kind == "factual"


def test_v1_the_negative_messages_record_nothing_through_the_whole_flow(monkeypatch):
    for message in ("Prefiro não esperar. Quanto dura o curso?", "Não sei se ela atende à idade mínima. Quanto dura?"):
        extract = json.dumps({"facts": [], "changes": [], "clear": [], "kind": "factual", "age_rule": False})
        _, out = _run(monkeypatch, _asked_age(message), [extract, RAW_DURATION, SUPPORTED, NO_CONFLICT, NO_OFF_TOPIC])
        assert out["qualification_update"]["changes"] == [], message


def test_v1_a_refusal_sentence_the_contract_cannot_carry_is_skipped_and_the_turn_goes_on(monkeypatch):
    # Codex review (P2): a sentence over the quote limit must not abort the turn.
    long_refusal = "Prefiro não confirmar se ela atende à idade mínima " + "e por vários motivos " * 20 + "agora."
    message = f"{long_refusal} Quanto dura o curso?"
    assert len(long_refusal) > 300
    assert explicit_refusals(ReasonRequest.model_validate(_asked_age(message)).qualification, message) == []
    extract = json.dumps({"facts": [], "changes": [], "clear": [], "kind": "factual", "age_rule": False})
    _, out = _run(monkeypatch, _asked_age(message), [extract, RAW_DURATION, SUPPORTED, NO_CONFLICT, NO_OFF_TOPIC])
    assert "16 semanas" in out["response_text"] and out["qualification_update"]["changes"] == []


@pytest.mark.parametrize("raw", [
    '{"response_text":"","technique":"SPIN","outcome":"escalate","pending_topic":null}',
    '{"outcome":"escalate"}',
    '{"response_text":null,"outcome":" Escalate "}',
])
def test_v1_an_explicit_escalation_without_text_is_the_models_decision_and_is_kept(monkeypatch, raw):
    # Codex review (P2): only a broken generation converges to the engine's sentence.
    extract = json.dumps({"facts": [], "changes": [], "clear": [], "kind": "discovery", "age_rule": False})
    _, out = _run(monkeypatch, _opening("Oi, é para mim. Quero saber do curso."), [extract, raw])
    assert out["outcome"] == "escalate"
