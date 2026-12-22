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
INVITE = "Quer que eu passe seu atendimento para a secretaria?"  # D1 (#61): the vague next-step invitation is gone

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
    # #61 D3: the name was asked and never answered, so the advance now goes to the team with the partial record
    # before any draft is written (it used to be a hold with the pause courtesy).
    seen, out = _turn(monkeypatch, _unanswered_name(ADVANCE), extract=[RAW_ADVANCE_EXTRACT], directed=[NOTHING],
                      proof=[RAW_PROOF_OK], generate=[RAW_DRAFT, RAW_EMPTY], verify=[RAW_VETO])
    update = out["qualification_update"]
    assert (update["action"], update["target"], out["outcome"]) == ("handoff", None, "escalate")
    assert "Que bom, Ana" not in out["response_text"] and "Não tenho informação segura" not in out["response_text"]
    assert [c["id"] for c in update["changes"]] == ["intent"]
    assert "generate" not in _kinds(seen) and "verify" not in _kinds(seen)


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
    # The hold of a conflict or a refusal is not "nothing to say": the honest notice stays when the customer asked
    # something. #61 I2 (decided): a message that asks nothing never gets "Não tenho informação segura", whatever
    # the label; the hold stays and the text is the engine's courtesy.
    out = call(full(ADVANCE + " Quanto custa?", intent="research"), kind="blocked", draft="", review=False)
    assert out["qualification_update"]["action"] == "hold" and out["response_text"] == NOTICE
    out = call(full(ADVANCE, intent="research"), kind="blocked", draft="", review=False)
    assert out["qualification_update"]["action"] == "hold" and out["response_text"] == PAUSE


# --- roteamento por tipo de chamada (a ordem entre tipos não importa; dentro de cada tipo, a fila) ---
_KINDS = (("Extraia somente", "extract"), ("O atendente acabou de perguntar", "directed"),
          ("Revise a extração", "proof"), ("Você verifica", "verify"), ("Você confere divergência", "conflict"))


def _routed(monkeypatch, **queues):
    """Provider double that answers by the kind of call; a kind with no queue left fails the test."""
    seen = []
    pending = {kind: iter(values) for kind, values in queues.items()}

    async def provider(_req, messages, **_kwargs):
        head = messages[0]["content"]
        kind = next((name for prefix, name in _KINDS if head.startswith(prefix)), "off_topic" if "off_topic" in head
                    else "generate")
        seen.append((kind, messages[-1]["content"]))
        if kind not in pending:
            raise AssertionError(f"unexpected {kind} call")
        return next(pending[kind])

    monkeypatch.setattr(llm, "_provider_request", provider)
    return seen


def _kinds(seen):
    return [kind for kind, _ in seen]


def _turn(monkeypatch, data, **queues):
    seen = _routed(monkeypatch, **queues)
    out = json.loads(serialize(reason(ReasonRequest.model_validate(data), llm.llm_generate, llm.llm_verify,
                                      llm.llm_extract)))
    return seen, out


# --- J4.1 (chamadas 81 a 86): recusa de idade omitida pela primeira extração ---
REFUSAL = "Prefiro não confirmar se ela atende à idade mínima."
REFUSAL_MESSAGE = f"{REFUSAL} Quanto dura o curso?"
RAW_REFUSAL_EXTRACT = ('{"facts":[],"changes":[{"id":"beneficiary","op":"set","quote":"ela","value":"other"},'
                       '{"id":"contact_name","op":"set","quote":"Ana","value":"Ana"}],"clear":[],'
                       '"kind":"factual","age_rule":true}')
RAW_REFUSAL_PROOF = '{"rejected":["beneficiary","contact_name","factual"],"kind_ok":false}'
RAW_DURATION = ('{"response_text":"O curso dura 16 semanas.","technique":"VOSS","commitment_category":null,'
                '"outcome":"continue","pending_topic":null,"cited_item_ids":["9001"],"knowledge_conflict":null}')
SUPPORTED = '{"supported":true,"asks_goal":false}'
NO_CONFLICT = '{"conflict":false,"item_ids":[]}'
NO_OFF_TOPIC = '{"off_topic_ids": []}'
DECLINE = {"id": "age_eligible", "op": "decline", "quote": REFUSAL}
# Dublê da segunda extração (resposta ainda não medida com o modelo real).
DIRECTED_DECLINE = json.dumps({"changes": [DECLINE], "facts": []})
NOTHING = '{"changes":[],"facts":[]}'


def _asked_age(message=REFUSAL_MESSAGE, field="age_eligible", focus=None):
    data = age_data(field, age=None, fit="unknown", schedule=None, message=message)
    q = data["qualification"]
    q["known"].append({"id": "contact_name", "value": "Ana", "source": "customer"})
    q.update(asked=[field], focus=focus)
    data["knowledge"] = [{"id": "9001", "revision": "2026-12-01T12:00:00.000000Z",
                          "question": "Quanto dura o curso?", "answer": "O curso dura 16 semanas."}]
    return data


def _age_turn(monkeypatch, message=REFUSAL_MESSAGE, *, extract=RAW_REFUSAL_EXTRACT, proof=RAW_REFUSAL_PROOF,
              directed=(DIRECTED_DECLINE,), data=None):
    queues = dict(extract=[extract], proof=[proof], generate=[RAW_DURATION], verify=[SUPPORTED],
                  conflict=[NO_CONFLICT], off_topic=[NO_OFF_TOPIC])
    if directed is not None:
        queues["directed"] = list(directed)
    return _turn(monkeypatch, data or _asked_age(message), **queues)


def test_v1_the_refusal_the_first_extraction_omitted_is_recorded_by_one_directed_look(monkeypatch):
    # Real run: the extraction brought a beneficiary and a name without base and omitted the decline of
    # the asked age; the proof rejected the beneficiary and the whole utterance was refused.
    seen, out = _age_turn(monkeypatch)
    assert _kinds(seen).count("directed") == 1 and _kinds(seen).index("directed") == 1
    assert out["qualification_update"]["changes"] == [DECLINE]
    assert "16 semanas" in out["response_text"] and "?" not in out["response_text"]
    # the directed item reaches the independent proof together with the rest
    proof = json.loads(next(body for kind, body in seen if kind == "proof"))
    assert [c["id"] for c in proof["proposal"]["changes"]] == ["beneficiary", "contact_name", "age_eligible"]


def test_v1_the_directed_look_works_with_an_open_focus_too(monkeypatch):
    seen, out = _age_turn(monkeypatch, data=_asked_age(focus="age_eligible"))
    assert out["qualification_update"]["changes"] == [DECLINE] and _kinds(seen).count("directed") == 1


def test_v1_a_directed_item_the_proof_rejects_leaves_without_holding_or_degrading_the_turn(monkeypatch):
    # The first extraction never claimed it: its rejection must not cost the customer an answer.
    extract = '{"facts":[],"changes":[],"clear":[],"kind":"factual","age_rule":false}'
    seen, out = _age_turn(monkeypatch, extract=extract, proof='{"rejected":["age_eligible"],"kind_ok":true}')
    assert out["qualification_update"]["changes"] == [] and "16 semanas" in out["response_text"]
    assert out["qualification_update"]["action"] != "hold" or "16 semanas" in out["response_text"]


@pytest.mark.parametrize("directed", [
    [None],  # provider unavailable
    ["isto não é json"],
    ['{"changes":"x","facts":[]}'],
    ['{"facts":[]}'],
    [NOTHING],  # the message does not treat the item
    [json.dumps({"changes": [{**DECLINE, "id": "contact_name"}], "facts": []})],  # an item that was not asked
    [json.dumps({"changes": [{**DECLINE, "op": "reopen"}], "facts": []})],
    [json.dumps({"changes": [{**DECLINE, "quote": "Prefiro não informar a idade."}], "facts": []})],  # not literal
    [json.dumps({"changes": [{**DECLINE, "quote": "Quanto dura o curso?"}], "facts": []})],  # a question
    [json.dumps({"changes": [{**DECLINE, "extra": 1}], "facts": []})],
    [json.dumps({"changes": [{**DECLINE, "op": ["decline"]}], "facts": []})],  # Codex review: unhashable op
    [json.dumps({"changes": [{**DECLINE, "op": {"a": 1}}], "facts": []})],
    [json.dumps({"changes": [{**DECLINE, "id": ["age_eligible"]}], "facts": []})],
    [json.dumps({"changes": [], "facts": [{"kind": ["goal"], "value": "x", "source": "customer", "quote": "Prefiro"}]})],
    ['{"changes":["x"],"facts":["y",{"kind":"experience","value":"a","source":"customer","quote":"Quanto dura"}]}'],
    [json.dumps({"changes": [{"id": "age_eligible", "op": "set", "value": True, "quote": REFUSAL}], "facts": []})],
    [json.dumps({"changes": [{"id": "student_age", "op": "set", "value": 15, "quote": REFUSAL}], "facts": []})],
])
def test_v1_a_failed_or_unusable_directed_look_leaves_the_first_extraction_alone(monkeypatch, directed):
    extract = '{"facts":[],"changes":[],"clear":[],"kind":"factual","age_rule":false}'
    queues = dict(extract=[extract], directed=directed, generate=[RAW_DURATION], verify=[SUPPORTED],
                  conflict=[NO_CONFLICT], off_topic=[NO_OFF_TOPIC])
    seen, out = _turn(monkeypatch, _asked_age(), **queues)  # no proof queue: nothing was left to prove
    assert _kinds(seen).count("directed") == 1 and "proof" not in _kinds(seen)
    assert out["qualification_update"]["changes"] == [] and "16 semanas" in out["response_text"]


def test_v1_a_directed_answer_that_would_not_validate_with_the_rest_leaves_the_first_extraction_alone(monkeypatch):
    long_quote = "Prefiro não confirmar a idade " + "dela e de ninguém " * 20 + "agora."
    message = f"{long_quote} Quanto dura o curso?"
    assert len(long_quote) > 300
    answer = json.dumps({"changes": [{**DECLINE, "quote": long_quote}], "facts": []})
    extract = '{"facts":[],"changes":[],"clear":[],"kind":"factual","age_rule":false}'
    seen, out = _turn(monkeypatch, _asked_age(message), extract=[extract], directed=[answer],
                      generate=[RAW_DURATION], verify=[SUPPORTED], conflict=[NO_CONFLICT], off_topic=[NO_OFF_TOPIC])
    assert out["qualification_update"]["changes"] == [] and "16 semanas" in out["response_text"]


@pytest.mark.parametrize("message", [
    "Prefiro não esperar. Quanto dura o curso?",  # recusa de outra coisa
    "Não sei se ela atende à idade mínima. Quanto dura o curso?",  # dúvida, não recusa
    "Prefiro de manhã. Quanto dura o curso?",
    "Qual é a idade mínima? Mas prefiro de manhã.",  # dúvida sobre a regra
    "Prefiro não informar meu sobrenome. Quanto dura o curso?",  # recusa de item que não foi perguntado
])
def test_v1_what_the_directed_look_says_the_message_does_not_treat_records_nothing(monkeypatch, message):
    extract = '{"facts":[],"changes":[],"clear":[],"kind":"factual","age_rule":false}'
    seen, out = _turn(monkeypatch, _asked_age(message), extract=[extract], directed=[NOTHING],
                      generate=[RAW_DURATION], verify=[SUPPORTED], conflict=[NO_CONFLICT], off_topic=[NO_OFF_TOPIC])
    assert _kinds(seen).count("directed") == 1
    assert out["qualification_update"]["changes"] == [] and "16 semanas" in out["response_text"]


@pytest.mark.parametrize("message,extract", [
    ("Sim", '{"facts":[],"changes":[],"clear":[],"kind":"inconclusive","age_rule":false}'),  # J4.4
    ("Sim.", '{"facts":[],"changes":[],"clear":[],"kind":"discovery","age_rule":false}'),
    ("Talvez", '{"facts":[],"changes":[],"clear":[],"kind":"discovery","age_rule":false}'),
    ("Não sei", '{"facts":[],"changes":[],"clear":[],"kind":"discovery","age_rule":false}'),
    ("Qual é a idade mínima?", '{"facts":[],"changes":[],"clear":[],"kind":"factual","age_rule":false}'),  # só pergunta
    ("Qual é a idade mínima? Quanto dura o curso?", '{"facts":[],"changes":[],"clear":[],"kind":"factual","age_rule":false}'),
    ("Quanto dura? E o valor?", '{"facts":[],"changes":[],"clear":[],"kind":"factual","age_rule":false}'),
    (REFUSAL_MESSAGE, '{"facts":[],"changes":[%s],"clear":[],"kind":"factual","age_rule":false}' % json.dumps(DECLINE)),
    ("Ela tem 15 anos. Quanto dura o curso?",
     '{"facts":[],"changes":[{"id":"student_age","op":"set","value":15,"quote":"Ela tem 15 anos."}],"clear":[],'
     '"kind":"factual","age_rule":false}'),  # the age pair counts as one dimension
    ("Ela tem 15 anos. Quanto dura o curso?",
     '{"facts":[],"changes":[{"id":"age_eligible","op":"set","value":true,"quote":"Ela tem 15 anos."}],"clear":[],'
     '"kind":"factual","age_rule":false}'),
    (REFUSAL_MESSAGE, '{"facts":[],"changes":[],"clear":[],"kind":"clarify","age_rule":false}'),
    (REFUSAL_MESSAGE, '{"facts":[],"changes":[],"clear":[],"kind":"blocked","age_rule":false}'),
])
def test_v1_the_directed_look_is_skipped_when_it_would_be_useless_or_unsafe(monkeypatch, message, extract):
    # No "directed" queue: any second call fails the test. J4.4: a bare or hedged reply is never an answer.
    queues = dict(extract=[extract], proof=['{"rejected":[],"kind_ok":true}'], generate=[RAW_DURATION],
                  verify=[SUPPORTED], conflict=[NO_CONFLICT], off_topic=[NO_OFF_TOPIC])
    seen, out = _turn(monkeypatch, _asked_age(message), **queues)
    assert "directed" not in _kinds(seen)
    assert not any(c["id"] == "age_eligible" and c["op"] != "decline" or c["id"] == "student_age"
                   for c in out["qualification_update"]["changes"] if message in {"Sim", "Sim.", "Talvez", "Não sei"})


def test_v1_the_directed_look_is_skipped_with_nothing_asked(monkeypatch):
    data = _asked_age("Prefiro não esperar. Quanto dura o curso?")
    data["qualification"].update(asked=[], focus=None)
    extract = '{"facts":[],"changes":[],"clear":[],"kind":"factual","age_rule":false}'
    seen, _ = _turn(monkeypatch, data, extract=[extract], generate=[RAW_DURATION], verify=[SUPPORTED],
                    conflict=[NO_CONFLICT], off_topic=[NO_OFF_TOPIC])
    assert "directed" not in _kinds(seen)


def test_v1_a_bare_or_hedged_yes_to_the_age_question_is_never_confirmed_even_with_a_directed_look(monkeypatch):
    # J4.4: "Sim, tudo certo" is not a bare reply, so the directed look runs; whatever it claims about the
    # age (answer) is never read, and the reply stays inconclusive.
    extract = '{"facts":[],"changes":[],"clear":[],"kind":"discovery","age_rule":false}'
    answers = [json.dumps({"changes": [{"id": "age_eligible", "op": "set", "value": True, "quote": "Sim, tudo certo."}],
                           "facts": []})]
    seen, out = _turn(monkeypatch, _asked_age("Sim, tudo certo."), extract=[extract], directed=answers,
                      generate=[RAW_DURATION], verify=[SUPPORTED], conflict=[NO_CONFLICT], off_topic=[NO_OFF_TOPIC])
    assert _kinds(seen).count("directed") == 1
    assert out["qualification_update"]["changes"] == []


def test_v1_a_directed_decline_with_a_bare_quote_is_refused_by_the_engine(monkeypatch):
    # Even when the model claims a decline from a bare "Sim" mixed in a longer message, the engine's own
    # rule on bare quotes drops it.
    message = "Sim. Quanto dura o curso?"
    extract = '{"facts":[],"changes":[],"clear":[],"kind":"factual","age_rule":false}'
    answer = json.dumps({"changes": [{"id": "age_eligible", "op": "decline", "quote": "Sim."}], "facts": []})
    _, out = _turn(monkeypatch, _asked_age(message), extract=[extract], directed=[answer],
                   proof=['{"rejected":[],"kind_ok":true}'], generate=[RAW_DURATION], verify=[SUPPORTED],
                   conflict=[NO_CONFLICT], off_topic=[NO_OFF_TOPIC])
    assert out["qualification_update"]["changes"] == []


def test_v1_a_directed_fact_for_a_state_field_goes_through_the_same_validation(monkeypatch):
    data = full("Quero consertar motos. Quanto dura o curso?", intent="research", facts=(NIGHT,))
    data["qualification"].update(asked=["goal"], focus="goal")
    data["knowledge"] = _asked_age()["knowledge"]
    answer = json.dumps({"changes": [], "facts": [{"kind": "goal", "value": "consertar motos", "source": "customer",
                                                   "quote": "Quero consertar motos."}]})
    extract = '{"facts":[],"changes":[],"clear":[],"kind":"factual","age_rule":false}'
    seen, out = _turn(monkeypatch, data, extract=[extract], directed=[answer], proof=['{"rejected":[],"kind_ok":true}'],
                      generate=[RAW_DURATION], verify=[SUPPORTED], conflict=[NO_CONFLICT], off_topic=[NO_OFF_TOPIC])
    proof = json.loads(next(body for kind, body in seen if kind == "proof"))
    assert [f["kind"] for f in proof["facts"]] == ["goal"]


def _beneficiary_look(monkeypatch, first, directed):
    data = _opening("Oi, é para mim. Quero saber do curso.")
    data["qualification"]["known"] = [i for i in data["qualification"]["known"] if i["id"] != "beneficiary"]
    data["qualification"].update(asked=["beneficiary"], focus="beneficiary")
    queues = dict(extract=[first], proof=['{"rejected":["beneficiary"],"kind_ok":true}'])
    if directed:
        queues["directed"] = [directed]
    _routed(monkeypatch, **queues)
    req = ReasonRequest.model_validate(data)
    llm.llm_extract(req)
    return req._qualification_proposal


def test_v1_a_directed_beneficiary_the_proof_rejects_leaves_alone_but_a_first_one_still_refuses(monkeypatch):
    mine = {"id": "beneficiary", "op": "set", "value": "self", "quote": "é para mim"}
    nothing = '{"facts":[],"changes":[],"clear":[],"kind":"discovery","age_rule":false}'
    first = json.dumps({"facts": [], "changes": [mine], "clear": [], "kind": "discovery", "age_rule": False})
    proposal = _beneficiary_look(monkeypatch, nothing, json.dumps({"changes": [mine], "facts": []}))
    assert proposal is not None and proposal.changes == [] and proposal.kind == "discovery"
    # the same rejection on the beneficiary the first extraction brought still refuses the utterance
    assert _beneficiary_look(monkeypatch, first, None) is None


def test_v1_a_rejection_of_the_beneficiary_already_known_only_drops_that_proposal(monkeypatch):
    other = json.dumps({"facts": [], "changes": [{"id": "beneficiary", "op": "set", "value": "other",
                                                  "quote": "ela"}], "clear": [], "kind": "discovery",
                        "age_rule": False})
    rejected = '{"rejected":["beneficiary"],"kind_ok":true}'
    _routed(monkeypatch, extract=[other], proof=[rejected], directed=[NOTHING])
    req = ReasonRequest.model_validate(_asked_age("Ela quer estudar. Quanto dura o curso?", focus="age_eligible"))
    llm.llm_extract(req)
    assert req._qualification_proposal is not None and req._qualification_proposal.changes == []
    # ...but a rejected beneficiary that differs from the known one still does.
    _routed(monkeypatch, extract=[other.replace('"other"', '"self"')], proof=[rejected], directed=[NOTHING])
    req = ReasonRequest.model_validate(_asked_age("Eu quero estudar. Quanto dura o curso?", focus="age_eligible"))
    llm.llm_extract(req)
    assert req._qualification_proposal is None


# --- I21 (chamadas 1 a 19): a jornada inteira, com o nome omitido pela primeira extração ---
def _hist(*turns):
    return [{"role": role, "text": text} for role, text in turns]


def _facts_after(*facts):
    return list(facts)


MOTO_GOAL = {"kind": "goal", "value": "consertar motos", "source": "customer",
             "evidence": {"where": "current_conversation", "quote": "Quero consertar motos.", "on": "2026-12-18"}}
SAT = {**NIGHT, "value": "sábado de manhã", "evidence": {**NIGHT["evidence"], "quote": "Só posso estudar sábado de manhã."}}
T1, T2, T3, T4 = ("Oi, é para mim. Quero saber do curso.",
                  "Sou a Ana. Quero consertar motos. Só posso estudar à noite. Estou só pesquisando.",
                  "Mudei de ideia. Só posso estudar sábado de manhã. Qual turma combina comigo?", ADVANCE)
RAW_T1 = ['{"facts":[],"changes":[{"id":"beneficiary","op":"set","quote":"é para mim","value":"self"}],"clear":[],'
          '"kind":"discovery","age_rule":false}', RAW_PROOF_OK]
RAW_T2 = ('{"facts":[{"kind":"goal","value":"consertar motos","source":"customer","quote":"Quero consertar motos."},'
          '{"kind":"schedule_preference","value":"à noite","source":"customer","quote":"Só posso estudar à noite."}],'
          '"changes":[{"id":"intent","op":"set","value":"research","quote":"Estou só pesquisando."}],"clear":[],'
          '"kind":"factual","age_rule":false}')
RAW_T3 = ('{"facts":[{"kind":"schedule_preference","value":"sábado de manhã","source":"customer","quote":"Só posso '
          'estudar sábado de manhã."}],"changes":[{"id":"schedule_preference","op":"set","quote":"Só posso estudar '
          'sábado de manhã.","value":"sábado de manhã"}],"clear":[],"kind":"recommendation","age_rule":false}')


def _gen(text):
    return ('{"response_text":%s,"technique":"SPIN","commitment_category":null,"outcome":"continue",'
            '"pending_topic":null,"cited_item_ids":[],"knowledge_conflict":null}' % json.dumps(text, ensure_ascii=False))


def _journey(monkeypatch, directed_t2):
    base = payload()
    q = base["qualification"]
    q.update(known=[], asked=[], focus=None, declined=[], fit="unknown")
    base["commercial_state"]["facts"] = []
    base["history"] = []
    # t1: opening, the agent asks the name
    t1 = {**base, "message": T1}
    seen, out1 = _turn(monkeypatch, t1, extract=[RAW_T1[0]], proof=[RAW_T1[1]],
                       generate=[RAW_DRAFT, _gen("O curso tem aula quarta à noite ou sábado de manhã.")],
                       verify=[RAW_VETO, SUPPORTED])
    assert (out1["qualification_update"]["action"], out1["qualification_update"]["target"]) == ("ask", "contact_name")
    asked = _hist(("user", T1), ("bot", out1["response_text"]))
    # t2: the name comes with the rest, and the first extraction omits it
    t2 = copy_with(base, T2, asked, known=[BENEFICIARY_SELF], asked_ids=["contact_name"], focus="contact_name")
    queues = dict(extract=[RAW_T2], proof=[RAW_PROOF_OK], generate=[_gen("Ana, a opção de quarta à noite combina.")],
                  verify=[SUPPORTED])
    if directed_t2 is not None:
        queues["directed"] = [directed_t2]
    seen2, out2 = _turn(monkeypatch, t2, **queues)
    known_after = [BENEFICIARY_SELF, INTENT_RESEARCH]
    recorded = {c["id"] for c in out2["qualification_update"]["changes"]}
    if "contact_name" in recorded:
        known_after.append({"id": "contact_name", "value": "Ana", "source": "customer"})
    # t3: the schedule changes; t4: wants to move on
    hist = asked + _hist(("user", T2), ("bot", out2["response_text"]))
    t3 = copy_with(base, T3, hist, known=known_after, asked_ids=[] if "contact_name" in recorded else ["contact_name"],
                   focus=None, facts=[MOTO_GOAL, NIGHT])
    queues3 = dict(extract=[RAW_T3], proof=[RAW_PROOF_OK], generate=[_gen("A turma de sábado de manhã combina.")],
                   verify=[SUPPORTED])
    if "contact_name" not in recorded:
        queues3["directed"] = [NOTHING]
    _, out3 = _turn(monkeypatch, t3, **queues3)
    hist += _hist(("user", T3), ("bot", out3["response_text"]))
    t4 = copy_with(base, T4, hist, known=known_after, asked_ids=[] if "contact_name" in recorded else ["contact_name"],
                   focus=None, facts=[MOTO_GOAL, SAT], fit="pass")
    q4 = dict(extract=[RAW_ADVANCE_EXTRACT], proof=[RAW_PROOF_OK], generate=[RAW_DRAFT, RAW_EMPTY],
              verify=[RAW_VETO, RAW_VETO])
    if "contact_name" not in recorded:
        q4["directed"] = [NOTHING]
    _, out4 = _turn(monkeypatch, t4, **q4)
    return out2, out4


BENEFICIARY_SELF = {"id": "beneficiary", "value": "self", "source": "customer"}
INTENT_RESEARCH = {"id": "intent", "value": "research", "source": "customer"}


def copy_with(base, message, history, *, known, asked_ids, focus, facts=(), fit="unknown"):
    import copy
    data = copy.deepcopy(base)
    data.update(message=message, history=history)
    data["qualification"].update(known=copy.deepcopy(known), asked=asked_ids, focus=focus, fit=fit)
    data["commercial_state"]["facts"] = copy.deepcopy(list(facts))
    return data


def test_v1_the_whole_i21_journey_with_the_name_omitted_by_the_first_extraction_ends_in_an_offer(monkeypatch):
    # Real run (calls 1 to 19): at turn 2 the extraction left out "Sou a Ana." and the record never got a
    # name; the final "Gostei. Quero avançar." fell into a hold. The directed look recovers the name.
    directed = json.dumps({"changes": [{"id": "contact_name", "op": "set", "value": "Ana", "quote": "Sou a Ana."}],
                           "facts": []})
    out2, out4 = _journey(monkeypatch, directed)
    assert {c["id"] for c in out2["qualification_update"]["changes"]} == {"intent", "contact_name"}
    update = out4["qualification_update"]
    assert (update["action"], update["target"]) == ("offer", None) and out4["response_text"] == INVITE


@pytest.mark.parametrize("directed", [None, NOTHING, "isto não é json"])
def test_v1_when_the_directed_look_fails_too_the_journey_goes_on_without_the_name_and_without_the_notice(
        monkeypatch, directed):
    # The case left for the owner (a mandatory item asked and never answered), decided in #61 (D3): the advance
    # goes to the team with the partial record, never the "sem informação segura" notice nor a repeated question.
    out2, out4 = _journey(monkeypatch, directed if directed is not None else "")
    assert {c["id"] for c in out2["qualification_update"]["changes"]} == {"intent"}
    assert (out4["qualification_update"]["action"], out4["outcome"]) == ("handoff", "escalate")
    assert "Como posso chamar você?" not in out4["response_text"]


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
