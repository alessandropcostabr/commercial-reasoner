"""Issue #61: conversational acts and the next action (API_QUALIFICATION_V1.md, section 6, cases C61-xx).

The extractor, the generator and the reviewer are deterministic doubles, so each test pins one code path, never
what the real model would answer; the `_scripted` tests replace only the provider. Fictional data only; the
2026-12-22 journey is a sanitized paraphrase.
"""
import json
import logging

import pytest
from test_product_qualification import PRICE_DRAFT, _invite_data, _scripted, full, payload

from commercial_reasoner.service import llm
from commercial_reasoner.service.contract import Outcome, ReasonRequest, serialize
from commercial_reasoner.service.product_qualification import QualificationUpdate, TurnProposal
from commercial_reasoner.service.reasoning import GeneratedTurn, ReplyReview, reason

NO_SAFE_INFO = "Não tenho informação segura para responder a esse ponto agora."  # _QUALIFIED_HOLD
PAUSE = "Entendi. Se surgir alguma dúvida, é só perguntar."  # _PAUSE_TEXT
OLD_INVITE = "Gostaria de conversar sobre o próximo passo?"  # removed by D1, may still be in a history
INVITE = "Quer que eu passe seu atendimento para a secretaria?"  # _HANDOFF_INVITE
SUMMARY = "Entendi, você está pesquisando e pensa em fazer faculdade."  # turn 3, a generated draft
ADVANCE = [{"id": "intent", "op": "set", "value": "advance", "quote": "Quero avançar."}]
NOTHING_WRITTEN = {"set": [], "clear": []}


def _turn(data, kind, *, changes=(), supported=True, draft="Perfeito.", proposal=True, facts=(), pending=None):
    """One v1 turn; `proposal=False` is an extraction that failed (no proposal at all)."""
    acts = []

    def extract(req):
        if proposal:
            req._qualification_proposal = TurnProposal(changes=list(changes), clear=[], kind=kind, age_rule=False)
        return list(facts)

    def generate(req):
        acts.append(req._act)
        return GeneratedTurn(response_text=draft, **({"pending_topic": pending} if pending else {}))

    out = json.loads(serialize(reason(ReasonRequest.model_validate(data), generate,
                                      lambda *_: ReplyReview(supported, False), extract)))
    update = out["qualification_update"]
    return {"action": update["action"], "text": out["response_text"], "changes": update["changes"],
            "state": out["state_update"], "outcome": out["outcome"], "pending": out["pending"], "acts": acts}


def _paused_journey(message, last_bot=SUMMARY, intent="research", history=None):
    """Policy beneficiary/goal/intent, record 3/3 (self, goal, intent), right after the summary."""
    data = payload(message)
    q = data["qualification"]
    q.update(phases=[q["phases"][0], q["phases"][1], *q["phases"][-2:]],
             fields=[{"id": f, "phase": "identificar", "required": True} for f in ("beneficiary", "goal", "intent")],
             known=[{"id": "beneficiary", "value": "self", "source": "customer"},
                    {"id": "intent", "value": intent, "source": "customer"}],
             asked=[], focus=None, declined=[], fit="pass")
    data["commercial_state"]["facts"] = [{"kind": "goal", "value": "fazer faculdade", "source": "customer", "evidence": {
        "where": "current_conversation", "quote": "penso em fazer faculdade", "on": "2026-12-22"}}]
    data["history"] = history if history is not None else [
        {"role": "user", "text": "pesquisando"}, {"role": "bot", "text": last_bot}]
    return data


def _name_asked_unanswered(message, *, focus=None, declined=False):
    """Complete record except contact_name, asked once (or declined) and never answered."""
    data = full(message, intent="research")
    q = data["qualification"]
    q["known"] = [i for i in q["known"] if i["id"] != "contact_name"]
    q.update(asked=[] if declined else ["contact_name"], declined=["contact_name"] if declined else [], focus=focus)
    return data


def _invited(message, history=None):
    """Complete compatible record with intent=advance, right after the delivered handoff invitation."""
    return full(message, intent="advance", history=history or [{"role": "bot", "text": "Que bom. " + INVITE}])


def _draft(text):
    return json.dumps({"response_text": text, "technique": "VOSS", "commitment_category": None,
                       "outcome": "continue", "pending_topic": None})


# --- Acknowledgement (D6, D9): extractor label plus verified adjacency, no effect ---------------------------

@pytest.mark.parametrize("message", ["Isso", "Sim", "Exatamente", "Obrigado", "Certo"])  # C61-01, C61-02
@pytest.mark.parametrize("supported,text", [(True, "Perfeito."), (False, PAUSE)])
def test_acknowledgement_after_the_pause_summary_keeps_the_pause_and_writes_nothing(message, supported, text):
    r = _turn(_paused_journey(message), "acknowledgement", supported=supported)
    assert (r["action"], r["text"], r["outcome"]) == ("pause", text, "continue")
    assert r["changes"] == [] and r["state"] == NOTHING_WRITTEN and r["pending"] is None
    assert r["acts"] and set(r["acts"]) == {"acknowledgement"}  # the generator is told it is an acknowledgement


def test_acknowledgement_after_the_fixed_pause_courtesy_is_not_a_hold():  # C61-03
    r = _turn(_paused_journey("Sim", last_bot=PAUSE), "acknowledgement", supported=False)
    assert (r["action"], r["text"], r["changes"]) == ("pause", PAUSE, [])


def test_acknowledgement_without_research_is_an_answer_with_no_effect_and_no_invitation():  # C61-04
    r = _turn(_paused_journey("Isso", intent="considering"), "acknowledgement", supported=False)
    assert (r["action"], r["outcome"], r["changes"], r["state"]) == ("answer", "continue", [], NOTHING_WRITTEN)
    assert INVITE not in r["text"] and NO_SAFE_INFO not in r["text"]


@pytest.mark.parametrize("history", [[], [{"role": "user", "text": "pesquisando"}],
                                     [{"role": "bot", "text": "Qual é seu objetivo com o curso?"}]])
def test_acknowledgement_without_a_delivered_statement_is_ambiguity(history):  # C61-05
    r = _turn(_paused_journey("Isso", history=history), "acknowledgement", supported=False)
    assert (r["action"], r["text"], r["changes"]) == ("hold", PAUSE, [])
    assert not any(r["acts"])


def test_acknowledgement_with_a_question_keeps_the_pending_and_gets_no_ack():  # C61-06
    r = _turn(_paused_journey("Isso. E quanto dura?"), "acknowledgement", draft="", pending="quanto dura")
    assert r["action"] == "hold" and r["pending"]["reason"] == "missing_source" and not any(r["acts"])


def test_acknowledgement_that_carries_items_is_inconclusive_and_nothing_enters():  # I13 with the right label
    goal = {"kind": "goal", "value": "mudar de área", "source": "customer", "quote": "Isso"}
    isso = {"id": "intent", "op": "set", "value": "advance", "quote": "Isso"}
    r = _turn(_paused_journey("Isso"), "acknowledgement", changes=[isso], facts=[goal], supported=False)
    assert (r["action"], r["changes"], r["state"]) == ("hold", [], NOTHING_WRITTEN)
    assert r["text"] != NO_SAFE_INFO


def test_acknowledgement_through_the_real_code_skips_the_directed_look_and_the_proof(monkeypatch):  # C61-26
    data = _paused_journey("Isso")
    fields = data["qualification"]["fields"]
    fields.insert(1, {"id": "contact_name", "phase": "identificar", "required": True})
    data["qualification"]["asked"] = ["contact_name"]
    extract = json.dumps({"facts": [], "changes": [], "clear": [], "kind": "acknowledgement", "age_rule": False})
    calls = _scripted(monkeypatch, [extract, _draft("Perfeito!"), '{"supported":true,"asks_goal":false}'])
    out = json.loads(serialize(reason(ReasonRequest.model_validate(data), llm.llm_generate, llm.llm_verify,
                                      llm.llm_extract)))
    assert len(calls) == 3  # extraction, generation, review: no directed look, no proof
    assert (out["qualification_update"]["action"], out["qualification_update"]["changes"]) == ("pause", [])
    assert out["response_text"] == "Perfeito!"


def test_the_prompts_carry_the_label_and_the_act_instruction():
    assert "acknowledgement, com facts, changes e clear vazios" in " ".join(llm._QUALIFICATION_EXTRACTION.split())
    assert "Confirmação, concordância ou agradecimento breve" in llm._QUALIFICATION_PROOF
    assert "confirmação ou agradecimento breve" in llm._DIRECTED_EXTRACTION
    req = ReasonRequest.model_validate(_paused_journey("Isso"))
    req._qualification_plan = QualificationUpdate(**req.qualification.identity(), changes=[], phase="identificar",
                                                  action="pause", target=None)
    assert "só confirmou ou agradeceu" not in llm.build_messages(req)[0]["content"]
    req._act = "acknowledgement"
    assert "só confirmou ou agradeceu" in llm.build_messages(req)[0]["content"]


# --- I2: the no-safe-information notice only answers a question -------------------------------------------

@pytest.mark.parametrize("kind,proposal", [("inconclusive", True), ("factual", True), ("blocked", True),
                                           ("inconclusive", False)])
def test_a_wrong_label_on_a_bare_confirmation_never_gets_the_notice(kind, proposal):  # C61-01 with a wrong label
    r = _turn(_paused_journey("Isso"), kind, supported=False, proposal=proposal)
    assert r["action"] == "hold" and r["text"] == PAUSE
    assert r["changes"] == [] and r["state"] == NOTHING_WRITTEN


@pytest.mark.parametrize("label", ["inconclusive", "factual"])
@pytest.mark.parametrize("drafts", [
    [_draft("Perfeito, fico à disposição."), '{"supported":false,"asks_goal":false}'] * 2,  # vetoed twice
    [_draft("Posso ajudar em algo mais?")] * 2,  # any "?" discards the draft before review
])
def test_same_through_the_real_extraction_and_generation_code(monkeypatch, label, drafts):
    extract = json.dumps({"facts": [], "changes": [], "clear": [], "kind": label, "age_rule": False})
    calls = _scripted(monkeypatch, [extract, *drafts])
    out = json.loads(serialize(reason(ReasonRequest.model_validate(_paused_journey("Isso")),
                                      llm.llm_generate, llm.llm_verify, llm.llm_extract)))
    assert (out["qualification_update"]["action"], out["response_text"]) == ("hold", PAUSE)
    assert len(calls) == 1 + len(drafts)


def test_the_notice_still_answers_a_question_without_a_draft():
    r = _turn(_paused_journey("Isso. Tem certificado?"), "factual", supported=False)
    assert (r["action"], r["text"]) == ("hold", NO_SAFE_INFO)


@pytest.mark.parametrize("supported", [False, True])  # 6.7: any wrong label, with the draft vetoed or approved
@pytest.mark.parametrize("kind", ["inconclusive", "discovery", "factual", "acceptance", "acknowledgement"])
def test_a_yes_to_the_old_vague_invitation_is_ambiguity(kind, supported):  # C61-15
    data = full("Sim", intent="advance", history=[{"role": "bot", "text": OLD_INVITE}])
    r = _turn(data, kind, supported=supported, draft="Ótimo!")
    assert (r["action"], r["text"], r["changes"], r["state"]) == ("hold", PAUSE, [], NOTHING_WRITTEN)
    assert r["outcome"] == "continue" and INVITE not in r["text"]


# --- Negation (D8) ---------------------------------------------------------------------------------------

@pytest.mark.parametrize("kind", ["inconclusive", "discovery", "factual"])
def test_a_bare_no_after_a_summary_is_a_hold_that_writes_nothing(kind):  # C61-07
    r = _turn(_paused_journey("Não"), kind, supported=False)
    assert (r["action"], r["text"], r["changes"], r["state"]) == ("hold", PAUSE, [], NOTHING_WRITTEN)
    assert r["acts"] and set(r["acts"]) == {"negation"}


# --- The handoff invitation (D1, D2, I7) -------------------------------------------------------------------

@pytest.mark.parametrize("supported,text", [(True, "Ótimo. " + INVITE), (False, INVITE)])
def test_a_complete_record_that_advances_is_invited_to_the_handoff_by_name(supported, text):  # C61-09
    r = _turn(full("Gostei. Quero avançar.", intent="research"), "discovery", changes=ADVANCE, supported=supported,
              draft="Ótimo.")
    assert (r["action"], r["text"]) == ("offer", text) and OLD_INVITE not in r["text"]


@pytest.mark.parametrize("kind", ["inconclusive", "discovery", "factual"])
@pytest.mark.parametrize("message,changes", [("Sim", []), ("Quero avançar.", ADVANCE)])  # C61-10, C61-21
def test_a_yes_or_an_advance_right_after_the_delivered_invitation_hands_off(kind, message, changes):
    r = _turn(_invited(message), kind, changes=changes)
    assert (r["action"], r["outcome"]) == ("handoff", "escalate")
    assert r["state"] == NOTHING_WRITTEN and r["changes"] == changes and not r["acts"]  # nothing generated


@pytest.mark.parametrize("kind", ["acknowledgement", "inconclusive"])
def test_a_yes_to_the_price_invitation_still_gets_only_the_prices_whatever_the_label(kind):  # C61-14, J6
    r = _turn(_invite_data("Sim"), kind, draft=PRICE_DRAFT)
    assert (r["action"], r["text"], r["changes"], r["state"]) == ("answer", PRICE_DRAFT, [], NOTHING_WRITTEN)


@pytest.mark.parametrize("bot", [OLD_INVITE, "Qual turma combina com você?"])
def test_an_acknowledgement_label_never_turns_a_yes_to_another_question_into_an_answer(bot):
    r = _turn(full("Sim", intent="advance", history=[{"role": "bot", "text": bot}]), "acknowledgement")
    assert (r["action"], r["changes"]) == ("hold", [])


def test_a_yes_to_the_invitation_without_adjacency_authorizes_nothing():  # C61-11
    history = [{"role": "bot", "text": INVITE}, {"role": "user", "text": "Onde fica a escola?"},
               {"role": "bot", "text": "Fica no centro."}]
    r = _turn(_invited("Sim", history=history), "inconclusive", supported=False)
    assert r["action"] != "handoff" and r["outcome"] == "continue" and r["changes"] == []


@pytest.mark.parametrize("message", ["Talvez", "Acho que sim"])
def test_a_hedge_to_the_invitation_authorizes_nothing(message):  # C61-13
    r = _turn(_invited(message), "inconclusive", supported=False)
    assert r["action"] == "hold" and r["outcome"] == "continue" and r["changes"] == []


def test_a_refused_invitation_is_acknowledged_and_never_repeated_without_a_new_advance():  # C61-12
    r = _turn(_invited("Não"), "inconclusive", supported=False)
    assert (r["action"], r["outcome"], r["changes"]) == ("answer", "continue", [])
    assert INVITE not in r["text"] and set(r["acts"]) == {"refusal"}
    history = [{"role": "bot", "text": INVITE}, {"role": "user", "text": "Não"},
               {"role": "bot", "text": "Tudo bem, sem problema."}]
    r = _turn(_invited("Entendi.", history=history), "discovery")
    assert (r["action"], r["text"]) == ("answer", "Perfeito.")
    # A new declaration of advance may invite again.
    r = _turn(_invited("Agora quero avançar.", history=history), "discovery", supported=False,
              changes=[{"id": "intent", "op": "set", "value": "advance", "quote": "quero avançar"}])
    assert (r["action"], r["text"]) == ("offer", INVITE)


# --- An invitation delivered and not accepted (I7, D8, D9; QA rehearsal of 166cd23) ---------------------------

LONG_REFUSAL = "Agora não, obrigado, só estava olhando."  # fictional paraphrases, not the QA corpus
ACCEPTANCE = "Pode passar para ela, por favor."
LATER = [{"role": "bot", "text": "Que bom. " + INVITE}, {"role": "user", "text": LONG_REFUSAL},
         {"role": "bot", "text": "Tudo bem, sem problema."}]


@pytest.mark.parametrize("supported", [True, False])
def test_a_refusal_in_other_words_gets_the_refusal_act_and_no_new_invitation(supported):  # C61-29
    r = _turn(_invited(LONG_REFUSAL), "refusal", supported=supported, draft="Tudo bem, sem problema.")
    assert (r["outcome"], r["changes"], r["state"]) == ("continue", [], NOTHING_WRITTEN)
    assert r["action"] != "offer" and INVITE not in r["text"] and set(r["acts"]) == {"refusal"}
    assert r["text"] == ("Tudo bem, sem problema." if supported else PAUSE)


@pytest.mark.parametrize("kind", ["discovery", "factual", "inconclusive", "acknowledgement", "blocked"])
@pytest.mark.parametrize("message", [LONG_REFUSAL, "Hum, talvez.", "Vou pensar.", "A aula tem apostila."])
def test_whatever_the_customer_says_without_accepting_the_invitation_is_never_repeated(kind, message):  # C61-30
    for supported in (True, False):
        r = _turn(_invited(message), kind, supported=supported, draft="Entendi.")
        assert r["action"] not in {"offer", "handoff"} and r["outcome"] == "continue"
        assert INVITE not in r["text"] and r["changes"] == []


@pytest.mark.parametrize("kind", ["discovery", "inconclusive", "acceptance"])
@pytest.mark.parametrize("message", ["Hum, talvez.", "Acho que pode ser.", "Talvez, sei lá"])
def test_a_hesitation_to_the_invitation_gets_a_courtesy_whatever_the_label(kind, message):  # C61-31
    for supported in (True, False):
        r = _turn(_invited(message), kind, supported=supported, draft="Entendi. " + INVITE)
        assert (r["action"], r["text"], r["outcome"], r["changes"]) == ("hold", PAUSE, "continue", [])


SHORT_YES = ["Sim", "S", "Ok", "Okay", "Claro", "Certo", "Beleza", "Uhum", "Aham", "Pode", "Pode sim."]
REPEATED = [{"role": "bot", "text": INVITE}, {"role": "user", "text": LONG_REFUSAL},
            {"role": "bot", "text": "Tudo bem. " + INVITE}]  # a repeated invitation, as before this fix


@pytest.mark.parametrize("message", SHORT_YES)
@pytest.mark.parametrize("kind", ["inconclusive", "discovery", "factual", "acknowledgement"])
def test_a_short_clear_yes_right_after_the_invitation_hands_off(message, kind):  # C61-32, D2 decided 22/12
    r = _turn(_invited(message), kind)
    assert (r["action"], r["outcome"]) == ("handoff", "escalate")
    assert r["state"] == NOTHING_WRITTEN and r["changes"] == [] and not r["acts"]


@pytest.mark.parametrize("message", SHORT_YES)
def test_a_short_yes_never_accepts_after_a_refusal_with_a_question_or_with_a_proven_impediment(message):
    r = _turn(_invited(message, history=REPEATED), "inconclusive", supported=False)  # QA defect 1
    assert r["action"] not in {"offer", "handoff"} and INVITE not in r["text"]
    r = _turn(_invited(message.rstrip(".") + "?"), "factual", supported=False)
    assert r["action"] != "handoff" and r["outcome"] == "continue"
    data = _invited(message)
    data["qualification"]["fit"] = "fail"
    data["qualification"]["fields"].insert(2, {"id": "age_eligible", "phase": "identificar", "required": True})
    data["qualification"]["known"].append({"id": "age_eligible", "value": False, "source": "customer"})
    assert _turn(data, "discovery", supported=False)["action"] != "handoff"


@pytest.mark.parametrize("message", ["Pode ser", "Talvez", "Acho que sim", "Acho que pode ser", "Não sei",
                                     "Sei lá", "Ok, obrigado"])
@pytest.mark.parametrize("kind", ["acceptance", "acknowledgement", "inconclusive", "factual"])
def test_pode_ser_a_hedge_or_another_brief_confirmation_never_accepts(message, kind):  # C61-32
    r = _turn(_invited(message), kind, supported=False)
    assert r["action"] not in {"offer", "handoff"} and r["outcome"] == "continue" and r["changes"] == []
    assert INVITE not in r["text"]


def test_a_short_yes_is_still_never_field_evidence():  # I13 unchanged by D2
    for word in ("Ok", "Beleza", "Pode", "Pode sim"):
        r = _turn(_intent_asked(word), "discovery", changes=[{"id": "intent", "op": "set", "value": "advance",
                                                              "quote": word}])
        assert r["changes"] == [] and r["action"] != "offer"


@pytest.mark.parametrize("message", [ACCEPTANCE, "Sim, pode encaminhar.", "Quero falar com a secretaria, sim."])
def test_an_acceptance_in_other_words_right_after_the_invitation_hands_off(message):  # C61-33
    r = _turn(_invited(message), "acceptance")
    assert (r["action"], r["outcome"]) == ("handoff", "escalate")
    assert r["state"] == NOTHING_WRITTEN and r["changes"] == [] and not r["acts"]


def test_the_same_words_with_another_label_or_without_adjacency_hand_off_nothing():  # C61-34, D9
    for kind in ("discovery", "factual", "inconclusive", "acknowledgement"):
        r = _turn(_invited(ACCEPTANCE), kind, supported=False)
        assert r["action"] not in {"offer", "handoff"} and INVITE not in r["text"]
    for history in (LATER, [{"role": "bot", "text": OLD_INVITE}], [{"role": "bot", "text": SUMMARY}]):
        r = _turn(_invited(ACCEPTANCE, history=history), "acceptance", supported=False)
        assert (r["action"], r["outcome"]) == ("hold", "continue") and INVITE not in r["text"]


@pytest.mark.parametrize("message", [ACCEPTANCE + " Tem estacionamento?", "Não precisa passar.",
                                     "Pode passar, mas acho que não agora."])
def test_an_acceptance_label_with_a_question_a_no_or_a_hedge_never_hands_off(message):  # C61-35
    r = _turn(_invited(message), "acceptance", supported=False)
    assert r["action"] not in {"offer", "handoff"} and r["outcome"] == "continue"


def test_an_acceptance_with_items_or_with_a_proven_impediment_never_hands_off():  # C61-36, I13, 249cfd3
    goal = {"kind": "goal", "value": "mudar de área", "source": "customer", "quote": "Pode passar"}
    r = _turn(_invited(ACCEPTANCE), "acceptance", facts=[goal], supported=False)
    assert r["action"] != "handoff" and r["state"] == NOTHING_WRITTEN
    data = _invited(ACCEPTANCE)
    data["qualification"]["fit"] = "fail"
    data["qualification"]["fields"].insert(2, {"id": "age_eligible", "phase": "identificar", "required": True})
    data["qualification"]["known"].append({"id": "age_eligible", "value": False, "source": "customer"})
    assert _turn(data, "acceptance", supported=False)["action"] != "handoff"


@pytest.mark.parametrize("message", ["Pode", "Sim", "Ok"])
def test_a_short_yes_whose_acceptance_label_carries_an_item_never_hands_off(message):  # C61-36, Codex P2 on #72
    goal = {"kind": "goal", "value": "mudar de área", "source": "customer", "quote": message}
    r = _turn(_invited(message), "acceptance", facts=[goal], supported=False)
    assert r["action"] != "handoff" and r["outcome"] == "continue" and r["state"] == NOTHING_WRITTEN


def test_acceptance_and_refusal_through_the_real_code_skip_the_directed_look_and_the_proof(monkeypatch):
    for label, message, action in (("acceptance", ACCEPTANCE, "handoff"), ("refusal", LONG_REFUSAL, "answer")):
        data = _invited(message)
        data["qualification"]["known"] = [k for k in data["qualification"]["known"] if k["id"] != "contact_name"]
        data["qualification"]["asked"] = ["contact_name"]
        extract = json.dumps({"facts": [], "changes": [], "clear": [], "kind": label, "age_rule": False})
        calls = _scripted(monkeypatch, [extract, _draft("Tudo bem, sem problema."),
                                        '{"supported":true,"asks_goal":false}'])
        out = json.loads(serialize(reason(ReasonRequest.model_validate(data), llm.llm_generate, llm.llm_verify,
                                          llm.llm_extract)))
        assert out["qualification_update"]["action"] == action and INVITE not in out["response_text"]
        assert len(calls) == (1 if label == "acceptance" else 3)  # no directed look and no proof


def test_the_extraction_prompt_carries_the_acceptance_and_refusal_labels():
    extraction = " ".join(llm._QUALIFICATION_EXTRACTION.split())
    assert "acceptance, refusal)" in extraction
    assert "a passagem do atendimento para a secretaria que a última mensagem do atendente propôs: acceptance" in (
        extraction)
    # Scoped to the invitation: an unscoped version pushed first messages with a condition to inconclusive.
    assert "Hesitação, dúvida ou condição diante desse convite não o aceitam nem recusam: inconclusive" in extraction


HANDED_OFF = [{"role": "bot", "text": "Que bom. " + INVITE}, {"role": "user", "text": "Sim"},
              {"role": "bot", "text": "Entendi seu pedido."}]  # _HANDOFF_TEXT, the escalate text


ROUTING = " Encaminhe pedidos de vagas à secretaria."  # a playbook routing rule


def _escalating(data, kind, topic=None):
    """The generator escalates (with a routing topic, it would be a `routing_rule` pending)."""
    def extract(req):
        req._qualification_proposal = TurnProposal(changes=[], clear=[], kind=kind, age_rule=False)
        return []

    def generate(req):
        return GeneratedTurn(response_text="Já passei, aguarde.", outcome=Outcome.ESCALATE,
                             **({"pending_topic": topic} if topic else {}))

    return json.loads(serialize(reason(ReasonRequest.model_validate(data), generate,
                                       lambda *_: ReplyReview(True, False), extract)))


@pytest.mark.parametrize("topic", [None, "Já passou pra secretaria?"])
@pytest.mark.parametrize("kind", ["factual", "inconclusive"])
def test_the_generators_escalate_right_after_the_handoff_text_never_hands_off_again(kind, topic):  # C61-37
    data = _invited("Já passou pra secretaria?", history=HANDED_OFF)
    data["playbook"] = (data.get("playbook") or "") + ROUTING  # the topic would pass the routing rule
    out = _escalating(data, kind, topic)
    assert (out["qualification_update"]["action"], out["outcome"]) == ("hold", "continue")
    assert out["response_text"] == NO_SAFE_INFO and out["pending"] is None  # draft and topic dropped (I2/I6)
    # An explicit human request is another path and still escalates.
    r = _turn(_invited("Quero falar com a secretaria.", history=HANDED_OFF), kind)
    assert (r["action"], r["outcome"]) == ("handoff", "escalate")


def test_a_routing_rule_pending_needs_a_routing_rule_in_the_playbook():  # C61-38
    data = full("Tem vaga na turma de quarta?", intent="considering")
    data["playbook"] = "Turmas: quarta 19h."  # no routing rule at all
    out = _escalating(data, "factual", "vagas na turma de quarta")
    assert out["outcome"] == "continue" and out["qualification_update"]["action"] != "handoff"
    assert out["pending"]["reason"] == "missing_source"
    data["playbook"] += ROUTING
    out = _escalating(data, "factual", "vagas na turma de quarta")
    assert out["outcome"] == "escalate" and out["pending"]["reason"] == "routing_rule"


# --- Advance with a record gap (D3, D5) ----------------------------------------------------------------------

@pytest.mark.parametrize("focus,declined", [(None, False), (None, True), ("contact_name", False)])  # C61-16/17/20
def test_advance_with_an_asked_or_declined_gap_hands_off_with_the_partial_record(focus, declined):
    r = _turn(_name_asked_unanswered("Gostei. Quero avançar.", focus=focus, declined=declined), "discovery",
              changes=ADVANCE, supported=False)
    assert (r["action"], r["outcome"]) == ("handoff", "escalate")
    assert [c["id"] for c in r["changes"]] == ["intent"] and not r["acts"]  # the name is never asked again


def test_advance_with_an_asked_age_requirement_hands_off_without_inferring_eligibility():  # C61-18
    data = full("Gostei. Quero avançar.", intent="research")
    q = data["qualification"]
    q["fields"].insert(2, {"id": "age_eligible", "phase": "identificar", "required": True})
    q.update(asked=["age_eligible"], fit="unknown")
    r = _turn(data, "discovery", changes=ADVANCE, supported=False)
    assert (r["action"], r["outcome"]) == ("handoff", "escalate")
    assert [c["id"] for c in r["changes"]] == ["intent"]


def test_advance_with_a_never_asked_required_item_still_asks_it_once():  # ponto sinalizado ao mantenedor
    data = _name_asked_unanswered("Gostei. Quero avançar.")
    data["qualification"]["asked"] = []
    r = _turn(data, "discovery", changes=ADVANCE, supported=False)
    assert (r["action"], r["text"]) == ("ask", "Como posso chamar você?")


@pytest.mark.parametrize("kind", ["factual", "inconclusive"])
def test_advance_with_a_gap_and_another_label_never_hands_off_on_its_own(kind):
    r = _turn(_name_asked_unanswered("Gostei. Quero avançar."), kind, changes=ADVANCE, supported=False)
    assert r["action"] == "hold" and r["outcome"] == "continue" and r["text"] == PAUSE


def test_advance_with_a_gap_and_a_question_answers_first():
    r = _turn(_name_asked_unanswered("Quero avançar. Quanto custa?"), "discovery", changes=ADVANCE, supported=False)
    assert r["outcome"] == "continue" and r["action"] != "handoff"


def test_advance_with_a_proven_impediment_stays_hold():  # C61-19
    data = _name_asked_unanswered("Gostei. Quero avançar.")
    data["qualification"]["fit"] = "fail"
    data["qualification"]["fields"].insert(2, {"id": "age_eligible", "phase": "identificar", "required": True})
    data["qualification"]["known"].append({"id": "age_eligible", "value": False, "source": "customer"})
    r = _turn(data, "discovery", changes=ADVANCE, supported=False)
    assert r["action"] == "hold" and r["outcome"] == "continue"


@pytest.mark.parametrize("message,changes", [("Sim", []), ("Quero avançar.", ADVANCE)])
def test_a_yes_to_the_invitation_with_a_proven_impediment_does_not_hand_off(message, changes):  # C61-19, 6.4
    data = _invited(message)
    data["qualification"]["fit"] = "fail"
    data["qualification"]["fields"].insert(2, {"id": "age_eligible", "phase": "identificar", "required": True})
    data["qualification"]["known"].append({"id": "age_eligible", "value": False, "source": "customer"})
    r = _turn(data, "discovery", changes=changes, supported=False)
    assert r["action"] != "handoff" and r["outcome"] == "continue"


# --- Decision 7 (I13): a bare confirmation is never evidence for a record field ---------------------------

INTENT_QUESTION = "Você está pesquisando, considerando as opções ou quer avançar agora?"  # catalog question


def _intent_asked(message):
    data = full(message, intent=None, history=[{"role": "bot", "text": INTENT_QUESTION}])
    data["qualification"].update(asked=["intent"], focus="intent")
    return data


@pytest.mark.parametrize("word", ["Sim", "Certo"])
def test_7_regression_affirmative_quotes_stay_refused(word):  # C61-25
    r = _turn(_intent_asked(word), "discovery",
              changes=[{"id": "intent", "op": "set", "value": "advance", "quote": word}])
    assert r["changes"] == []


@pytest.mark.parametrize("word", ["Isso", "Exatamente"])
def test_7_labelled_as_acknowledgement_the_confirmation_never_enters(word):
    r = _turn(_intent_asked(word), "acknowledgement",
              changes=[{"id": "intent", "op": "set", "value": "advance", "quote": word}])
    assert (r["action"], r["changes"], r["state"]) == ("hold", [], NOTHING_WRITTEN)


@pytest.mark.parametrize("word", ["Isso", "Isso mesmo", "Exatamente", "Obrigado"])
def test_7_a_bare_confirmation_never_enters_changes_whatever_the_label(word):  # C61-24
    # The closed class only refuses evidence (maintainer, 2026-12-22): the turn is a short courtesy, no question,
    # the field is not asked again and no draft can restate the refused value.
    r = _turn(_intent_asked(word), "discovery",
              changes=[{"id": "intent", "op": "set", "value": "advance", "quote": word}])
    assert (r["action"], r["text"], r["changes"], r["state"]) == ("hold", PAUSE, [], NOTHING_WRITTEN)
    assert not r["acts"]  # nothing generated, and the class never recognizes an acknowledgement


@pytest.mark.parametrize("message,quote", [("Sim", "Si"), ("Isso mesmo", "Isso"), ("Obrigado!", "Obrigado"),
                                           ("Não", "Nã")])
def test_7_a_partial_quote_of_a_brief_message_is_refused_too(message, quote):  # C61-28
    r = _turn(_intent_asked(message), "discovery",
              changes=[{"id": "intent", "op": "set", "value": "advance", "quote": quote}],
              facts=[{"kind": "goal", "value": "fazer faculdade", "source": "customer", "quote": quote}])
    assert r["changes"] == [] and r["state"] == NOTHING_WRITTEN and r["action"] == "hold"


def test_7_same_refusal_through_the_real_extraction_and_proof_code(monkeypatch):
    extract = json.dumps({"facts": [], "changes": [{"id": "intent", "op": "set", "value": "advance", "quote": "Isso"}],
                          "clear": [], "kind": "discovery", "age_rule": False})
    calls = _scripted(monkeypatch, [extract, '{"rejected":[],"kind_ok":true}'])  # the proof approves
    out = json.loads(serialize(reason(ReasonRequest.model_validate(_intent_asked("Isso")),
                                      llm.llm_generate, llm.llm_verify, llm.llm_extract)))
    assert out["qualification_update"]["changes"] == [] and out["response_text"] == PAUSE
    assert len(calls) == 2  # no directed look for a brief message, no generation


def test_7_a_declaration_with_content_still_counts():
    r = _turn(_intent_asked("Quero avançar"), "discovery",
              changes=[{"id": "intent", "op": "set", "value": "advance", "quote": "Quero avançar"}])
    assert [c["quote"] for c in r["changes"]] == ["Quero avançar"]
    r = _turn(_intent_asked("Isso, quero avançar"), "discovery",
              changes=[{"id": "intent", "op": "set", "value": "advance", "quote": "quero avançar"}])
    assert [c["quote"] for c in r["changes"]] == ["quero avançar"]


# --- D10 (I14): the v1 decision is logged without content ------------------------------------------------

def test_10_v1_logs_label_plan_and_fallback_without_content(caplog):  # C61-27
    with caplog.at_level(logging.INFO, logger="uvicorn.error.commercial_reasoner"):
        _turn(_paused_journey("Isso"), "inconclusive", supported=False)
        _turn(_invited("Sim"), "inconclusive")
    lines = [r.getMessage() for r in caplog.records]
    assert any("step=qualification" in line and "label=inconclusive plan=hold fallback=no_publishable_draft" in line
               for line in lines)
    assert any("step=qualification" in line and "plan=handoff fallback=-" in line for line in lines)
    assert not any("Isso" in line or "faculdade" in line or "Sim" in line for line in lines)
