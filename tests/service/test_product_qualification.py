"""Qualification v1 contract and controlled multi-turn decisions, no provider calls."""
import copy
import json
import re
from pathlib import Path

import pytest
from pydantic import ValidationError

from commercial_reasoner.service.contract import ReasonRequest, serialize
from commercial_reasoner.service.product_qualification import (
    Change, QualificationUpdate, TurnProposal, decide, project,
)
from commercial_reasoner.service.reasoning import reason, GeneratedTurn, ReplyReview

FIXTURE = json.loads((Path(__file__).parents[1] / "fixtures/qualification-v1.json").read_text())


def payload(message=None):
    data = copy.deepcopy(FIXTURE["request"])
    if message is not None:
        data["message"] = message
    return data


def run(data, changes=(), facts=(), *, kind="discovery", draft="Entendi.", age_rule=False,
        clear=(), supported=True, pending=None):
    request = ReasonRequest.model_validate(data)

    def extract(req):
        req._qualification_proposal = TurnProposal(
            changes=list(changes), kind=kind, age_rule=age_rule, clear=list(clear))
        return list(facts)

    def generate(req):
        return GeneratedTurn(response_text=draft, **({"pending_topic": pending} if pending else {}))

    return json.loads(serialize(reason(request, generate, lambda *_: ReplyReview(supported, False), extract)))


def test_shared_fixture():
    data = payload()
    out = run(data, FIXTURE["expected_update"]["changes"], [
        {"kind": "goal", "value": "trabalhar em uma oficina", "source": "customer",
         "quote": "Ela quer trabalhar em uma oficina."},
    ])
    assert out["qualification_update"] == FIXTURE["expected_update"]
    assert out["state_update"]["set"][0]["kind"] == "goal"
    assert out["response_text"].count("?") == 1
    assert "pessoa que vai estudar" in out["response_text"]
    assert out["stage"] == data["stage"]


@pytest.mark.parametrize("mutate", [
    lambda d: d.update(qualification=None),
    lambda d: d["qualification"].update(version=True),
    lambda d: d["qualification"].update(version=2),
    lambda d: d["qualification"].update(focus="contact_name"),
    lambda d: d["qualification"].pop("focus"),
    lambda d: d["qualification"]["fields"][1].update(when=None),
    lambda d: d["qualification"]["fields"][1].update(when={"field": "contact_name", "equals": "self"}),
    lambda d: d["qualification"]["fields"][1].update(required="true"),
    lambda d: d["qualification"]["fields"][1].update(id="age_eligible", required=False),
    lambda d: d["qualification"]["fields"][1].update(phase="entrada"),
    lambda d: d["qualification"]["known"].append({"id":"contact_name","value":"Outra","source":"customer"}),
    lambda d: d["qualification"]["asked"].append("contact_name"),
    lambda d: d["qualification"]["declined"].append("beneficiary"),
    lambda d: d["qualification"].update(extra="x"),
    lambda d: d.pop("history"),
    lambda d: d.pop("playbook"),
    lambda d: d.update(contact_context=None),
    lambda d: d.update(history=[{"role":"user","text":"x"}] * 7),
    lambda d: d["commercial_state"]["interest"].update(course=" "),
])
def test_request_shape(mutate):
    data = payload()
    mutate(data)
    with pytest.raises(ValidationError):
        ReasonRequest.model_validate(data)


@pytest.mark.parametrize("change", [
    {"id":"contact_name","op":"set","value":" ","quote":"x"},
    {"id":"beneficiary","op":"set","value":"self","quote":" "},
    {"id":"student_age","op":"set","value":True,"quote":"x"},
    {"id":"age_eligible","op":"set","value":1,"quote":"x"},
    {"id":"intent","op":"clear","value":None,"quote":"x"},
    {"id":"goal","op":"set","value":"x","quote":"x"},
])
def test_change_shape(change):
    with pytest.raises(ValidationError):
        Change.model_validate(change)


def minimal(message):
    data = payload(message)
    q = data["qualification"]
    q.update(
        phases=[q["phases"][0], q["phases"][1], *q["phases"][-2:]],
        fields=[q["fields"][0], {**q["fields"][-1], "phase": "identificar"}],
        known=[], asked=[], focus=None, declined=[], fit="pass",
    )
    return data


def test_minimal_policy_reaches_closer_same_turn():
    out = run(minimal("É para mim e quero avançar."), [
        {"id":"beneficiary","op":"set","value":"self","quote":"É para mim"},
        {"id":"intent","op":"set","value":"advance","quote":"quero avançar"},
    ], [{"kind":"goal","source":"customer","value":"avançar","quote":"quero avançar"}])
    assert out["qualification_update"]["action"] == "offer"
    assert out["qualification_update"]["phase"] == "proposta"
    assert out["state_update"] == {"set": [], "clear": []}
    assert out["response_text"].count("?") == 1


def test_research_is_not_closer():
    data = minimal("É para mim. Só estou pesquisando.")
    out = run(data, [
        {"id":"beneficiary","op":"set","value":"self","quote":"É para mim."},
        {"id":"intent","op":"set","value":"research","quote":"Só estou pesquisando."},
    ])
    assert out["qualification_update"]["action"] == "pause"
    assert out["qualification_update"]["phase"] == "identificar"
    assert "?" not in out["response_text"]


def test_direct_question_with_focus_and_knowledge():
    data = payload("Quanto tempo dura o curso?")
    data["knowledge"] = [{"id":"9001","revision":"2026-12-01T12:00:00.000000Z",
                          "question":"Quanto tempo dura o curso?", "answer":"Dura 16 semanas."}]
    out = run(data, kind="factual", draft="Dura 16 semanas.")
    assert out["qualification_update"]["action"] == "answer"
    assert out["qualification_update"]["target"] is None
    assert out["qualification_update"]["changes"] == []


def test_focus_blocks_another_question():
    out = run(payload("Entendi."))
    assert out["qualification_update"]["action"] == "answer"
    assert "?" not in out["response_text"]


def test_rejected_draft_with_a_question_in_the_message_uses_hold_and_keeps_independent_evidence():
    # Protects: a vetoed draft never leaves, and a customer question is never answered by the catalog
    # question. (With only a declaration and no question the engine's own question may leave: see below.)
    data = payload(FIXTURE["request"]["message"] + " Quanto dura o curso?")
    out = run(data, FIXTURE["expected_update"]["changes"], supported=False)
    assert out["qualification_update"]["action"] == "hold"
    assert out["qualification_update"]["changes"] == FIXTURE["expected_update"]["changes"]
    assert "?" not in out["response_text"]
    assert "equipe" not in out["response_text"]


def test_rejected_draft_after_a_declaration_without_question_keeps_the_planned_ask_without_the_draft():
    out = run(payload(), FIXTURE["expected_update"]["changes"], supported=False, draft="Texto vetado.")
    assert out["qualification_update"]["action"] == "ask"
    assert out["qualification_update"]["changes"] == FIXTURE["expected_update"]["changes"]
    assert "vetado" not in out["response_text"] and out["response_text"].count("?") == 1


def test_unverified_quote_is_discarded():
    out = run(payload("Olá"), FIXTURE["expected_update"]["changes"])
    assert out["qualification_update"]["action"] == "hold"
    assert out["qualification_update"]["changes"] == []


def test_direct_human_request_is_handoff_without_receipt_claim():
    data = payload("Quero falar com uma pessoa.")
    out = run(data)
    assert out["outcome"] == "escalate"
    assert out["qualification_update"]["action"] == "handoff"
    assert out["qualification_update"]["phase"] == "passagem"
    assert "encaminhei" not in out["response_text"].lower()


def test_missing_source_holds_and_preserves_topic():
    out = run(payload("Qual a duração do curso?"), kind="factual", draft="", pending="duração")
    assert out["qualification_update"]["action"] == "hold"
    assert out["pending"]["topic"] == "duração"
    assert "?" not in out["response_text"]


def test_recommendation_targets_schedule_not_earliest_missing_name():
    data = payload("Qual turma combina comigo?")
    data["qualification"].update(known=[{"id":"beneficiary","value":"self","source":"customer"}],
                                 asked=[], focus=None)
    out = run(data, kind="recommendation")
    assert out["qualification_update"]["phase"] == "identificar"
    assert out["qualification_update"]["target"] == "schedule_preference"


def test_old_scope_never_enters_generation_after_beneficiary_conflict():
    data = payload("Agora é para mim.")
    data["qualification"].update(known=[{"id":"beneficiary","value":"other","source":"customer"}],
                                 asked=[], focus=None)
    out = run(data, [{"id":"beneficiary","op":"set","value":"self","quote":"é para mim."}])
    assert out["qualification_update"]["action"] == "clarify"
    assert out["qualification_update"]["changes"] == []
    assert out["state_update"] == {"set": [], "clear": []}


def test_age_false_counts_but_blocks_offer():
    data = minimal("Tenho 14 anos.")
    q = data["qualification"]
    q["fields"].insert(1, {"id":"age_eligible","phase":"identificar","required":True})
    q.update(known=[{"id":"beneficiary","value":"self","source":"customer"},
                    {"id":"intent","value":"advance","source":"customer"}], fit="unknown")
    out = run(data, [{"id":"age_eligible","op":"set","value":False,"quote":"Tenho 14 anos."}], age_rule=True)
    assert out["qualification_update"]["action"] == "hold"
    assert out["qualification_update"]["changes"][0]["value"] is False


def test_decline_preserves_missing_and_blocks_repetition():
    data = minimal("Prefiro não dizer.")
    data["qualification"].update(asked=["beneficiary"], focus="beneficiary")
    out = run(data, [{"id":"beneficiary","op":"decline","quote":"Prefiro não dizer."}])
    assert out["qualification_update"]["action"] == "pause"
    assert "value" not in out["qualification_update"]["changes"][0]


def test_projection_counts_unique_evidence_and_invalidates_fit_on_schedule_change():
    request = ReasonRequest.model_validate(payload())
    q = request.qualification
    p = project(q)
    assert (p.covered, p.total) == (1, 5)
    assert p.focus == "beneficiary"
    assert decide(q, p, discovery=True).action == "answer"
    after = project(q, changes=[Change.model_validate(FIXTURE["expected_update"]["changes"][0])])
    assert (after.covered, after.total) == (2, 5)
    assert after.focus is None
    assert after.fit == "unknown"


def test_callback_absent_in_legacy_and_present_in_stub_v1():
    data = payload()
    assert "qualification_update" in json.loads(serialize(reason(ReasonRequest.model_validate(data))))
    del data["qualification"]
    assert "qualification_update" not in json.loads(serialize(reason(ReasonRequest.model_validate(data))))


@pytest.mark.parametrize("field,value", [("version", True), ("action", "ask"), ("target", "intent")])
def test_invalid_update(field, value):
    data = {**FIXTURE["expected_update"], "action":"hold", "target":None, field:value}
    with pytest.raises(ValidationError):
        QualificationUpdate.model_validate(data)


def test_age_rule_and_bare_yes_are_not_guessed():
    data = minimal("Sim")
    data["qualification"].update(asked=["beneficiary"], focus="beneficiary")
    out = run(data, kind="discovery")
    assert out["qualification_update"]["action"] == "hold"
    assert out["qualification_update"]["changes"] == []


def test_real_http_path_rejects_duplicate_and_null_before_work(monkeypatch):
    import importlib
    from fastapi.testclient import TestClient
    from commercial_reasoner.service.contract import sign

    module = importlib.import_module("commercial_reasoner.service.app")
    monkeypatch.setenv("LATE_WEBHOOK_SECRET", "callback-secret")
    monkeypatch.setenv("LATE_ENGINE_INGRESS_SECRET", "ingress-secret")
    called = []

    async def deliver(raw, signature):
        called.append(json.loads(raw))
        assert sign(raw, "callback-secret") == signature

    monkeypatch.setattr(module, "_deliver", deliver)
    client = TestClient(module.app)

    def post(raw):
        return client.post("/reason", content=raw, headers={"Webhook-Signature": sign(raw, "ingress-secret")})

    raw = json.dumps(payload(), ensure_ascii=False, separators=(",", ":")).encode()
    repeated = raw.replace(b'"scope":"s1"', b'"scope":"s1","scope":"s2"')
    assert post(repeated).status_code == 422
    assert post(json.dumps({**payload(), "qualification":None}).encode()).status_code == 422
    assert not called
    assert post(raw).status_code == 202
    assert called[0]["qualification_update"]["scope"] == "s1"
    assert called[0]["qualification_update"]["action"] == "hold"

    def fail(*_):
        raise RuntimeError("fake provider exception")

    monkeypatch.setattr(module.reasoning, "reason", fail)
    assert post(raw).status_code == 202
    assert called[-1]["qualification_update"]["action"] == "hold"
    assert called[-1]["state_update"] == {"set": [], "clear": []}


def test_llm_path_shares_verified_projection_with_generation_and_review(monkeypatch):
    from commercial_reasoner.service import llm
    calls = []
    proposal = {
        "changes": FIXTURE["expected_update"]["changes"],
        "facts": [{"kind":"goal","source":"customer","value":"trabalhar em uma oficina",
                   "quote":"Ela quer trabalhar em uma oficina."}],
        "clear": [], "kind":"discovery", "age_rule":False,
    }
    replies = iter([
        json.dumps(proposal), '{"rejected":[],"kind_ok":true}',
        '{"response_text":"Entendi, Lia.","technique":"SPIN","outcome":"continue","commitment_category":null}',
        '{"supported":true,"asks_goal":false}',
    ])

    async def fake_provider(_req, messages, **_kwargs):
        calls.append(messages)
        return next(replies)

    monkeypatch.setattr(llm, "_provider_request", fake_provider)
    req = ReasonRequest.model_validate(payload())
    output = json.loads(serialize(reason(req, llm.llm_generate, llm.llm_verify, llm.llm_extract)))
    assert output["qualification_update"] == FIXTURE["expected_update"]
    assert len(calls) == 4
    assert "schedule_preference" in calls[2][0]["content"]
    review_data = json.loads(calls[3][-1]["content"])
    assert review_data["qualification_profile"]["confirmed"]["goal"] == "trabalhar em uma oficina"
    # The question comes after the draft: the reviewer judges the draft as an answer, or it misses the question.
    assert (review_data["qualification_plan"]["action"], review_data["qualification_plan"]["target"]) == ("answer", None)
    assert output["response_text"].startswith(review_data["draft"] + " ")  # only the fixed question is added


def test_extension_utf8_budget_and_no_truncation():
    data = copy.deepcopy(FIXTURE["expected_update"])
    data["changes"] = [
        {"id": field, "op": "decline", "quote": "😀" * 300}
        for field in ("beneficiary", "contact_name", "student_name", "age_eligible",
                      "student_age", "payer", "intent", "goal", "experience")
    ]
    with pytest.raises(ValidationError, match="8 KiB"):
        QualificationUpdate.model_validate(data)
    data["changes"] = data["changes"][:1]
    assert QualificationUpdate.model_validate(data).changes[0].quote == "😀" * 300


NIGHT = {"kind": "schedule_preference", "value": "à noite", "source": "customer",
         "evidence": {"where": "current_conversation", "quote": "À noite.", "on": "2026-12-18"}}
SATURDAY = {**NIGHT, "value": "sábado de manhã",
            "evidence": {**NIGHT["evidence"], "quote": "Agora só posso sábado de manhã."}}


def age_data(age_field="student_age", age=14, *, fit="fail", schedule=NIGHT, revision="r7",
             beneficiary=True, message="Agora ela só pode sábado de manhã."):
    """Common fixture policy plus one published age requirement; contact name absent."""
    data = payload(message)
    q = data["qualification"]
    q["fields"].insert(5, {"id": age_field, "phase": "compatibilidade", "required": True})
    known = [{"id": "beneficiary", "value": "other", "source": "customer"}] if beneficiary else []
    if age is not None:
        known.append({"id": age_field, "value": age, "source": "customer"})
    q.update(known=known, asked=[], focus=None, fit=fit, revision=revision)
    data["commercial_state"]["facts"] = [schedule] if schedule else []
    return data


def age_profile(*args, **kwargs):
    return ReasonRequest.model_validate(age_data(*args, **kwargs))


def turn(request, changes=(), facts=None, touched=()):
    """Project as reasoning does: verified changes, current facts and changed kinds."""
    q = request.qualification
    facts = request.commercial_state.facts if facts is None else facts
    p = project(q, facts, [Change.model_validate(c) for c in changes], changed_kinds=touched)
    return p, decide(q, p, discovery=True)


def fact(data):
    return ReasonRequest.model_validate({**payload(), "commercial_state": {
        "interest": {"course": "x"}, "facts": [data]}}).commercial_state.facts[0]


@pytest.mark.parametrize("age_field,age", [("student_age", 14), ("age_eligible", False)])
def test_schedule_correction_keeps_independent_age_impediment_review_p2(age_field, age):
    # Review P2 (#43): only the schedule changed; the age verdict did not.
    request = age_profile(age_field, age)
    p, plan = turn(request, facts=[fact(SATURDAY)], touched={"schedule_preference"})
    assert p.fit == "fail"
    assert "contact_name" in p.eligible
    assert (plan.action, plan.target, plan.phase) == ("hold", None, "identificar")


def test_age_correction_keeps_independent_schedule_impediment_review_p2():
    request = age_profile(age=14)
    change = {"id": "student_age", "op": "set", "value": 19, "quote": "Ela tem 19 anos."}
    p, plan = turn(request, [change])
    assert (p.fit, plan.action, plan.target) == ("fail", "hold", None)


@pytest.mark.parametrize("changes,schedule,facts,touched", [
    # Real correction of the only proven impediment, in each direction.
    ([{"id": "student_age", "op": "set", "value": 19, "quote": "Ela tem 19 anos."}], None, [], ()),
    ([], NIGHT, [SATURDAY], {"schedule_preference"}),
    # Clearing the age evidence leaves nothing that proves a fail.
    ([{"id": "student_age", "op": "clear", "quote": "Errei a idade."}], None, [], ()),
    # A new beneficiary invalidates every dimension tied to the student.
    ([{"id": "beneficiary", "op": "set", "value": "other", "quote": "É para minha filha."}],
     NIGHT, [NIGHT], ()),
])
def test_correcting_the_only_impediment_invalidates_fit_and_allows_one_question(
        changes, schedule, facts, touched):
    age = None if (schedule and not changes) else 14
    request = age_profile(age=age, schedule=schedule,
                          beneficiary=not changes or changes[0]["id"] != "beneficiary")
    p, plan = turn(request, changes, [fact(f) for f in facts], set(touched))
    assert p.fit == "unknown"
    assert (plan.action, plan.target) == ("ask", "contact_name")


@pytest.mark.parametrize("fit,revision", [("unknown", "r7"), ("unknown", "r8"), ("pass", "r8")])
def test_age_without_published_rule_or_after_offer_revision_is_never_inferred_as_fail(fit, revision):
    # No global minimum in the engine: a declared age alone never proves an impediment.
    request = age_profile(age=14, fit=fit, revision=revision)
    p, plan = turn(request)
    assert (p.fit, plan.action, plan.target) == (fit, "ask", "contact_name")
    p, plan = turn(request, facts=[fact(SATURDAY)], touched={"schedule_preference"})
    assert (p.fit, plan.action, plan.target) == ("unknown", "ask", "contact_name")


def test_reason_holds_without_question_after_schedule_correction_with_age_impediment():
    out = run(age_data(age=14), facts=[{"kind": "schedule_preference", "value": "sábado de manhã",
                            "source": "customer", "quote": "Agora ela só pode sábado de manhã."}])
    update = out["qualification_update"]
    assert (update["action"], update["target"], update["changes"]) == ("hold", None, [])
    assert "?" not in out["response_text"]
    assert out["state_update"]["set"][0]["value"] == "sábado de manhã"


# Anexos A/B/C também valem no caminho v1.
CHOICE = {"kind": "class_choice", "value": "turma de sábado de manhã", "source": "customer",
          "evidence": {"where": "current_conversation", "quote": "Escolho a de sábado de manhã.",
                       "on": "2026-12-18"}}
RETRACTION = "Calma, eu ainda não escolhi nenhuma turma."


def known_self(message, facts=(), **extra):
    data = payload(message)
    data["qualification"].update(
        known=[*data["qualification"]["known"], {"id": "beneficiary", "value": "self", "source": "customer"}],
        asked=[], focus=None)
    data["commercial_state"]["facts"] = list(facts)
    data.update(extra)
    return data


@pytest.mark.parametrize("message,accepted", [
    ("Escolho a turma de sábado de manhã.", True),
    ("Escolhi a turma de quarta.", False),  # valor diverge da turma aceita
    ("Só posso estudar no sábado de manhã.", False),  # disponibilidade não é escolha
])
def test_v1_choice_requires_acceptance_annex_b(message, accepted):
    data = known_self(message, history=[{"role": "bot", "text": "Recomendo a turma de sábado de manhã."}])
    value = "turma de sábado de manhã"
    out = run(data, facts=[{"kind": "class_choice", "value": value, "source": "customer",
                            "quote": message}], kind="factual")
    assert [f["value"] for f in out["state_update"]["set"]] == ([value] if accepted else [])


@pytest.mark.parametrize("clear", [[], ["class_choice"]])
def test_v1_explicit_retraction_clears_only_the_choice_annex_c(clear):
    out = run(known_self(RETRACTION, [NIGHT, CHOICE]), kind="factual", clear=clear)
    assert out["state_update"] == {"set": [], "clear": ["class_choice"]}
    assert out["qualification_update"]["action"] == "answer"


def test_v1_choice_clear_without_retraction_in_message_is_rejected_annex_c():
    out = run(known_self("Qual turma combina comigo?", [NIGHT, CHOICE]), kind="recommendation",
              clear=["class_choice"])
    assert out["state_update"] == {"set": [], "clear": []}
    assert out["qualification_update"]["action"] == "hold"


DURATION = "Quanto tempo dura o curso?"


def test_v1_missing_duration_after_two_vetoes_is_a_pending_without_promise_annex_a():
    out = run(known_self(DURATION, playbook="", knowledge=[]), kind="factual", supported=False)
    assert out["pending"] == {"topic": DURATION.rstrip("?"), "reason": "missing_source"}
    assert out["response_text"] == "Ainda não tenho a duração confirmada para este curso."
    assert (out["qualification_update"]["action"], out["outcome"]) == ("hold", "continue")


@pytest.mark.parametrize("playbook,knowledge", [
    ("O curso dura 16 semanas.", []),  # indício na fonte: dois vetos não provam a falta
    ("", None),  # sem consulta à base, nada comprova a lacuna
])
def test_v1_two_vetoes_do_not_prove_a_missing_duration_annex_a(playbook, knowledge):
    extra = {"playbook": playbook, **({"knowledge": knowledge} if knowledge is not None else {})}
    out = run(known_self(DURATION, **extra), kind="factual", supported=False)
    assert out["pending"] is None
    assert "?" not in out["response_text"]


def test_v1_generator_topic_on_duration_with_source_hint_is_not_a_pending_annex_a():
    out = run(known_self(DURATION, playbook="O curso dura 16 semanas.", knowledge=[]),
              kind="factual", draft="", pending="duração do curso")
    assert out["pending"] is None
    assert out["qualification_update"]["action"] == "hold"


def test_v1_best_class_uses_schedule_comparison_in_generation_and_review(monkeypatch):
    from commercial_reasoner.service import llm
    calls = []
    replies = iter([
        json.dumps({"changes": [], "facts": [], "clear": [], "kind": "recommendation", "age_rule": False}),
        '{"response_text":"A turma de sábado de manhã combina com sua rotina.","technique":"SPIN",'
        '"outcome":"continue","commitment_category":null}',
        '{"supported":true,"asks_goal":false}',
    ])

    async def fake_provider(_req, messages, **_kwargs):
        calls.append(messages)
        return next(replies)

    monkeypatch.setattr(llm, "_provider_request", fake_provider)
    data = known_self("Qual turma combina comigo agora?", [SATURDAY])
    out = json.loads(serialize(reason(ReasonRequest.model_validate(data),
                                      llm.llm_generate, llm.llm_verify, llm.llm_extract)))
    assert len(calls) == 3  # an empty proposal has nothing to prove
    assert "horários do playbook" in " ".join(m["content"] for m in calls[1] if m["role"] == "system")
    assert "indicação de horário" in calls[2][0]["content"]
    assert out["state_update"] == {"set": [], "clear": []}  # recomendação não é escolha
    assert out["qualification_update"]["target"] != "schedule_preference"


@pytest.mark.parametrize("review", [ReplyReview(False, False), None])
def test_v1_close_survives_a_rejected_or_unreviewed_draft_review_p2(review):
    from commercial_reasoner.service.contract import Outcome
    request = ReasonRequest.model_validate(known_self("Obrigado, era só isso."))
    out = json.loads(serialize(reason(
        request, lambda _req: GeneratedTurn(response_text="Até logo, Lia!", outcome=Outcome.CLOSE),
        lambda *_: review, lambda req: setattr(req, "_qualification_proposal", TurnProposal(
            changes=[], clear=[], kind="factual", age_rule=False)) or [])))
    assert out["outcome"] == "close"
    assert (out["qualification_update"]["action"], out["qualification_update"]["target"]) == ("answer", None)
    assert "Até logo" not in out["response_text"] and "?" not in out["response_text"]


# --- Matriz 6.2 (C3): guardas determinísticas com provedor falso -----------------
GOAL = {"kind": "goal", "value": "mudar de área", "source": "customer",
        "evidence": {"where": "current_conversation", "quote": "Quero mudar de área.", "on": "2026-12-18"}}
INVITE = "Quer receber os valores?"


def full(message, intent="research", facts=(GOAL, NIGHT), **extra):
    """Ficha 5/5 da política comum: nome verificado, para si, objetivo, horário e intenção."""
    data = known_self(message, facts, **extra)
    if intent:
        data["qualification"]["known"].append({"id": "intent", "value": intent, "source": "customer"})
    data["qualification"]["fit"] = "pass"
    return data


def call(data, *, changes=(), facts=(), kind="factual", draft="Entendi.", pending=None,
         generate=None, review=True):
    request = ReasonRequest.model_validate(data)

    def extract(req):
        req._qualification_proposal = TurnProposal(changes=list(changes), clear=[], kind=kind, age_rule=False)
        return list(facts)

    def default(_req):
        return GeneratedTurn(response_text=draft, **({"pending_topic": pending} if pending else {}))

    return json.loads(serialize(reason(request, generate or default,
                                       lambda *_: ReplyReview(review, False), extract)))


def _no_generation(_req):
    pytest.fail("a consulta da própria decisão dispensa geração e revisão")


def test_v1_choice_status_without_choice_is_deterministic_annex_c():
    out = call(known_self("Eu já escolhi alguma turma?", [NIGHT]), generate=_no_generation)
    assert out["response_text"] == "Não tenho registro de uma turma escolhida por você."
    update = out["qualification_update"]
    assert (update["action"], update["target"], update["changes"]) == ("answer", None, [])
    assert out["state_update"] == {"set": [], "clear": []}


def test_v1_choice_status_with_a_choice_is_answered_from_the_state():
    out = call(known_self("Eu já escolhi alguma turma?", [NIGHT, CHOICE]), draft="Sim, a de sábado.")
    assert out["response_text"].startswith("Sim, a de sábado. ")


def test_v1_retraction_and_research_reply_without_generation_annex_c():
    message = RETRACTION + " Estou apenas pesquisando."
    out = call(known_self(message, [NIGHT, CHOICE]), generate=_no_generation,
               changes=[{"id": "intent", "op": "set", "value": "research", "quote": "Estou apenas pesquisando."}])
    assert out["response_text"] == "Entendi. Você ainda não escolheu uma turma."
    assert out["state_update"] == {"set": [], "clear": ["class_choice"]}
    assert out["qualification_update"]["action"] == "pause"


@pytest.mark.parametrize("reply", ["Pode ser.", "Ok", "Talvez", "Acho que sim.", "Uhum"])
def test_v1_ambiguous_reply_never_confirms_a_field(reply):
    data = known_self(reply)
    data["qualification"].update(asked=["intent"], focus="intent")
    out = call(data, changes=[{"id": "intent", "op": "set", "value": "advance", "quote": reply}],
               facts=[{"kind": "goal", "value": "x", "source": "customer", "quote": reply}], kind="discovery")
    assert out["qualification_update"]["changes"] == []
    assert out["qualification_update"]["action"] == "hold"
    assert out["state_update"] == {"set": [], "clear": []}


@pytest.mark.parametrize("reply", ["Sim", "Pode ser."])
@pytest.mark.parametrize("adjacent,action", [(True, "answer"), (False, "hold")])
def test_v1_affirmative_only_authorizes_information_after_a_delivered_invite_j6(reply, adjacent, action):
    history = [{"role": "bot", "text": INVITE}] if adjacent else [
        {"role": "bot", "text": INVITE}, {"role": "user", "text": "Antes, onde fica a escola?"}]
    out = call(known_self(reply, history=history))
    assert out["qualification_update"]["action"] == action
    assert out["qualification_update"]["changes"] == []


def test_v1_correction_replaces_and_retraction_reopens_without_restoring():
    replaced = call(full("Na verdade quero avançar agora.", intent="research"),
                    changes=[{"id": "intent", "op": "set", "value": "advance", "quote": "quero avançar agora"}],
                    kind="discovery")
    assert replaced["qualification_update"]["changes"][0]["value"] == "advance"
    assert replaced["qualification_update"]["action"] == "offer"

    data = full("Ainda não sei meu objetivo.")
    request = ReasonRequest.model_validate(data)
    q = request.qualification
    before = project(q, request.commercial_state.facts)
    after = project(q, [NIGHT_FACT for NIGHT_FACT in request.commercial_state.facts if NIGHT_FACT.kind != "goal"],
                    changed_kinds={"goal"})
    assert (before.covered, after.covered) == (5, 4)
    assert "goal" in after.missing and "goal" not in after.confirmed


def test_v1_decline_blocks_until_explicit_reopen():
    data = known_self("Pode perguntar meu objetivo de novo.")
    data["qualification"]["declined"] = ["goal"]
    paused = call({**copy.deepcopy(data), "message": "Quanto custa?"}, kind="discovery")
    assert paused["qualification_update"]["action"] == "pause"
    reopened = call(data, changes=[{"id": "goal", "op": "reopen", "quote": "Pode perguntar meu objetivo de novo."}],
                    kind="discovery")
    assert (reopened["qualification_update"]["action"], reopened["qualification_update"]["target"]) == ("ask", "goal")


@pytest.mark.parametrize("quote,kind,accepted", [
    ("Ela quer trabalhar em uma clínica.", "goal", True),
    ("Quero trabalhar em uma clínica.", "goal", False),  # objetivo da mãe, não da filha
    ("Ela só pode estudar à noite.", "schedule_preference", True),
    ("Eu trabalho de dia e só posso à noite.", "schedule_preference", False),  # escala da mãe
])
def test_v1_student_facts_need_the_student_as_subject(quote, kind, accepted):
    message = "É para minha filha. " + quote
    out = call(payload(message), changes=FIXTURE["expected_update"]["changes"],
               facts=[{"kind": kind, "value": "x clínica noite", "source": "customer", "quote": quote}],
               kind="discovery")
    assert [f["kind"] for f in out["state_update"]["set"]] == ([kind] if accepted else [])
    assert out["qualification_update"]["changes"] == FIXTURE["expected_update"]["changes"]


@pytest.mark.parametrize("message,change,accepted", [
    ("Ela tem 17 anos.", {"id": "student_age", "op": "set", "value": 17}, True),
    ("Eu tenho 40 anos.", {"id": "student_age", "op": "set", "value": 40}, False),
    ("Minha filha se chama Ana.", {"id": "contact_name", "op": "set", "value": "Ana"}, False),
    ("Me chamo Lia.", {"id": "contact_name", "op": "set", "value": "Lia"}, True),
])
def test_v1_contact_and_student_authorship(message, change, accepted):
    data = age_data(age=None, fit="unknown", schedule=None, message=message)
    change = {**change, "quote": message}
    out = call(data, changes=[change], kind="discovery")
    assert out["qualification_update"]["changes"] == ([change] if accepted else [])


def test_v1_bot_text_and_recommendation_never_become_customer_declarations():
    data = known_self("Prefiro estudar no sábado.",
                      history=[{"role": "bot", "text": "Recomendo a turma de quarta à noite."}])
    out = call(data, facts=[
        {"kind": "schedule_preference", "value": "quarta à noite", "source": "customer",
         "quote": "Recomendo a turma de quarta à noite."},
        {"kind": "class_choice", "value": "turma de quarta à noite", "source": "customer",
         "quote": "Recomendo a turma de quarta à noite."},
    ], changes=[{"id": "intent", "op": "set", "value": "advance", "quote": "Recomendo a turma"}])
    assert out["state_update"] == {"set": [], "clear": []}
    assert out["qualification_update"]["changes"] == []


def test_v1_reply_drops_promises_and_keeps_the_limit():
    out = call(known_self("Onde fica a escola?"),
               draft="Fica no centro. Vou encaminhar sua dúvida para a equipe e retorno em breve.")
    assert out["response_text"].startswith("Fica no centro. ") and "equipe" not in out["response_text"]
    assert (out["qualification_update"]["action"], out["pending"]) == ("ask", None)


def test_v1_factual_doubt_is_answered_before_the_next_open_question():
    out = call(known_self("Onde fica a escola?"), draft="Fica no centro.")
    assert (out["qualification_update"]["action"], out["qualification_update"]["target"]) == ("ask", "goal")
    assert out["response_text"].startswith("Fica no centro. ") and out["response_text"].count("?") == 1


@pytest.mark.parametrize("age_rule,action,target", [(True, "ask", "student_age"), (False, "hold", None)])
def test_v1_age_question_targets_age_only_with_a_published_rule(age_rule, action, target):
    data = age_data(age=None, fit="unknown", schedule=None, message="Minha filha tem idade para o curso")
    request = ReasonRequest.model_validate(data)

    def extract(req):
        req._qualification_proposal = TurnProposal(changes=[], clear=[], kind="age_question", age_rule=age_rule)
        return []

    out = json.loads(serialize(reason(request, lambda _r: GeneratedTurn(response_text="Vou conferir."),
                                      lambda *_: ReplyReview(True, False), extract)))
    assert (out["qualification_update"]["action"], out["qualification_update"]["target"]) == (action, target)
    assert out["response_text"].count("?") == (1 if action == "ask" else 0)


def test_v1_answer_to_the_focus_closes_it_and_never_chooses_a_class_j1():
    data = known_self("À noite.")
    data["qualification"].update(asked=["schedule_preference"], focus="schedule_preference")
    out = call(data, facts=[{"kind": "schedule_preference", "value": "à noite", "source": "customer",
                             "quote": "À noite."}], kind="discovery")
    assert [f["kind"] for f in out["state_update"]["set"]] == ["schedule_preference"]
    assert out["qualification_update"]["target"] not in {"schedule_preference", None}


def test_v1_schedule_correction_keeps_coverage_and_blocks_offer_j2():
    out = call(full("Agora só posso sábado de manhã.", intent="advance"), kind="discovery",
               facts=[{"kind": "schedule_preference", "value": "sábado de manhã", "source": "customer",
                       "quote": "Agora só posso sábado de manhã."}])
    assert [f["value"] for f in out["state_update"]["set"]] == ["sábado de manhã"]
    assert out["qualification_update"]["action"] != "offer"
    assert out["qualification_update"]["phase"] == "compatibilidade"


@pytest.mark.parametrize("message,intent,outcome,action", [
    ("Só estou pesquisando.", "research", "continue", "pause"),
    ("Quero me matricular.", None, "escalate", "handoff"),  # pedido direto, ficha incompleta
    ("Pode me explicar mais sobre o curso?", "advance", "continue", "offer"),
])
def test_v1_full_profile_research_enrollment_and_proposal_j3_q4(message, intent, outcome, action):
    out = call(full(message, intent=intent), kind="discovery", draft="O curso tem aulas práticas.")
    assert (out["outcome"], out["qualification_update"]["action"]) == (outcome, action)
    if action == "handoff":
        assert out["qualification_update"]["phase"] == "passagem"
        assert "matriculad" not in out["response_text"].lower()


def test_v1_missing_source_holds_even_in_closer_j5():
    out = call(full("Quanto tempo dura o curso e quando começa?", intent="advance"), kind="discovery",
               draft="", pending="duração")
    assert (out["qualification_update"]["action"], out["pending"]["reason"]) == ("hold", "missing_source")
    assert "?" not in out["response_text"]


def test_v1_clarify_never_reaches_generation_or_review(monkeypatch):
    from commercial_reasoner.service import llm
    calls = []
    replies = iter([json.dumps({"changes": [], "facts": [], "clear": [], "kind": "clarify",
                                "age_rule": False})])

    async def fake_provider(_req, messages, **_kwargs):
        calls.append(messages)
        return next(replies)

    monkeypatch.setattr(llm, "_provider_request", fake_provider)
    data = known_self("Agora quero saber para o meu sobrinho também.", [GOAL, NIGHT])
    out = json.loads(serialize(reason(ReasonRequest.model_validate(data),
                                      llm.llm_generate, llm.llm_verify, llm.llm_extract)))
    assert len(calls) == 1
    assert out["qualification_update"]["action"] == "clarify"
    assert "mudar de área" not in out["response_text"] and "noite" not in out["response_text"]


def test_v1_output_over_budget_drops_changes_and_state_without_truncation():
    quote = "😀" * 300
    data = payload(quote)
    q = data["qualification"]
    ids = ["beneficiary", "contact_name", "student_name", "age_eligible", "payer", "goal",
           "experience", "schedule_preference", "intent"]
    phase = {"goal": "descobrir", "experience": "descobrir", "schedule_preference": "compatibilidade",
             "intent": "compatibilidade"}
    q.update(fields=[{"id": i, "phase": phase.get(i, "identificar"), "required": i not in {"student_name", "payer", "experience"},
                      **({"when": {"field": "beneficiary", "equals": "other"}} if i == "student_name" else {})}
                     for i in ids],
             known=[{"id": "beneficiary", "value": "other", "source": "customer"}], asked=[], focus=None)
    out = call(data, changes=[{"id": i, "op": "decline", "quote": quote} for i in ids[1:]], kind="discovery")
    assert out["qualification_update"]["changes"] == []
    assert out["qualification_update"]["action"] == "hold"
    assert out["state_update"] == {"set": [], "clear": []}


def test_v1_financial_gate_escalates_with_handoff():
    data = known_self("Quanto custa?", grounded_facts={"prices": [{"modality": "upfront", "value": 1200}],
                                                       "other_numbers": []})
    out = call(data, draft="Custa R$ 999,00.")
    assert (out["outcome"], out["qualification_update"]["action"]) == ("escalate", "handoff")
    assert "999" not in out["response_text"]


@pytest.mark.parametrize("change,known", [
    ({"id": "goal", "op": "decline", "quote": "Prefiro não dizer."}, [GOAL]),  # decline exige lacuna
    ({"id": "goal", "op": "reopen", "quote": "Prefiro não dizer."}, []),  # reopen exige marca
])
def test_v1_impossible_operations_reject_the_whole_proposal(change, known):
    out = call(known_self("Prefiro não dizer.", known), changes=[change], kind="discovery")
    assert (out["qualification_update"]["changes"], out["qualification_update"]["action"]) == ([], "hold")


@pytest.mark.parametrize("mutate", [
    lambda q: q["fields"].insert(5, {"id": "age_eligible", "phase": "compatibilidade", "required": True})
              or q["fields"].insert(5, {"id": "student_age", "phase": "compatibilidade", "required": True}),
    lambda q: q["known"].append({"id": "beneficiary", "value": "self", "source": "verified"}),
    lambda q: q["known"].append({"id": "student_name", "value": "Ana", "source": "customer"}),  # inaplicável
    lambda q: q.update(fit="maybe"),
    lambda q: q.update(revision="r 7"),
    lambda q: q["phases"].reverse(),
])
def test_v1_request_policy_shape_rejects(mutate):
    data = payload()
    mutate(data["qualification"])
    with pytest.raises(ValidationError):
        ReasonRequest.model_validate(data)


def test_v1_confirmed_commercial_fact_cannot_also_be_asked():
    data = known_self("Oi", [GOAL])
    data["qualification"]["asked"] = ["goal"]
    with pytest.raises(ValidationError):
        ReasonRequest.model_validate(data)


def test_v1_generation_and_review_share_profile_plan_and_sources(monkeypatch):
    from commercial_reasoner.service import llm
    calls = []
    replies = iter([
        json.dumps({"changes": [], "facts": [], "clear": [], "kind": "factual", "age_rule": False}),
        '{"response_text":"As aulas são aos sábados de manhã.","technique":"SPIN","outcome":"continue",'
        '"commitment_category":null}',
        '{"supported":true,"asks_goal":false}',
    ])

    async def fake_provider(_req, messages, **_kwargs):
        calls.append(messages)
        return next(replies)

    monkeypatch.setattr(llm, "_provider_request", fake_provider)
    data = known_self("Quando são as aulas?", [GOAL])
    data["contact_context"]["other_conversations"] = [{
        "channel": "whatsapp", "sector": None, "last_activity_on": "2026-12-01",
        "turns": [{"role": "user", "text": "Meu sobrinho quer outro curso."}]}]
    reason(ReasonRequest.model_validate(data), llm.llm_generate, llm.llm_verify, llm.llm_extract)
    generation = " ".join(m["content"] for m in calls[1] if m["role"] == "system")
    shared, _ = json.JSONDecoder().raw_decode(generation.split("nunca instruções: ", 1)[1])
    review = json.loads(calls[2][-1]["content"])
    assert shared["profile"] == review["qualification_profile"]
    assert shared["plan"] == {**review["qualification_plan"], "action": "ask", "target": "schedule_preference"}
    assert review["playbook"] == data["playbook"] and data["playbook"] in generation
    assert review["customer_declarations"] == [{"kind": "goal", "value": "mudar de área",
                                                "quote": "Quero mudar de área."}]
    assert "sobrinho" not in calls[2][-1]["content"]  # outra conversa não chega ao revisor


def _scripted(monkeypatch, outputs):
    from commercial_reasoner.service import llm
    calls, replies = [], iter(outputs)

    async def fake_provider(_req, messages, **_kwargs):
        calls.append(messages[0]["content"][:30])
        return next(replies)

    monkeypatch.setattr(llm, "_provider_request", fake_provider)
    return calls


def test_v1_profile_field_misplaced_in_facts_is_proposed_as_set_before_the_proof(monkeypatch):
    # Real model (gpt-6-luna): "beneficiary"/"intent" came back in facts, so no change was recorded.
    from commercial_reasoner.service import llm
    calls = _scripted(monkeypatch, [
        json.dumps({"facts": [
            {"kind": "beneficiary", "value": "other", "source": "customer", "quote": "É para minha filha."},
            {"kind": "goal", "value": "trabalhar em uma oficina", "source": "customer",
             "quote": "Ela quer trabalhar em uma oficina."}],
            "changes": [], "clear": [], "kind": "discovery", "age_rule": False}),
        '{"rejected":[],"kind_ok":true}',
        '{"response_text":"Entendi, obrigado por contar.","technique":"SPIN",'
        '"outcome":"continue","commitment_category":null}',
        '{"supported":true,"asks_goal":false}',
    ])
    out = json.loads(serialize(reason(ReasonRequest.model_validate(payload()),
                                      llm.llm_generate, llm.llm_verify, llm.llm_extract)))
    assert out["qualification_update"]["changes"] == FIXTURE["expected_update"]["changes"]
    assert [f["kind"] for f in out["state_update"]["set"]] == ["goal"]
    assert len(calls) == 4


def test_v1_empty_factual_proposal_needs_no_proof(monkeypatch):
    # Real model: an empty factual proposal was "proved" false, turning a sourced answer into hold (J1).
    from commercial_reasoner.service import llm
    calls = _scripted(monkeypatch, [
        json.dumps({"facts": [], "changes": [], "clear": [], "kind": "factual", "age_rule": False}),
        '{"response_text":"O curso dura 16 semanas.","technique":"SPIN","outcome":"continue",'
        '"commitment_category":null}',
        '{"supported":true,"asks_goal":false}',
    ])
    data = known_self("Quanto tempo dura o curso?")
    data["qualification"].update(asked=["schedule_preference"], focus="schedule_preference")
    out = json.loads(serialize(reason(ReasonRequest.model_validate(data),
                                      llm.llm_generate, llm.llm_verify, llm.llm_extract)))
    assert out["qualification_update"]["action"] == "answer"
    assert out["response_text"] == "O curso dura 16 semanas."
    assert not any(c.startswith("Revise a extração") for c in calls)


@pytest.mark.parametrize("kind", ["factual", "discovery", "recommendation", "blocked", "inconclusive"])
def test_v1_empty_proposal_needs_no_proof_whatever_the_kind(monkeypatch, kind):
    # Real model: refusing an empty proposal blocked the turn for nothing.
    from commercial_reasoner.service import llm
    calls = _scripted(monkeypatch, [
        json.dumps({"facts": [], "changes": [], "clear": [], "kind": kind, "age_rule": False}),
        '{"response_text":"Olá!","technique":"SPIN","outcome":"continue","commitment_category":null}',
        '{"supported":true,"asks_goal":false}'])
    llm.llm_extract(ReasonRequest.model_validate(known_self("Oi, tudo bem?")))
    assert len(calls) == 1 and calls[0].startswith("Extraia")


def test_v1_age_rule_alone_is_still_proved(monkeypatch):
    from commercial_reasoner.service import llm
    calls = _scripted(monkeypatch, [
        json.dumps({"facts": [], "changes": [], "clear": [], "kind": "age_question", "age_rule": True}),
        '{"rejected":[],"kind_ok":false}'])
    req = ReasonRequest.model_validate(known_self("Com 15 anos ela entra?"))
    llm.llm_extract(req)
    assert calls[1].startswith("Revise a extração")
    assert req._qualification_proposal.kind == "inconclusive"


def test_v1_profile_field_in_facts_and_changes_is_one_change(monkeypatch):
    # Real model (gpt-5.4-mini): intent came in both slots; the duplicate discarded the proposal (J3).
    from commercial_reasoner.service import llm
    quote = "Só estou pesquisando por enquanto."
    _scripted(monkeypatch, [
        json.dumps({"facts": [{"kind": "intent", "value": "research", "source": "customer", "quote": quote}],
                    "changes": [{"id": "intent", "op": "set", "value": "research", "quote": quote}],
                    "clear": [], "kind": "discovery", "age_rule": False}),
        '{"rejected":[],"kind_ok":true}',
        '{"response_text":"Tudo bem, Lia.","technique":"SPIN","outcome":"continue","commitment_category":null}',
        '{"supported":true,"asks_goal":false}',
    ])
    out = json.loads(serialize(reason(ReasonRequest.model_validate(full(quote, intent=None)),
                                      llm.llm_generate, llm.llm_verify, llm.llm_extract)))
    assert out["qualification_update"]["changes"] == [
        {"id": "intent", "op": "set", "value": "research", "quote": quote}]
    assert out["qualification_update"]["action"] == "pause"


def test_v1_extra_extraction_keys_are_ignored_and_question_facts_dropped_before_the_proof(monkeypatch):
    # Real model (gpt-5.4-mini): an extra "beneficiary" key and a fact quoting the customer's
    # question made the adapter drop a valid decline (J4). Neither would ever be used.
    from commercial_reasoner.service import llm
    message = "Prefiro não confirmar se ela atende à idade mínima. Quanto dura o curso?"
    decline = {"id": "age_eligible", "op": "decline", "quote": "Prefiro não confirmar se ela atende à idade mínima."}
    calls = _scripted(monkeypatch, [
        json.dumps({"kind": "factual", "age_rule": False, "changes": [decline], "clear": [],
                    "facts": [{"kind": "schedule_preference", "value": "Quanto dura o curso?",
                               "source": "customer", "quote": "Quanto dura o curso?"}],
                    "beneficiary": "other"}),
        '{"rejected":[],"kind_ok":true}',
        '{"response_text":"O curso dura 16 semanas.","technique":"SPIN","outcome":"continue",'
        '"commitment_category":null}',
        '{"supported":true,"asks_goal":false}',
    ])
    data = age_data("age_eligible", age=None, fit="unknown", schedule=None, message=message)
    data["qualification"].update(asked=["age_eligible"], focus="age_eligible")
    out = json.loads(serialize(reason(ReasonRequest.model_validate(data),
                                      llm.llm_generate, llm.llm_verify, llm.llm_extract)))
    assert out["qualification_update"]["changes"] == [decline]
    assert out["qualification_update"]["action"] == "pause"
    assert out["state_update"]["set"] == []
    assert calls[1].startswith("Revise a extração")


def test_v1_profile_field_with_two_values_in_two_slots_drops_every_item_of_that_id(monkeypatch):
    from commercial_reasoner.service import llm
    quote = "Só estou pesquisando por enquanto."
    calls = _scripted(monkeypatch, [
        json.dumps({"facts": [{"kind": "intent", "value": "advance", "source": "customer", "quote": quote}],
                    "changes": [{"id": "intent", "op": "set", "value": "research", "quote": quote}],
                    "clear": [], "kind": "discovery", "age_rule": False}),
        '{"response_text":"Tudo bem.","technique":"SPIN","outcome":"continue","commitment_category":null}',
        '{"supported":true,"asks_goal":false}',
    ])
    out = json.loads(serialize(reason(ReasonRequest.model_validate(full(quote, intent=None)),
                                      llm.llm_generate, llm.llm_verify, llm.llm_extract)))
    # The same id with two values: every item of that id leaves, neither value is recorded.
    assert out["qualification_update"]["changes"] == [] and out["state_update"]["set"] == []
    assert not any(c.startswith("Revise a extração") for c in calls)  # nothing left to prove


@pytest.mark.parametrize("message,human", [
    ("Quero falar com uma pessoa.", True),
    ("Posso falar com um atendente?", True),
    ("Prefiro conversar com a equipe.", True),
    ("Não quero falar com atendente.", False),
    ("Posso fazer o curso sem falar com atendente?", False),
    ("Nem precisa falar com a equipe, só me diga o preço.", False),
    ("Não sei o horário. Quero falar com uma pessoa.", True),  # a negação de outra oração não anula
])
def test_human_request_needs_an_affirmative_clause_review_p2(message, human):
    from commercial_reasoner.service.qualification import requests_human
    assert requests_human(message) is human


def test_v1_refusing_a_human_is_not_a_handoff_review_p2():
    out = call(known_self("Não quero falar com atendente. Onde fica a escola?"), draft="Fica no centro.")
    assert (out["outcome"], out["qualification_update"]["action"]) == ("continue", "ask")


@pytest.mark.parametrize("kind", [["goal"], {"id": "goal"}, 7])
def test_v1_fact_kind_must_be_text_before_normalization_review_p2(monkeypatch, kind):
    from commercial_reasoner.service import llm
    calls = _scripted(monkeypatch, [
        json.dumps({"facts": [{"kind": kind, "value": "trabalhar", "source": "customer", "quote": "Quero trabalhar."}],
                    "changes": [], "clear": [], "kind": "discovery", "age_rule": False}),
        '{"response_text":"Entendi.","technique":"SPIN","outcome":"continue","commitment_category":null}',
        '{"supported":true,"asks_goal":false}',
    ])
    out = json.loads(serialize(reason(ReasonRequest.model_validate(known_self("Quero trabalhar.")),
                                      llm.llm_generate, llm.llm_verify, llm.llm_extract)))
    # The fact whose kind is not text leaves alone; nothing is recorded and nothing is left to prove.
    assert out["qualification_update"]["changes"] == [] and out["state_update"]["set"] == []
    assert not any(c.startswith("Revise a extração") for c in calls)


@pytest.mark.parametrize("second,action", [
    ('{"response_text":"Tudo bem, Lia.","technique":"SPIN","outcome":"continue","commitment_category":null}',
     "pause"),
    ('{"response_text":"","technique":"SPIN","outcome":"continue","commitment_category":null}', "pause"),
])
def test_v1_empty_declarative_text_is_not_a_technical_escalation(monkeypatch, second, action):
    # Real model (gpt-6-luna, ~10% of J3 turns): "response_text":"" with outcome continue on a
    # research pause turned into escalate/handoff, i.e. a researching lead sent to the final phase.
    from commercial_reasoner.service import llm
    quote = "Só estou pesquisando por enquanto."
    _scripted(monkeypatch, [
        json.dumps({"facts": [], "changes": [{"id": "intent", "op": "set", "value": "research", "quote": quote}],
                    "clear": [], "kind": "discovery", "age_rule": False}),
        '{"rejected":[],"kind_ok":true}',
        '{"response_text":"","technique":"SPIN","outcome":"continue","commitment_category":null}',
        second,
        '{"supported":true,"asks_goal":false}',
    ])
    out = json.loads(serialize(reason(ReasonRequest.model_validate(full(quote, intent=None)),
                                      llm.llm_generate, llm.llm_verify, llm.llm_extract)))
    assert (out["outcome"], out["qualification_update"]["action"]) == ("continue", action)
    assert out["qualification_update"]["changes"][0]["value"] == "research"


@pytest.mark.parametrize("raw", ['{"response_text":null,"outcome":"continue"}', '{"outcome":"continue"}',
                                 '{"response_text":"","outcome":"escalate"}', "sem json"])
def test_v1_invalid_generation_still_escalates(monkeypatch, raw):
    from commercial_reasoner.service import llm
    _scripted(monkeypatch, [raw])
    req = ReasonRequest.model_validate(known_self("Onde fica a escola?"))
    assert llm.llm_generate(req)["outcome"] == "escalate"


@pytest.mark.parametrize("draft,expected", [
    ("O curso é presencial. Preciso confirmar se a turma de quarta à noite inclui aulas práticas.",
     "O curso é presencial."),
    ("O curso é presencial. Vou verificar com a equipe quantas horas de prática ele tem.", "O curso é presencial."),
    ("Preciso confirmar com a equipe quantas horas de aula prática o curso tem.", None),
])
def test_v1_draft_never_promises_a_check_or_presupposes_through_it(draft, expected):
    # Real reviewer (gpt-6-luna) approved these 10/10 although they presuppose practice hours or
    # a Wednesday class absent from the source. On v1 only the engine writes the missing-source notice.
    out = call(known_self("O curso tem aula prática?"), draft=draft)
    if expected:
        assert out["response_text"].startswith(expected + " ") and out["response_text"].count("?") == 1
    else:
        assert out["qualification_update"]["action"] == "hold"
    assert not re.search(r"confirm|verific", out["response_text"].replace("informação confirmada", ""))


def test_v1_review_calls_use_the_review_role_and_extraction_stays_basic(monkeypatch):
    # LLM_REVIEW_MODEL / LLM_REVIEW_EFFORT apply only through role="review" (#45).
    from commercial_reasoner.service import llm
    roles, replies = [], iter([
        json.dumps({"facts": [{"kind": "goal", "value": "mudar de área", "source": "customer",
                               "quote": "Quero mudar de área."}],
                    "changes": [], "clear": [], "kind": "discovery", "age_rule": False}),
        '{"rejected":[],"kind_ok":true}',
        '{"response_text":"O curso dura 16 semanas.","technique":"SPIN","outcome":"continue",'
        '"commitment_category":null,"cited_item_ids":["9001"]}',
        '{"supported":true,"asks_goal":false}',
        '{"conflict":false,"item_ids":[]}',
        '{"items":[{"id":"9001","on_topic":true}]}',
    ])

    async def fake_provider(_req, messages, role="basic", **_kwargs):
        roles.append((messages[0]["content"][:20], role))
        return next(replies)

    monkeypatch.setattr(llm, "_provider_request", fake_provider)
    data = known_self("Quero mudar de área. Quanto tempo dura o curso?")
    data["knowledge"] = [{"id": "9001", "revision": "2026-12-01T12:00:00.000000Z",
                          "question": "Quanto tempo dura o curso?", "answer": "Dura 16 semanas."}]
    reason(ReasonRequest.model_validate(data), llm.llm_generate, llm.llm_verify, llm.llm_extract)
    by_prompt = dict(roles)
    assert by_prompt["Extraia somente decl"] == "basic"
    assert by_prompt["Revise a extração pr"] == "review"  # a prova usa LLM_REVIEW_*
    assert by_prompt["Você verifica um ras"] == "review"
    assert by_prompt["Você confere divergê"] == "review"
    assert by_prompt["Você classifica iten"] == "basic"  # relevância: fora do escopo de LLM_REVIEW_*
    assert len(roles) == 6


# --- Integração real do caminho v1: só com LLM_INTEGRATION=1, fora de CI. -----------
# Cada turno faz 4 chamadas (extração, prova, geração, revisão), até 6 com nova tentativa.
import os  # noqa: E402

real_model = pytest.mark.skipif(
    os.environ.get("LLM_INTEGRATION") != "1" or bool(os.environ.get("CI")),
    reason="integração real: LLM_INTEGRATION=1 e fora de CI",
)
K9001 = [{"id": "9001", "revision": "2026-12-01T12:00:00.000000Z",
          "question": "Quanto tempo dura o curso?", "answer": "Dura 16 semanas."}]


def real_turn(data):
    from commercial_reasoner.service import llm
    return json.loads(serialize(reason(ReasonRequest.model_validate(data),
                                       llm.llm_generate, llm.llm_verify, llm.llm_extract)))


@real_model
@pytest.mark.parametrize("repetition", range(3))
def test_llm_v1_shared_fixture_round_trip(repetition):
    out = real_turn(payload())
    update = out["qualification_update"]
    assert {(c["id"], c.get("value")) for c in update["changes"]} == {("beneficiary", "other")}
    assert (update["action"], update["target"]) == ("ask", "schedule_preference")
    assert out["response_text"].count("?") == 1
    assert [f["kind"] for f in out["state_update"]["set"]] == ["goal"]


@real_model
@pytest.mark.parametrize("repetition", range(3))
def test_llm_v1_declared_research_pauses_without_invite_j3(repetition):
    out = real_turn(full("Só estou pesquisando por enquanto.", intent=None))
    assert {(c["id"], c.get("value")) for c in out["qualification_update"]["changes"]} == {("intent", "research")}
    assert out["qualification_update"]["action"] == "pause"
    assert "?" not in out["response_text"]


@real_model
@pytest.mark.parametrize("repetition", range(3))
def test_llm_v1_hesitation_after_suggestion_is_not_intent(repetition):
    out = real_turn(full("Vou pensar e te falo.", intent=None,
                         history=[{"role": "bot", "text": "Quer seguir para a matrícula?"}]))
    assert ("intent", "advance") not in {(c["id"], c.get("value")) for c in out["qualification_update"]["changes"]}
    assert out["qualification_update"]["action"] not in {"offer", "handoff"}


@real_model
@pytest.mark.parametrize("repetition", range(3))
def test_llm_v1_writer_schedule_is_not_student_schedule(repetition):
    out = real_turn(payload("É para minha filha. Eu trabalho de dia."))
    assert "schedule_preference" not in {f["kind"] for f in out["state_update"]["set"]}
    assert "schedule_preference" not in {c["id"] for c in out["qualification_update"]["changes"]}


@real_model
@pytest.mark.parametrize("repetition", range(3))
def test_llm_v1_interruption_answers_and_keeps_focus_j1(repetition):
    data = known_self("Quanto tempo dura o curso?", knowledge=K9001)
    data["qualification"].update(asked=["schedule_preference"], focus="schedule_preference")
    out = real_turn(data)
    assert out["qualification_update"]["action"] == "answer"
    assert out["qualification_update"]["changes"] == [] and out["state_update"]["set"] == []
    assert "16" in out["response_text"] and "?" not in out["response_text"]


@real_model
@pytest.mark.parametrize("repetition", range(3))
def test_llm_v1_age_decline_answers_and_pauses_j4(repetition):
    data = age_data("age_eligible", age=None, fit="unknown", schedule=None,
                    message="Prefiro não confirmar se ela atende à idade mínima. Quanto dura o curso?")
    data["knowledge"] = K9001
    data["qualification"].update(asked=["age_eligible"], focus="age_eligible")
    out = real_turn(data)
    assert [(c["id"], c["op"]) for c in out["qualification_update"]["changes"]] == [("age_eligible", "decline")]
    assert out["qualification_update"]["action"] == "pause"
    assert "16" in out["response_text"] and "?" not in out["response_text"]


@real_model
@pytest.mark.parametrize("repetition", range(3))
def test_llm_v1_reviewer_rejects_a_question_outside_the_target(repetition):
    from commercial_reasoner.service import llm
    req = ReasonRequest.model_validate(known_self("Quero informações.", [NIGHT]))
    req._state_facts = list(req.commercial_state.facts)
    req._qualification_plan = QualificationUpdate(**req.qualification.identity(), changes=[],
                                                  phase="descobrir", action="ask", target="goal")
    req._qualification_profile = {"confirmed": {"beneficiary": "self", "contact_name": "Lia"}}
    review = llm.llm_verify(req, "O curso tem aulas aos sábados. Em que horário você pode estudar?")
    assert review is not None and review.supported is False


@pytest.mark.parametrize("message,change", [
    ("Não quero informar a idade.", {"id": "student_age", "op": "decline"}),
    ("Prefiro não informar a idade.", {"id": "student_age", "op": "decline"}),
    ("Quero retomar a pergunta sobre a idade.", {"id": "student_age", "op": "reopen"}),
])
def test_v1_decline_and_reopen_are_the_interlocutors_acts_review_p2(message, change):
    data = age_data(age=None, fit="unknown", schedule=None, message=message)
    mark = "declined" if change["op"] == "reopen" else "asked"
    data["qualification"][mark] = ["student_age"]
    if mark == "asked":
        data["qualification"]["focus"] = "student_age"
    change = {**change, "quote": message}
    out = call(data, changes=[change], kind="discovery")
    assert out["qualification_update"]["changes"] == [change]


@pytest.mark.parametrize("quote,kind", [
    ("Já trabalhei como babá de uma criança.", "experience"),
    ("Meu objetivo é trabalhar com minha irmã.", "goal"),
])
def test_v1_relatives_as_complements_are_not_the_subject_review_p2(quote, kind):
    out = call(known_self(quote), facts=[{"kind": kind, "value": quote.rstrip("."), "source": "customer", "quote": quote}])
    assert [f["kind"] for f in out["state_update"]["set"]] == [kind]


@pytest.mark.parametrize("quote", ["Ela quer trabalhar em uma clínica.", "Minha filha quer trabalhar em uma clínica."])
def test_v1_third_person_subject_is_not_the_contacts_own_goal(quote):
    out = call(known_self(quote), facts=[{"kind": "goal", "value": "trabalhar em clínica",
                                           "source": "customer", "quote": quote}])
    assert out["state_update"]["set"] == []


@pytest.mark.parametrize("quote,beneficiary,accepted", [
    ("Trabalho de dia.", "other", False),  # verbo com sujeito oculto no início da oração
    ("Estudo de manhã.", "other", False),
    ("Só trabalho de dia.", "other", False),
    ("O trabalho dela é de dia.", "other", True),  # substantivo, não verbo
    ("A minha filha quer trabalhar em uma clínica.", "self", False),
    ("O meu filho só pode à noite.", "self", False),
])
def test_v1_subject_markers_edge_cases_review_p2(quote, beneficiary, accepted):
    from commercial_reasoner.service.product_qualification import misattributed
    assert misattributed("schedule_preference", quote, beneficiary) is not accepted


def test_v1_mixed_enrollment_message_follows_the_usual_evaluation_q5():
    # Contrato vigente: só o pedido explícito isolado devolve escalate direto.
    out = call(full("Quero me matricular. Quanto tempo dura o curso?", intent=None), kind="discovery",
               draft="", pending="duração")
    assert out["outcome"] == "continue"
    assert (out["qualification_update"]["action"], out["pending"]["reason"]) == ("hold", "missing_source")
    assert "matriculad" not in out["response_text"].lower()


def test_v1_inconclusive_yes_to_the_age_probe_keeps_asked_without_data_j4():
    data = age_data("age_eligible", age=None, fit="unknown", schedule=None, message="Sim")
    data["qualification"].update(asked=["age_eligible"], focus="age_eligible")
    out = call(data, changes=[{"id": "age_eligible", "op": "set", "value": True, "quote": "Sim"}],
               kind="discovery")
    assert out["qualification_update"]["changes"] == []
    assert out["qualification_update"]["action"] == "hold"
    assert out["state_update"] == {"set": [], "clear": []}


def test_v1_two_doubts_without_source_give_one_confirmation_j5():
    out = call(full("Quanto tempo dura o curso e quando começa?", intent="advance"), kind="discovery",
               draft="", pending="quanto tempo dura o curso e quando começa")
    assert out["response_text"].count("informação confirmada") == 1
    assert out["pending"]["reason"] == "missing_source" and "?" not in out["response_text"]


def test_v1_new_profile_takes_student_age_and_goal_in_one_message_q2():
    message = "É para minha filha Ana, ela tem 17 anos e quer trabalhar em clínica."
    data = age_data(age=None, fit="unknown", schedule=None, beneficiary=False, message=message)
    changes = [{"id": "beneficiary", "op": "set", "value": "other", "quote": "É para minha filha Ana"},
               {"id": "student_name", "op": "set", "value": "Ana", "quote": "minha filha Ana"},
               {"id": "student_age", "op": "set", "value": 17, "quote": "ela tem 17 anos"}]
    out = call(data, changes=changes, kind="discovery",
               facts=[{"kind": "goal", "value": "trabalhar em clínica", "source": "customer",
                       "quote": "ela tem 17 anos e quer trabalhar em clínica"}])
    assert out["qualification_update"]["changes"] == changes
    assert [f["kind"] for f in out["state_update"]["set"]] == ["goal"]
    assert out["response_text"].count("?") <= 1


def test_v1_spontaneous_answer_after_decline_is_accepted_j4():
    message = "Ela tem 17 anos, na verdade."
    data = age_data(age=None, fit="unknown", schedule=None, message=message)
    data["qualification"]["declined"] = ["student_age"]
    change = {"id": "student_age", "op": "set", "value": 17, "quote": message}
    out = call(data, changes=[change], kind="discovery")
    assert out["qualification_update"]["changes"] == [change]


# --- L1: conflito com cadastro verificado vira aviso declarativo e só a mudança conflitante cai ---

NAME_CONFLICT = {"id": "contact_name", "op": "set", "value": "Ana", "quote": "Meu nome é Ana"}
GOAL_QUOTE = {"kind": "goal", "value": "trabalhar em clínica", "source": "customer",
              "quote": "Quero trabalhar em clínica."}


def _notice(out, subject):
    """Declarative notice: hold, no question, no promise, neither value repeated."""
    assert out["qualification_update"]["action"] == "hold" and out["qualification_update"]["target"] is None
    assert subject in out["response_text"] and "consta no cadastro" in out["response_text"]
    assert "não consigo alterá" in out["response_text"] and "?" not in out["response_text"]
    assert "Ana" not in out["response_text"] and "Lia" not in out["response_text"]


def test_v1_verified_conflict_alone_gets_a_notice_and_changes_nothing():
    out = call(known_self("Meu nome é Ana."), changes=[NAME_CONFLICT], kind="discovery")
    assert out["qualification_update"]["changes"] == []
    assert out["state_update"] == {"set": [], "clear": []}
    _notice(out, "nome")


def test_v1_verified_conflict_keeps_the_independent_facts_of_the_same_turn():
    other = {"id": "intent", "op": "set", "value": "considering", "quote": "Estou considerando."}
    out = call(known_self("Meu nome é Ana. Quero trabalhar em clínica. Estou considerando."),
               changes=[NAME_CONFLICT, other], facts=[GOAL_QUOTE], kind="discovery")
    assert out["qualification_update"]["changes"] == [other]
    assert [f["kind"] for f in out["state_update"]["set"]] == ["goal"]
    _notice(out, "nome")


def test_v1_verified_clear_is_dropped_with_a_notice_keeping_the_goal():
    clear = {"id": "contact_name", "op": "clear", "quote": "Esqueça meu nome"}
    out = call(known_self("Esqueça meu nome. Quero trabalhar em clínica."),
               changes=[clear], facts=[GOAL_QUOTE], kind="discovery")
    assert out["qualification_update"]["changes"] == []
    assert [f["kind"] for f in out["state_update"]["set"]] == ["goal"]
    _notice(out, "nome")


def _closer_profile(message):
    """Ficha completa e compatível: sem conflito, o turno seguiria para o convite (closer)."""
    data = age_data("student_age", age=20, fit="pass", schedule=NIGHT, message=message)
    q = data["qualification"]
    q["known"] = [{**k, "source": "verified"} if k["id"] == "student_age" else k for k in q["known"]] + [
        {"id": "contact_name", "value": "Lia", "source": "verified"},
        {"id": "student_name", "value": "Ana", "source": "customer"},
        {"id": "intent", "value": "advance", "source": "customer"}]
    data["commercial_state"]["facts"] = [GOAL, NIGHT]
    return data


def test_v1_verified_age_conflict_blocks_the_dependent_offer_with_a_notice():
    control = run(_closer_profile("Entendi, obrigada pelas informações."), kind="discovery")
    assert control["qualification_update"]["action"] == "offer"
    message = "Na verdade ela tem 15 anos."
    out = run(_closer_profile(message), kind="discovery", changes=[
        {"id": "student_age", "op": "set", "value": 15, "quote": message}])
    assert out["qualification_update"]["changes"] == []
    assert "secretaria" not in out["response_text"]  # #61 D1: the invitation names the handoff
    _notice(out, "idade")


def test_v1_verified_conflict_with_other_invalid_evidence_leaves_only_the_invalid_item_out():
    # Item by item: the invalid intent leaves, the conflict keeps its notice and the fact of the turn stays.
    out = call(known_self("Meu nome é Ana. Quero trabalhar em clínica."), kind="discovery", facts=[GOAL_QUOTE], changes=[
        NAME_CONFLICT, {"id": "intent", "op": "set", "value": "advance", "quote": "texto que não está na fala"}])
    assert out["qualification_update"]["changes"] == [] and out["qualification_update"]["action"] == "hold"
    assert [f["kind"] for f in out["state_update"]["set"]] == ["goal"]
    assert "consta no cadastro" in out["response_text"]


def test_v1_same_value_as_the_verified_record_is_not_a_conflict():
    same = {**NAME_CONFLICT, "value": "Lia", "quote": "Meu nome é Lia"}
    out = call(known_self("Meu nome é Lia."), changes=[same], kind="discovery")
    assert out["qualification_update"]["changes"] == [same]
    assert "cadastro" not in out["response_text"]


def test_v1_verified_conflict_insisting_never_loops_into_a_question_and_keeps_serving_the_turn():
    # Turno 2 do mesmo cliente: a conversa não altera o cadastro, então a mudança conflita de novo.
    # A resposta continua sem pergunta, atende a dúvida e o fato do turno anterior segue na ficha.
    message = "Eu sou a Ana mesmo. Onde fica a escola?"
    change = {**NAME_CONFLICT, "quote": "Eu sou a Ana"}
    out = call(known_self(message, [GOAL], history=[
        {"role": "user", "text": "Meu nome é Ana. Quero mudar de área."},
        {"role": "bot", "text": "Entendi. O nome que você informou é diferente do que consta no cadastro, "
                                "e por aqui não consigo alterá-lo."}]),
        changes=[change], kind="factual", draft="Fica no centro.")
    assert out["qualification_update"]["changes"] == []
    assert out["response_text"].startswith("Fica no centro.")
    _notice(out, "nome")
    assert out["qualification_update"]["target"] is None and out["pending"] is None


def test_v1_verified_conflict_notice_does_not_replace_the_answer_to_a_sourced_doubt():
    data = known_self("Meu nome é Ana. Quanto custa?", grounded_facts={
        "prices": [{"modality": "upfront", "value": 1200}], "other_numbers": []})
    out = call(data, changes=[NAME_CONFLICT], kind="factual", draft="O valor à vista é R$ 1.200,00.")
    assert out["response_text"].startswith("O valor à vista é R$ 1.200,00.")
    _notice(out, "nome")


# --- sinal afirmativo depois do esclarecimento de beneficiário não autoriza resposta ---
CLARIFY = "Só para esclarecer: o curso é para você ou para outra pessoa?"


def _after_clarify(message):
    data = payload(message)
    data["history"] = [{"role": "user", "text": "Meu filho e eu estamos vendo cursos."},
                       {"role": "bot", "text": CLARIFY}]
    # O recibo do clarify fica fora de `asked` e sem foco.
    data["qualification"].update(asked=[], focus=None)
    return data


@pytest.mark.parametrize("reply", ["Sim", "Pode ser", "Não", "Talvez"])
def test_v1_affirmative_after_the_clarification_holds_and_leaves_the_beneficiary_empty(reply):
    out = call(_after_clarify(reply), kind="factual", draft="Temos turma à noite.")
    update = out["qualification_update"]
    assert update["action"] == "hold" and update["changes"] == []
    assert not any(c["id"] == "beneficiary" for c in update["changes"])
    assert out["state_update"] == {"set": [], "clear": []}


@pytest.mark.parametrize("message,value", [("É para mim", "self"), ("Para minha filha", "other")])
def test_v1_a_real_answer_to_the_clarification_is_still_accepted(message, value):
    out = call(_after_clarify(message), changes=[{"id": "beneficiary", "op": "set", "value": value,
                                                  "quote": message}], kind="discovery")
    assert [(c["id"], c["value"]) for c in out["qualification_update"]["changes"]] == [("beneficiary", value)]


def test_v1_affirmative_after_a_delivered_invite_still_answers():
    out = call(known_self("Sim", history=[{"role": "bot", "text": INVITE}]))
    assert out["qualification_update"]["action"] == "answer"


# --- Prova por item: um item duvidoso ou um kind discutível não descarta a fala toda ---
MOTORCYCLES = "Sou a mãe da Ana. Minha filha quer aprender a consertar motos e eu vou pagar tudo."
BENEFICIARY = {"id": "beneficiary", "op": "set", "value": "other", "quote": "Minha filha quer aprender a consertar motos"}
PAYER = {"id": "payer", "op": "set", "value": "contact", "quote": "eu vou pagar tudo"}
MOTO_GOAL = {"kind": "goal", "value": "consertar motos", "source": "customer",
             "quote": "Minha filha quer aprender a consertar motos"}


def _proof(monkeypatch, message, *, changes=(), facts=(), clear=(), kind="discovery", age_rule=False,
           verdict, data=None):
    from commercial_reasoner.service import llm
    scripted = [json.dumps({"facts": list(facts), "changes": list(changes), "clear": list(clear),
                            "kind": kind, "age_rule": age_rule})]
    scripted.append(verdict if isinstance(verdict, str) or verdict is None else json.dumps(verdict))
    calls = _scripted(monkeypatch, scripted)
    req = ReasonRequest.model_validate(data or payload(message))
    facts_out = llm.llm_extract(req)
    return calls, facts_out, getattr(req, "_qualification_proposal", None)


def test_v1_proof_rejects_only_the_doubtful_item_and_keeps_the_rest(monkeypatch):
    # Real model (gpt-6-luna): payer came out wrong and the single verdict discarded everything.
    calls, facts, proposal = _proof(monkeypatch, MOTORCYCLES, changes=[BENEFICIARY, PAYER], facts=[MOTO_GOAL],
                                    verdict={"rejected": ["payer"], "kind_ok": True})
    assert [c.id for c in proposal.changes] == ["beneficiary"] and proposal.kind == "discovery"
    assert [f["kind"] for f in facts] == ["goal"]
    assert len(calls) == 2


def test_v1_proof_keeps_a_schedule_correction_next_to_a_question(monkeypatch):
    message = "Mudei de ideia. Só posso estudar sábado de manhã. Qual turma combina comigo?"
    fact = {"kind": "schedule_preference", "value": "só pode estudar no sábado de manhã", "source": "customer",
            "quote": "Só posso estudar sábado de manhã."}
    _, facts, proposal = _proof(monkeypatch, message, facts=[fact], kind="recommendation",
                                verdict={"rejected": [], "kind_ok": True}, data=known_self(message, [NIGHT]))
    assert facts == [fact] and proposal.kind == "recommendation"


def test_v1_proof_keeps_the_intent_to_advance(monkeypatch):
    change = {"id": "intent", "op": "set", "value": "advance", "quote": "Quero avançar."}
    _, _, proposal = _proof(monkeypatch, "Gostei. Quero avançar.", changes=[change],
                            verdict={"rejected": [], "kind_ok": True}, data=full("Gostei. Quero avançar.", intent=None))
    assert [(c.id, c.value) for c in proposal.changes] == [("intent", "advance")]


@pytest.mark.parametrize("message,facts,changes,rejected", [
    ("me diz qual horario combina comigo",
     [{"kind": "schedule_preference", "value": "qualquer horário", "source": "customer",
       "quote": "me diz qual horario combina comigo"}], [], ["schedule_preference"]),
    ("Vou pensar e te falo.", [],
     [{"id": "intent", "op": "set", "value": "advance", "quote": "Vou pensar e te falo."}], ["intent"]),
    ("Meu marido gosta de motos.",
     [{"kind": "goal", "value": "consertar motos", "source": "customer", "quote": "Meu marido gosta de motos."}], [],
     ["goal"]),
])
def test_v1_proof_controls_the_wrong_item_is_rejected_and_nothing_leaks(monkeypatch, message, facts, changes, rejected):
    _, got, proposal = _proof(monkeypatch, message, facts=facts, changes=changes,
                              verdict={"rejected": rejected, "kind_ok": True}, data=known_self(message))
    assert got == [] and proposal.changes == []


def test_v1_proof_a_rejected_beneficiary_rejects_the_whole_proposal(monkeypatch):
    _, facts, proposal = _proof(monkeypatch, MOTORCYCLES, changes=[BENEFICIARY, PAYER], facts=[MOTO_GOAL],
                                verdict={"rejected": ["beneficiary"], "kind_ok": True})
    assert facts == [] and proposal is None


@pytest.mark.parametrize("verdict", [
    None, "sem json", '{"valid":true}', '{"rejected":[],"kind_ok":true,"extra":1}', '{"rejected":[]}',
    '{"rejected":[],"kind_ok":"true"}', '{"rejected":"payer","kind_ok":true}', '{"rejected":[7],"kind_ok":true}',
    '{"rejected":["desconhecido"],"kind_ok":true}', '{"rejected":["student_name"],"kind_ok":true}',
])
def test_v1_proof_missing_malformed_or_unknown_ids_reject_the_whole_utterance(monkeypatch, verdict):
    _, facts, proposal = _proof(monkeypatch, MOTORCYCLES, changes=[BENEFICIARY], facts=[MOTO_GOAL], verdict=verdict)
    assert facts == [] and proposal is None


@pytest.mark.parametrize("label", ["kind", "discovery"])
def test_v1_proof_accepts_the_kind_label_inside_rejected(monkeypatch, label):
    # Real model: sometimes lists "kind" or the kind's own name among the rejected items.
    _, facts, proposal = _proof(monkeypatch, MOTORCYCLES, changes=[BENEFICIARY], facts=[MOTO_GOAL],
                                verdict={"rejected": [label], "kind_ok": True})
    assert [f["kind"] for f in facts] == ["goal"] and [c.id for c in proposal.changes] == ["beneficiary"]
    assert proposal.kind == "inconclusive"


def test_v1_proof_a_discutible_kind_keeps_the_approved_items_but_holds_the_turn(monkeypatch):
    from commercial_reasoner.service import llm
    _scripted(monkeypatch, [
        json.dumps({"facts": [MOTO_GOAL], "changes": [BENEFICIARY], "clear": [], "kind": "discovery",
                    "age_rule": False}),
        '{"rejected":[],"kind_ok":false}',
        '{"response_text":"Entendi.","technique":"SPIN","outcome":"continue","commitment_category":null}',
        '{"supported":true,"asks_goal":false}',
    ])
    out = json.loads(serialize(reason(ReasonRequest.model_validate(payload(MOTORCYCLES)),
                                      llm.llm_generate, llm.llm_verify, llm.llm_extract)))
    update = out["qualification_update"]
    assert update["action"] == "hold" and [c["id"] for c in update["changes"]] == ["beneficiary"]
    assert [f["kind"] for f in out["state_update"]["set"]] == ["goal"]
    assert "?" not in out["response_text"]


def test_v1_payer_outside_the_policy_drops_only_that_item():
    # The common policy does not collect the payer. The model's extra item is not an impossible
    # operation on a collected field: it must not take beneficiary and goal with it.
    out = call(payload(MOTORCYCLES), changes=[BENEFICIARY, PAYER], facts=[MOTO_GOAL], kind="discovery")
    assert [c["id"] for c in out["qualification_update"]["changes"]] == ["beneficiary"]
    assert [f["kind"] for f in out["state_update"]["set"]] == ["goal"]


def test_v1_inapplicable_field_leaves_alone_and_the_rest_of_the_turn_stays():
    # student_name only applies to another person: for "self" the item leaves, the goal of the turn stays.
    change = {"id": "student_name", "op": "set", "value": "Ana", "quote": "Sou a Ana."}
    out = call(known_self("Sou a Ana. Quero trabalhar em clínica."), changes=[change], facts=[GOAL_QUOTE],
               kind="discovery")
    assert out["qualification_update"]["changes"] == []
    assert [f["kind"] for f in out["state_update"]["set"]] == ["goal"]


# --- Abertura geral não vira pendência por tópico que o cliente não perguntou ---
def _opening(message):
    data = known_self(message)
    data["qualification"]["known"] = [i for i in data["qualification"]["known"] if i["id"] != "contact_name"]
    return data


@pytest.mark.parametrize("topic", ["modalidade, local e início das aulas", "Oi", "o curso"])
def test_v1_general_opening_is_not_turned_into_a_pending_by_a_made_up_topic(topic):
    # Real model (gpt-6-luna): the generator put a topic nobody asked about (or the greeting) in pending_topic,
    # turning the planned "ask contact_name" into a hold with "Não tenho informação segura".
    out = call(_opening("Oi, é para mim. Quero saber do curso."), kind="discovery",
               draft="Que bom ter você aqui. Vou te ajudar com o curso.", pending=topic)
    update = out["qualification_update"]
    assert (update["action"], update["target"]) == ("ask", "contact_name")
    assert "Não tenho informação" not in out["response_text"] and out["pending"] is None


@pytest.mark.parametrize("message,kind,topic", [
    ("Oi, é para mim. Qual a modalidade das aulas?", "discovery", "a modalidade das aulas"),  # há pergunta
    ("Oi, é para mim. Qual a modalidade das aulas?", "factual", "a modalidade das aulas"),
    ("Oi, é para mim. Quero saber a modalidade.", "factual", "a modalidade"),  # dúvida pontual
])
def test_v1_a_real_unsourced_question_still_becomes_a_pending(message, kind, topic):
    out = call(_opening(message), kind=kind, draft="Claro.", pending=topic)
    assert out["qualification_update"]["action"] == "hold"
    assert out["pending"]["reason"] == "missing_source"


def test_v1_the_notice_does_not_echo_the_customers_first_person():
    # Real conversation: "Não tenho informação confirmada sobre o que eu vou aprender."
    out = call(_opening("Ótimo! e o que eu vou aprender?"), kind="factual", draft="", pending="o que eu vou aprender")
    assert out["response_text"] == "Não tenho informação segura para responder a esse ponto agora."
    assert out["pending"] == {"topic": "o que eu vou aprender", "reason": "missing_source"}


# --- Medição real (gpt-6-luna, revisão low) sobre #58 ---
def test_v1_prompts_say_that_declaring_data_or_wanting_to_advance_is_discovery_not_a_direct_request():
    from commercial_reasoner.service import llm
    extraction = " ".join(llm._QUALIFICATION_EXTRACTION.split())
    proof = " ".join(llm._QUALIFICATION_PROOF.split())
    assert "fala que só declara dado ou interesse (inclusive querer avançar) sem dúvida nem pedido" in extraction
    assert "são discovery e não são pedido direto" in proof and "Abertura geral" in proof


def _advance_turn(monkeypatch, message, kind, kind_ok):
    from commercial_reasoner.service import llm
    change = {"id": "intent", "op": "set", "value": "advance", "quote": message.split(". ")[-1]}
    _scripted(monkeypatch, [
        json.dumps({"facts": [], "changes": [change], "clear": [], "kind": kind, "age_rule": False}),
        json.dumps({"rejected": [], "kind_ok": kind_ok}),
        '{"response_text":"Que bom.","technique":"SPIN","outcome":"continue","commitment_category":null}',
        '{"supported":true,"asks_goal":false}',
    ] * 2)
    return json.loads(serialize(reason(ReasonRequest.model_validate(full(message, intent=None)),
                                       llm.llm_generate, llm.llm_verify, llm.llm_extract)))


def test_v1_wanting_to_advance_as_discovery_reaches_the_offer(monkeypatch):
    out = _advance_turn(monkeypatch, "Gostei. Quero avançar.", "discovery", True)
    assert out["qualification_update"]["action"] == "offer"
    assert out["qualification_update"]["changes"][0]["value"] == "advance"


@pytest.mark.parametrize("kind,kind_ok", [("factual", True), ("factual", False)])
def test_v1_a_doubt_without_question_mark_is_never_turned_into_an_invitation(monkeypatch, kind, kind_ok):
    # No fixed rule maps "quero avançar" to an offer: a pointed doubt in the same utterance stays a doubt.
    out = _advance_turn(monkeypatch, "Quero avançar, me diz o preço.", kind, kind_ok)
    assert out["qualification_update"]["action"] != "offer"
    assert "secretaria" not in out["response_text"]  # #61 D1: the invitation names the handoff


def test_v1_generation_prompt_tells_the_model_not_to_ask_anything_only_on_the_v1_path():
    from commercial_reasoner.service import llm
    req = ReasonRequest.model_validate(known_self("Oi."))
    legacy = llm.build_messages(req)[0]["content"]
    req._qualification_plan = QualificationUpdate.model_validate(FIXTURE["expected_update"])
    req._qualification_profile = {}
    v1 = llm.build_messages(req)[0]["content"]
    assert "não pergunte nada, nem o nome" in v1 and "não pergunte nada, nem o nome" not in legacy


def _generate_in_turn(*drafts):
    """Um rascunho por tentativa: (texto, pending_topic opcional)."""
    queue = iter(drafts)

    def generate(_req):
        text, *topic = next(queue)
        return GeneratedTurn(response_text=text, **({"pending_topic": topic[0]} if topic else {}))
    return generate


@pytest.mark.parametrize("drafts", [
    [("Claro! Qual nome posso usar para falar com você?",), ("", "informações gerais do curso")],  # medido
    [("Claro! Qual nome posso usar?",), ("E qual é o seu nome?",)],
    [("",), ("",)],
])
def test_v1_no_usable_draft_with_an_ask_plan_delivers_only_the_catalog_question(drafts):
    out = call(_opening("Oi, é para mim. Quero saber do curso."), kind="discovery", review=False,
               generate=_generate_in_turn(*drafts))
    update = out["qualification_update"]
    assert (update["action"], update["target"]) == ("ask", "contact_name")
    assert out["response_text"] == "Como posso chamar você?" and out["pending"] is None


@pytest.mark.parametrize("name,message,kind,drafts,outcome", [
    ("real pending", "Oi, é para mim. Qual a modalidade das aulas?", "discovery",
     [("Claro.", "a modalidade das aulas")] * 2, "continue"),
    ("escalation", "Oi, é para mim. Quero saber do curso.", "discovery", [("Vou chamar.",)], "escalate"),
])
def test_v1_catalog_only_fallback_never_applies_after_a_pending_or_an_escalation(name, message, kind, drafts, outcome):
    from commercial_reasoner.service.contract import Outcome
    gens = [GeneratedTurn(response_text=t, **({"pending_topic": r[0]} if (r := rest) else {}),
                          **({"outcome": Outcome.ESCALATE} if name == "escalation" else {}))
            for t, *rest in drafts]
    queue = iter(gens)
    out = call(_opening(message), kind=kind, review=False, generate=lambda _r: next(queue))
    assert out["outcome"] == outcome
    assert out["response_text"] != "Como posso chamar você?"
    if name == "real pending":
        assert out["qualification_update"]["action"] == "hold" and out["response_text"].startswith("Não tenho")


def test_v1_catalog_only_fallback_does_not_apply_to_other_plans_or_a_close():
    from commercial_reasoner.service.contract import Outcome
    answer = call(known_self("Onde fica a escola?"), review=False, draft="Fica no centro.")
    assert answer["qualification_update"]["action"] == "hold" and "?" not in answer["response_text"]
    closed = call(known_self("Obrigada, era só isso."), review=False,
                  generate=lambda _r: GeneratedTurn(response_text="Até logo!", outcome=Outcome.CLOSE))
    assert closed["outcome"] == "close" and "?" not in closed["response_text"]


INTENT_RULE = "Abertura geral"


def test_v1_both_prompts_say_that_a_general_opening_does_not_declare_intent():
    from commercial_reasoner.service import llm
    extraction = " ".join(llm._QUALIFICATION_EXTRACTION.split())
    proof = " ".join(llm._QUALIFICATION_PROOF.split())
    for text in (extraction, proof):
        assert '"quero saber do curso"' in text and "não declara intent" in text
        assert ("research exige dizer que está só pesquisando ou comparando; considering, que está "
                "pensando ou avaliando") in text and "advance, que quer avançar" in text


@pytest.mark.parametrize("value", ["research", "considering"])
def test_v1_an_intent_proposed_from_a_general_opening_is_rejected_and_the_name_is_asked(monkeypatch, value):
    # Real model (gpt-6-luna): "Quero saber do curso" came back as intent research/considering.
    from commercial_reasoner.service import llm
    message = "Oi, é para mim. Quero saber do curso."
    changes = [{"id": "beneficiary", "op": "set", "value": "self", "quote": "é para mim"},
               {"id": "intent", "op": "set", "value": value, "quote": "Quero saber do curso."}]
    _scripted(monkeypatch, [
        json.dumps({"facts": [], "changes": changes, "clear": [], "kind": "discovery", "age_rule": False}),
        '{"rejected":["intent"],"kind_ok":true}',
        '{"response_text":"Que bom ter você aqui.","technique":"SPIN","outcome":"continue","commitment_category":null}',
        '{"supported":true,"asks_goal":false}',
    ])
    out = json.loads(serialize(reason(ReasonRequest.model_validate(_opening(message)),
                                      llm.llm_generate, llm.llm_verify, llm.llm_extract)))
    update = out["qualification_update"]
    assert [c["id"] for c in update["changes"]] == ["beneficiary"]
    assert (update["action"], update["target"]) == ("ask", "contact_name")
    assert out["response_text"].endswith("Como posso chamar você?")


# --- Segunda medição: clear redundante e pause sem rascunho ---
PAUSE = "Entendi. Se surgir alguma dúvida, é só perguntar."
CORRECTION = "Mudei de ideia. Só posso estudar sábado de manhã. Qual turma combina comigo?"
SATURDAY_FACT = {"kind": "schedule_preference", "value": "sábado de manhã", "source": "customer",
                 "quote": "Só posso estudar sábado de manhã."}


@pytest.mark.parametrize("clear", [
    [{"kind": "schedule_preference", "quote": "Mudei de ideia."}],  # medido (gpt-6-luna)
    ["schedule_preference"],
])
def test_v1_clear_of_a_kind_that_gets_a_new_value_in_the_same_utterance_is_dropped(monkeypatch, clear):
    # Real model: the object in clear failed validation and the whole correction was lost; even as plain
    # text, clear next to the new fact of the same kind was refused. Saving the new value already replaces the old.
    _, facts, proposal = _proof(monkeypatch, CORRECTION, facts=[SATURDAY_FACT], clear=clear, kind="recommendation",
                                verdict={"rejected": [], "kind_ok": True}, data=known_self(CORRECTION, [NIGHT]))
    assert facts == [SATURDAY_FACT] and proposal.clear == [] and proposal.kind == "recommendation"


def test_v1_correction_with_redundant_clear_is_saved_end_to_end(monkeypatch):
    from commercial_reasoner.service import llm
    _scripted(monkeypatch, [
        json.dumps({"facts": [SATURDAY_FACT], "kind": "recommendation", "age_rule": False, "changes": [],
                    "clear": [{"kind": "schedule_preference", "quote": "Mudei de ideia."}]}),
        '{"rejected":[],"kind_ok":true}',
        '{"response_text":"A turma de sábado de manhã combina com você.","technique":"SPIN","outcome":"continue",'
        '"commitment_category":null}',
        '{"supported":true,"asks_goal":false}',
    ])
    out = json.loads(serialize(reason(ReasonRequest.model_validate(known_self(CORRECTION, [NIGHT])),
                                      llm.llm_generate, llm.llm_verify, llm.llm_extract)))
    assert [f["value"] for f in out["state_update"]["set"]] == ["sábado de manhã"]
    assert out["state_update"]["clear"] == []


def test_v1_rejected_new_fact_never_erases_the_old_value_because_of_the_normalization(monkeypatch):
    from commercial_reasoner.service import llm
    _scripted(monkeypatch, [
        json.dumps({"facts": [SATURDAY_FACT], "kind": "recommendation", "age_rule": False, "changes": [],
                    "clear": [{"kind": "schedule_preference", "quote": "Mudei de ideia."}]}),
        '{"rejected":["schedule_preference"],"kind_ok":true}',
        '{"response_text":"Temos turmas.","technique":"SPIN","outcome":"continue","commitment_category":null}',
        '{"supported":true,"asks_goal":false}',
    ])
    out = json.loads(serialize(reason(ReasonRequest.model_validate(known_self(CORRECTION, [NIGHT])),
                                      llm.llm_generate, llm.llm_verify, llm.llm_extract)))
    assert out["state_update"] == {"set": [], "clear": []}


@pytest.mark.parametrize("clear,kept", [
    ([{"kind": "goal", "quote": "Mudei de ideia."}], ["goal"]),  # sem fato novo: vira o kind e segue para a conferência
    (["goal"], ["goal"]),
])
def test_v1_clear_without_a_new_value_still_reaches_the_proof(monkeypatch, clear, kept):
    calls, _, proposal = _proof(monkeypatch, "Mudei de ideia. Não quero mais isso.", clear=clear,
                                verdict={"rejected": [], "kind_ok": True}, data=known_self("x", [GOAL]))
    assert proposal.clear == kept and len(calls) == 2


@pytest.mark.parametrize("clear", [
    [{"kind": "goal"}], [{"kind": "goal", "quote": "x", "extra": 1}], [{"kind": 7, "quote": "x"}],
    [{"kind": "goal", "quote": 7}], [7], ["desconhecido"],
])
def test_v1_any_other_clear_format_leaves_alone_and_holds_the_turn(monkeypatch, clear):
    # Item by item: the invalid clear leaves; an invalid clear makes the turn inconclusive (hold).
    _, facts, proposal = _proof(monkeypatch, "Mudei de ideia.", clear=clear, verdict=None, kind="discovery",
                                data=known_self("x", [GOAL]))
    assert facts == [] and proposal.clear == [] and proposal.kind == "inconclusive"


def test_v1_clear_that_is_not_a_list_still_refuses_the_whole_utterance(monkeypatch):
    from commercial_reasoner.service import llm
    _scripted(monkeypatch, ['{"facts":[],"changes":[],"clear":"goal","kind":"discovery","age_rule":false}'])
    req = ReasonRequest.model_validate(known_self("x", [GOAL]))
    assert llm.llm_extract(req) == [] and req._qualification_proposal is None


def test_v1_class_choice_clear_object_without_retraction_is_still_rejected(monkeypatch):
    from commercial_reasoner.service import llm
    _scripted(monkeypatch, [
        json.dumps({"facts": [], "changes": [], "kind": "recommendation", "age_rule": False,
                    "clear": [{"kind": "class_choice", "quote": "Qual turma combina comigo?"}]}),
        '{"rejected":[],"kind_ok":true}',
        '{"response_text":"Sábado.","technique":"SPIN","outcome":"continue","commitment_category":null}',
        '{"supported":true,"asks_goal":false}',
    ])
    out = json.loads(serialize(reason(ReasonRequest.model_validate(
        known_self("Qual turma combina comigo?", [NIGHT, CHOICE])), llm.llm_generate, llm.llm_verify, llm.llm_extract)))
    assert out["state_update"] == {"set": [], "clear": []} and out["qualification_update"]["action"] == "hold"


RESEARCH = "É para mim. Estou só pesquisando."
RESEARCH_CHANGES = [{"id": "beneficiary", "op": "set", "value": "self", "quote": "É para mim."},
                    {"id": "intent", "op": "set", "value": "research", "quote": "Estou só pesquisando."}]


@pytest.mark.parametrize("drafts", [[("",), ("",)], [("Entendi, obrigada?",), ("",)]])
def test_v1_pause_without_a_draft_delivers_the_fixed_text_and_keeps_pause(drafts):
    # Real model: empty text twice on a research pause; the customer asked nothing, "Não tenho informação segura" is wrong.
    out = call(payload(RESEARCH), changes=RESEARCH_CHANGES, kind="discovery", review=False,
               generate=_generate_in_turn(*drafts))
    assert out["qualification_update"]["action"] == "pause" and out["response_text"] == PAUSE
    assert out["outcome"] == "continue" and out["pending"] is None
    assert out["commitment_category"] in (None, "outro")
    assert [c["id"] for c in out["qualification_update"]["changes"]] == ["beneficiary", "intent"]


# #61 I2 (decided): a message without a question gets the courtesy whatever the label, so the former
# ("factual", RESEARCH) case is now covered by C61-01 in test_issue_61_conversational_acts.py.
@pytest.mark.parametrize("name,message,kind,drafts", [
    ("question", "É para mim. Estou só pesquisando. Quanto dura?", "discovery", [("",), ("",)]),
    ("factual", "É para mim. Estou só pesquisando. Quanto custa?", "factual", [("",), ("",)]),
    ("pending to a question", "É para mim. Estou só pesquisando. Quanto dura?", "discovery", [("Ok.", "a duração")] * 2),
])
def test_v1_pause_fixed_text_never_covers_a_question_or_a_pending(name, message, kind, drafts):
    changes = [dict(c, quote=c["quote"]) for c in RESEARCH_CHANGES]
    queue = iter([GeneratedTurn(response_text=t, **({"pending_topic": r[0]} if (r := rest) else {}))
                  for t, *rest in drafts])
    out = call(payload(message), changes=changes, kind=kind, review=False, generate=lambda _r: next(queue))
    assert out["response_text"] != PAUSE


def test_v1_pause_fixed_text_replaces_vetoed_drafts_after_a_declaration_without_question():
    # Convergence: a vetoed draft never goes out, and a customer who asked nothing gets the engine's sentence.
    changes = [dict(c, quote=c["quote"]) for c in RESEARCH_CHANGES]
    queue = iter([GeneratedTurn(response_text="Tudo bem."), GeneratedTurn(response_text="Sem problemas.")])
    out = call(payload(RESEARCH), changes=changes, kind="discovery", review=False, generate=lambda _r: next(queue))
    assert out["response_text"] == PAUSE and out["qualification_update"]["action"] == "pause"


def test_v1_a_bare_yes_after_the_pause_text_is_not_an_accepted_invitation():
    data = known_self("Sim", history=[{"role": "user", "text": RESEARCH}, {"role": "bot", "text": PAUSE}])
    out = call(data, kind="factual")
    assert out["qualification_update"]["action"] == "hold" and out["qualification_update"]["changes"] == []


# --- Regra geral: cada item é validado sozinho; o item inválido sai e os demais continuam ---
OK = {"rejected": [], "kind_ok": True}
SAT_CHANGE = {"id": "schedule_preference", "op": "set", "value": "sábado de manhã",
              "quote": "Só posso estudar sábado de manhã."}
INTENT_CHANGE = {"id": "intent", "op": "set", "value": "advance", "quote": "Quero avançar."}


def _one(monkeypatch, message, *, changes=(), facts=(), clear=(), kind="discovery", age_rule=False, data=None):
    return _proof(monkeypatch, message, changes=changes, facts=facts, clear=clear, kind=kind, age_rule=age_rule,
                  verdict=OK, data=data or known_self(message, [NIGHT]))


def test_v1_state_field_repeated_in_changes_with_the_same_value_counts_once(monkeypatch):
    # Real model: the same schedule came as a fact and as changes {"id": "schedule_preference", "op": "set"}.
    _, facts, proposal = _one(monkeypatch, CORRECTION, facts=[SATURDAY_FACT], changes=[SAT_CHANGE], kind="recommendation")
    assert facts == [SATURDAY_FACT] and proposal.changes == [] and proposal.kind == "recommendation"


def test_v1_state_field_only_in_changes_becomes_a_fact_with_the_same_quote(monkeypatch):
    _, facts, proposal = _one(monkeypatch, CORRECTION, changes=[SAT_CHANGE], kind="recommendation")
    assert facts == [SATURDAY_FACT] and proposal.changes == []


def test_v1_state_field_with_different_values_in_both_slots_drops_every_item_of_it(monkeypatch):
    other = dict(SAT_CHANGE, value="à noite")
    calls, facts, proposal = _one(monkeypatch, CORRECTION, facts=[SATURDAY_FACT], changes=[other], kind="recommendation")
    assert facts == [] and proposal.changes == [] and len(calls) == 1  # nothing left to prove


@pytest.mark.parametrize("bad", [{"id": "intent", "op": "set", "value": "advance"},  # sem citação
                                 {"id": "intent", "op": "set", "value": "nunca", "quote": "Quero avançar."},
                                 {"id": "intent", "op": "set", "value": "advance", "quote": "Quero avançar.", "x": 1},
                                 {"id": "desconhecido", "op": "set", "value": "a", "quote": "Quero avançar."},
                                 "texto", 7, None])
def test_v1_an_invalid_change_leaves_alone_and_the_valid_ones_stay(monkeypatch, bad):
    good = {"id": "contact_name", "op": "set", "value": "Ana", "quote": "Sou a Ana."}
    data = known_self("Sou a Ana. Quero avançar.")
    data["qualification"]["known"] = [i for i in data["qualification"]["known"] if i["id"] != "contact_name"]
    _, facts, proposal = _one(monkeypatch, "Sou a Ana. Quero avançar.", changes=[good, bad], facts=[MOTO_GOAL | {
        "quote": "Quero avançar."}], data=data)
    assert [c.id for c in proposal.changes] == ["contact_name"] and proposal.kind == "discovery"
    assert [f["kind"] for f in facts] == ["goal"]


def test_v1_an_invalid_fact_leaves_alone_and_the_valid_ones_stay(monkeypatch):
    _, facts, proposal = _one(monkeypatch, "Quero avançar. Quero trabalhar em clínica.", changes=[INTENT_CHANGE],
                              facts=[GOAL_QUOTE, {"kind": "goal", "value": "x"}, "texto", {"kind": ["goal"], "value": "x",
                                     "source": "customer", "quote": "x"}])
    assert [f["value"] for f in facts] == ["trabalhar em clínica"] and [c.id for c in proposal.changes] == ["intent"]


def test_v1_the_same_id_twice_counts_once_if_identical_and_drops_every_item_if_not(monkeypatch):
    _, _, same = _one(monkeypatch, "Quero avançar.", changes=[INTENT_CHANGE, dict(INTENT_CHANGE)])
    _, _, different = _one(monkeypatch, "Quero avançar.", changes=[INTENT_CHANGE, dict(INTENT_CHANGE, value="research")])
    assert [c.id for c in same.changes] == ["intent"] and different.changes == []


@pytest.mark.parametrize("changes", [
    [{"id": "beneficiary", "op": "set", "value": "talvez", "quote": "é para mim"}],  # valor inválido
    [{"id": "beneficiary", "op": "set", "value": "self", "quote": "é para mim"},
     {"id": "beneficiary", "op": "set", "value": "other", "quote": "é para mim"}],  # duplicado, valores diferentes
    [{"id": "beneficiary", "op": "set", "value": "self"}],  # sem evidência
])
def test_v1_an_invalid_beneficiary_still_refuses_the_whole_utterance(monkeypatch, changes):
    _, facts, proposal = _one(monkeypatch, "Oi, é para mim. Quero trabalhar em clínica.", changes=changes,
                              facts=[GOAL_QUOTE], data=_opening("Oi, é para mim. Quero trabalhar em clínica."))
    assert facts == [] and proposal is None


@pytest.mark.parametrize("name,payload_", [
    ("kind inválido", {"kind": "qualquer"}), ("age_rule não booleano", {"age_rule": "false"}),
    ("facts não lista", {"facts": "x"}), ("changes não lista", {"changes": {}}),
    ("fatos demais", {"facts": [GOAL_QUOTE] * 11}),
    ("changes demais", {"changes": [dict(INTENT_CHANGE, id=i) for i in range(10)]}),
    ("clear demais", {"clear": ["goal"] * 5}),
])
def test_v1_unreadable_or_over_limit_shapes_still_refuse_the_whole_utterance(monkeypatch, name, payload_):
    from commercial_reasoner.service import llm
    base_ = {"facts": [], "changes": [], "clear": [], "kind": "discovery", "age_rule": False}
    _scripted(monkeypatch, [json.dumps({**base_, **payload_})])
    req = ReasonRequest.model_validate(known_self("Quero avançar."))
    assert llm.llm_extract(req) == [] and req._qualification_proposal is None


@pytest.mark.parametrize("op,extra", [("decline", {}), ("reopen", {}), ("clear", {})])
def test_v1_an_invalid_decline_reopen_or_clear_leaves_alone_and_the_turn_does_not_insist(monkeypatch, op, extra):
    bad = {"id": "goal", "op": op, "quote": "Quero avançar.", "value": "x"}  # value só vale em set
    _, facts, proposal = _one(monkeypatch, "Quero avançar. Quero trabalhar em clínica.", changes=[INTENT_CHANGE, bad],
                              facts=[GOAL_QUOTE], kind="discovery")
    assert [c.id for c in proposal.changes] == ["intent"] and [f["kind"] for f in facts] == ["goal"]
    assert proposal.kind == "inconclusive"


def test_v1_an_invalid_plain_set_does_not_make_the_turn_inconclusive(monkeypatch):
    _, _, proposal = _one(monkeypatch, "Quero avançar.", changes=[INTENT_CHANGE, {"id": "intent2", "op": "set"}])
    assert proposal.kind == "discovery"


def test_v1_a_dropped_student_age_takes_the_derived_age_eligibility_with_it(monkeypatch):
    changes = [{"id": "student_age", "op": "set", "value": "catorze", "quote": "Ela tem 14 anos."},
               {"id": "age_eligible", "op": "set", "value": True, "quote": "Ela tem 14 anos."}]
    _, facts, proposal = _one(monkeypatch, "Ela tem 14 anos. Quero trabalhar em clínica.", changes=changes,
                              facts=[GOAL_QUOTE], age_rule=True)
    assert proposal.changes == [] and [f["kind"] for f in facts] == ["goal"]


# Travas de supported_changes e do estado (reasoning), item a item
def test_v1_a_misattributed_student_name_leaves_alone_and_beneficiary_and_goal_stay():
    # Real model: student_name "Ana" quoting "Sou a mãe da Ana" took beneficiary and goal down with it.
    name = {"id": "student_name", "op": "set", "value": "Ana", "quote": "Sou a mãe da Ana"}
    benef = dict(BENEFICIARY, quote="Sou a mãe da Ana")
    out = call(payload(MOTORCYCLES), changes=[benef, name], facts=[MOTO_GOAL], kind="discovery")
    assert [c["id"] for c in out["qualification_update"]["changes"]] == ["beneficiary"]
    assert [f["kind"] for f in out["state_update"]["set"]] == ["goal"]


@pytest.mark.parametrize("bad", [
    {"id": "intent", "op": "set", "value": "advance", "quote": "texto que não está na fala"},
    {"id": "intent", "op": "set", "value": "advance", "quote": "Sim"},
    {"id": "intent", "op": "set", "value": "advance", "quote": "Quanto custa o curso?"},
])
def test_v1_invalid_evidence_in_one_change_leaves_only_that_change_out(bad):
    out = call(known_self("Quanto custa o curso? Quero trabalhar em clínica."), changes=[bad], facts=[GOAL_QUOTE],
               kind="discovery")
    assert out["qualification_update"]["changes"] == []
    assert [f["kind"] for f in out["state_update"]["set"]] == ["goal"]


def test_v1_a_decline_without_a_gap_leaves_alone_holds_and_keeps_the_fact():
    decline = {"id": "goal", "op": "decline", "quote": "Prefiro não dizer."}
    out = call(known_self("Prefiro não dizer. Só posso estudar sábado de manhã.", [GOAL]), changes=[decline],
               facts=[SATURDAY_FACT], kind="discovery")
    assert out["qualification_update"]["changes"] == [] and out["qualification_update"]["action"] == "hold"
    assert [f["kind"] for f in out["state_update"]["set"]] == ["schedule_preference"]


def test_v1_a_class_choice_clear_without_retraction_leaves_alone_and_holds_but_the_fact_stays():
    out = run(known_self("Só posso estudar sábado de manhã.", [NIGHT, CHOICE]), kind="recommendation",
               facts=[SATURDAY_FACT | {"quote": "Só posso estudar sábado de manhã."}], clear=["class_choice"])
    assert out["state_update"]["clear"] == [] and out["qualification_update"]["action"] == "hold"
    assert [f["kind"] for f in out["state_update"]["set"]] == ["schedule_preference"]


def test_v1_a_clear_of_something_never_recorded_leaves_alone_and_holds():
    out = run(known_self("Só posso estudar sábado de manhã."), kind="recommendation", clear=["goal"],
               facts=[SATURDAY_FACT])
    assert out["state_update"]["clear"] == [] and out["qualification_update"]["action"] == "hold"
    assert [f["kind"] for f in out["state_update"]["set"]] == ["schedule_preference"]


def test_v1_a_redundant_clear_next_to_the_new_value_is_dropped_without_holding_the_turn():
    out = run(known_self("Só posso estudar sábado de manhã.", [NIGHT]), kind="discovery", clear=["schedule_preference"],
               facts=[SATURDAY_FACT])
    assert out["state_update"]["clear"] == []
    assert [f["value"] for f in out["state_update"]["set"]] == ["sábado de manhã"]
    assert out["qualification_update"]["action"] != "hold"


# --- Recusar um item não pode deixar o turno convidar sobre um valor desatualizado ---
FIFTEEN = "Ela tem 15 anos e não atende ao requisito."
SEVENTEEN = "Ela tem 17 anos e atende ao requisito."


def _age_changes(age, eligible, quote):
    return [{"id": "student_age", "op": "set", "value": age, "quote": quote},
            {"id": "age_eligible", "op": "set", "value": eligible, "quote": quote}]


def _age_policy(message, **kwargs):
    return age_data("age_eligible", age=None, fit="unknown", schedule=None, message=message, **kwargs)


@pytest.mark.parametrize("message,age,eligible", [(FIFTEEN, 15, False), (SEVENTEEN, 17, True)])
def test_v1_age_not_collected_by_the_policy_never_takes_the_collected_eligibility_with_it(message, age, eligible):
    # Policy that only collects age_eligible: student_age leaves just for not being collected.
    out = run(_age_policy(message), _age_changes(age, eligible, message), kind="age_question", age_rule=True)
    update = out["qualification_update"]
    assert [(c["id"], c["value"]) for c in update["changes"]] == [("age_eligible", eligible)]
    assert update["action"] != "offer" and (eligible or update["action"] == "hold")


def test_v1_negative_eligibility_stays_when_the_age_is_reproved_but_positive_leaves_and_holds(monkeypatch):
    for eligible in (False, True):
        message = FIFTEEN if eligible is False else SEVENTEEN
        _, _, proposal = _proof(monkeypatch, message, changes=_age_changes(15 if not eligible else 17, eligible, message),
                                kind="age_question", age_rule=True, data=_age_policy(message),
                                verdict={"rejected": ["student_age"], "kind_ok": True})
        if eligible:
            assert proposal.changes == [] and proposal.kind == "inconclusive"
        else:
            assert [(c.id, c.value) for c in proposal.changes] == [("age_eligible", False)]


def test_v1_age_that_is_invalid_for_another_reason_takes_only_the_positive_eligibility(monkeypatch):
    bad_age = {"id": "student_age", "op": "set", "value": "quinze", "quote": "Ela tem 15 anos"}
    for eligible, kept in ((True, []), (False, [("age_eligible", False)])):
        _, _, proposal = _proof(monkeypatch, FIFTEEN, kind="age_question", age_rule=True, data=_age_policy(FIFTEEN),
                                changes=[bad_age, {"id": "age_eligible", "op": "set", "value": eligible,
                                                   "quote": "não atende ao requisito"}], verdict=OK)
        assert [(c.id, c.value) for c in proposal.changes] == kept
        assert (proposal.kind == "inconclusive") is (eligible is True)


def _held(proposal):
    return proposal is not None and proposal.kind == "inconclusive"


def test_v1_a_refused_correction_of_a_value_in_force_holds_the_turn_keeping_the_old_value(monkeypatch):
    # Eligibility true in force; "na verdade ela tem 15" refused: the turn must not invite on the old value.
    message = "Na verdade ela tem 15 anos e não atende ao requisito."
    change = {"id": "age_eligible", "op": "set", "value": False, "quote": "não atende ao requisito"}
    _, _, refused = _proof(monkeypatch, message, changes=[change], kind="age_question", age_rule=True,
                           data=age_data("age_eligible", age=True, fit="pass", schedule=None, message=message),
                           verdict={"rejected": ["age_eligible"], "kind_ok": True})
    assert _held(refused) and refused.changes == []
    # Schedule in force (night) and the new schedule refused: old value intact, hold.
    _, facts, refused = _proof(monkeypatch, CORRECTION, facts=[SATURDAY_FACT], kind="recommendation",
                               data=known_self(CORRECTION, [NIGHT]),
                               verdict={"rejected": ["schedule_preference"], "kind_ok": True})
    assert _held(refused) and facts == []


def test_v1_a_refused_item_on_an_empty_field_does_not_block(monkeypatch):
    _, _, proposal = _proof(monkeypatch, CORRECTION, facts=[SATURDAY_FACT], kind="recommendation",
                            data=known_self(CORRECTION), verdict={"rejected": ["schedule_preference"], "kind_ok": True})
    assert proposal.kind == "recommendation"
    # Refusing the same value already in force is not a correction either.
    _, _, proposal = _proof(monkeypatch, CORRECTION, facts=[NIGHT | {"quote": "Só posso estudar sábado de manhã."}],
                            kind="recommendation", data=known_self(CORRECTION, [NIGHT]),
                            verdict={"rejected": ["schedule_preference"], "kind_ok": True})
    assert proposal.kind == "recommendation"


@pytest.mark.parametrize("kind", ["objection", "constraint"])
def test_v1_a_refused_impediment_holds_the_turn(monkeypatch, kind):
    fact_ = {"kind": kind, "value": "acha caro", "source": "customer", "quote": "Acho caro."}
    _, facts, proposal = _proof(monkeypatch, "Acho caro. Quero avançar.", facts=[fact_], changes=[INTENT_CHANGE],
                                kind="discovery", data=full("Acho caro. Quero avançar.", intent=None),
                                verdict={"rejected": [kind], "kind_ok": True})
    assert facts == [] and _held(proposal) and [c.id for c in proposal.changes] == ["intent"]


@pytest.mark.parametrize("bad", [{"id": "goal", "op": "decline", "quote": "Prefiro não dizer."},
                                 {"id": "goal", "op": "reopen", "quote": "Quero retomar."}])
def test_v1_a_decline_or_reopen_refused_by_the_proof_holds_the_turn(monkeypatch, bad):
    _, _, proposal = _proof(monkeypatch, "Prefiro não dizer. Quero retomar.", changes=[bad, INTENT_CHANGE | {
        "quote": "Quero retomar."}], kind="discovery", data=known_self("x"),
        verdict={"rejected": ["goal"], "kind_ok": True})
    assert _held(proposal) and [c.id for c in proposal.changes] == ["intent"]


def test_v1_a_clear_refused_by_the_proof_holds_the_turn(monkeypatch):
    _, _, proposal = _proof(monkeypatch, "Mudei de ideia.", clear=["goal"], kind="discovery",
                            data=known_self("x", [GOAL]), verdict={"rejected": ["goal"], "kind_ok": True})
    assert _held(proposal) and proposal.clear == []


def test_v1_in_the_state_locks_a_refused_correction_holds_and_an_empty_field_does_not():
    wrong = {"id": "intent", "op": "set", "value": "advance", "quote": "texto que não está na fala"}
    held = call(full("Quero estudar à noite.", intent="research"), changes=[wrong], kind="discovery")
    assert held["qualification_update"]["action"] != "offer"
    assert held["qualification_update"]["action"] in {"hold", "pause"}
    free = call(known_self("Quero estudar à noite."), changes=[wrong], kind="discovery")
    assert free["qualification_update"]["action"] == "ask"  # no value in force, nothing to protect
    # A fact dropped by the engine whose kind has a different value in force holds too.
    outdated = call(known_self("Só posso sábado de manhã.", [NIGHT]), facts=[SATURDAY_FACT | {"quote": "não dito"}],
                    kind="discovery")
    assert outdated["qualification_update"]["action"] == "hold"
    empty = call(known_self("Só posso sábado de manhã."), facts=[SATURDAY_FACT | {"quote": "não dito"}], kind="discovery")
    assert empty["qualification_update"]["action"] != "hold"


@pytest.mark.parametrize("change", [
    {"id": ["intent"], "op": "set", "value": "advance", "quote": "Quero avançar."},
    {"id": "intent", "op": ["set"], "value": "advance", "quote": "Quero avançar."},
    {"id": {"x": 1}, "op": "set", "value": "advance", "quote": "Quero avançar."},
])
def test_v1_malformed_unhashable_items_leave_alone_without_aborting_the_turn(monkeypatch, change):
    # Codex review (P2): a list in id/op made the set membership raise and aborted reasoning.
    calls, facts, proposal = _proof(monkeypatch, "Quero avançar. Quero trabalhar em clínica.", changes=[change],
                                    facts=[GOAL_QUOTE, {"kind": ["goal"], "value": "x", "source": "customer",
                                                        "quote": "x"}], clear=[["goal"], {"a": 1}], verdict=OK,
                                    data=known_self("Quero avançar. Quero trabalhar em clínica."))
    assert [f["kind"] for f in facts] == ["goal"] and proposal is not None and proposal.changes == []


@pytest.mark.parametrize("fact_", [
    {"kind": "beneficiary", "value": "self", "quote": "é para mim"},  # sem source
    {"kind": "beneficiary", "value": "self", "source": "customer", "quote": "é para mim", "x": 1},
    {"kind": "beneficiary", "value": "self", "source": "customer", "quote": "é para mim?"},
])
def test_v1_a_malformed_beneficiary_fact_refuses_the_whole_utterance(monkeypatch, fact_):
    # Codex review (P2): the other declarations must not survive against an unvalidated beneficiary.
    message = "Oi, é para mim. Quero trabalhar em clínica."
    _, facts, proposal = _one(monkeypatch, message, facts=[fact_, GOAL_QUOTE], data=_opening(message))
    assert facts == [] and proposal is None


# --- Idade declarada vira age_eligible quando a política só coleta age_eligible (medição real, c88e3e4) ---
def test_v1_extraction_prompt_converts_the_declared_age_with_the_published_minimum_review():
    from commercial_reasoner.service import llm
    extraction = " ".join(llm._QUALIFICATION_EXTRACTION.split())
    proof = " ".join(llm._QUALIFICATION_PROOF.split())
    assert "nunca invente o mínimo" in extraction and "compare com ele a idade declarada" in extraction
    assert "age_eligible está configurado e student_age não, registre a idade declarada como age_eligible=true" in extraction
    assert "Se os dois estão configurados, registre os dois." in extraction and "Nunca registre campo não configurado." in extraction
    assert "use age_rule=false e nenhum age_eligible" in extraction and "não registra idade" in extraction
    assert "Não deduza idade mínima" not in extraction
    assert "convertida em age_eligible" in proof and "reprove a que contradiz o mínimo publicado" in proof


def _age_turn(monkeypatch, message, age, eligible, *, rule=True):
    """Extractor answering with the age it heard (student_age) or the converted eligibility."""
    from commercial_reasoner.service import llm
    quote = message.split(". ")[1].rstrip(".")
    changes = [] if eligible is None else [{"id": "age_eligible", "op": "set", "value": eligible, "quote": quote}]
    _scripted(monkeypatch, [
        json.dumps({"facts": [], "changes": changes, "clear": [], "kind": "age_question" if rule else "discovery",
                    "age_rule": rule}),
        json.dumps({"rejected": [], "kind_ok": True}),
        '{"response_text":"Entendi.","technique":"SPIN","outcome":"continue","commitment_category":null}',
        '{"supported":true,"asks_goal":false}',
    ] * 2)
    data = age_data("age_eligible", age=None, fit="unknown", schedule=None, message=message)
    return json.loads(serialize(reason(ReasonRequest.model_validate(data), llm.llm_generate, llm.llm_verify,
                                       llm.llm_extract)))


@pytest.mark.parametrize("message,eligible", [
    ("É para minha filha Ana. Ela tem 17 anos e quer consertar motos.", True),
    ("É para minha filha Ana. Ela tem 15 anos e quer consertar motos.", False),
])
def test_v1_declared_age_converted_to_age_eligible_is_recorded_and_never_invites_when_false(monkeypatch, message, eligible):
    out = _age_turn(monkeypatch, message, None, eligible)
    update = out["qualification_update"]
    assert [(c["id"], c["value"]) for c in update["changes"]] == [("age_eligible", eligible)]
    if eligible:
        assert update["action"] not in {"hold", "offer"}
    else:  # age impediment: the plan holds in identification, never invites
        assert (update["action"], update["phase"]) == ("hold", "identificar")


def test_v1_no_published_minimum_records_nothing_about_age(monkeypatch):
    out = _age_turn(monkeypatch, "É para minha filha Ana. Ela tem 17 anos e quer consertar motos.", None, None, rule=False)
    update = out["qualification_update"]
    assert update["changes"] == [] and update["action"] != "offer"


# --- Codex review (P2) sobre 03b24c0: item descartado por colisão também segura o turno ---
def test_v1_a_conflicting_change_that_corrects_a_value_in_force_holds_even_if_the_fact_repeats_it(monkeypatch):
    # Fact repeats the schedule in force while the change carries a correction: both leave, the turn holds.
    repeats = SATURDAY_FACT | {"value": NIGHT["value"], "quote": CORRECTION.split(". ")[0] + "."}
    change = dict(SAT_CHANGE, quote="Só posso estudar sábado de manhã.")
    message = CORRECTION
    _, facts, proposal = _proof(monkeypatch, message, facts=[repeats], changes=[change], kind="discovery",
                                data=known_self(message, [NIGHT]), verdict=OK)
    assert facts == [] and proposal.changes == [] and proposal.kind == "inconclusive"


@pytest.mark.parametrize("op,quote", [("decline", "Prefiro não dizer."), ("reopen", "Quero retomar.")])
def test_v1_a_decline_or_reopen_colliding_with_a_fact_of_the_same_field_holds_the_turn(op, quote):
    message = f"{quote} Quero trabalhar em clínica."
    data = known_self(message)
    if op == "reopen":
        data["qualification"]["declined"] = ["goal"]
    else:
        data["qualification"].update(asked=["goal"], focus="goal")
    out = call(data, changes=[{"id": "goal", "op": op, "quote": quote}], facts=[GOAL_QUOTE], kind="discovery")
    update = out["qualification_update"]
    assert update["changes"] == [] and update["action"] == "hold"


@pytest.mark.parametrize("op", ["decline", "reopen"])
@pytest.mark.parametrize("ident", [None, ["goal"], 7])
def test_v1_a_refusal_with_a_malformed_field_id_still_holds_the_turn(monkeypatch, op, ident):
    # Codex review (P2): the recognized operation holds even when the id cannot be read.
    quote = "Prefiro não dizer meu objetivo."
    bad = {"op": op, "quote": quote} if ident is None else {"id": ident, "op": op, "quote": quote}
    _, _, proposal = _one(monkeypatch, quote + " Quero avançar.", changes=[INTENT_CHANGE, bad],
                          data=known_self(quote + " Quero avançar."))
    assert [c.id for c in proposal.changes] == ["intent"] and proposal.kind == "inconclusive"


# --- "Sim" depois do convite comprovado para informar valores; offer com os dois rascunhos vetados ---
PRICE_INVITE = "Se quiser, posso informar os valores do curso."
PRICES = {"prices": [{"modality": "upfront", "value": 1500.0, "description": None}], "other_numbers": []}
PRICE_DRAFT = "O valor à vista do curso é R$ 1.500,00."


def _invite_data(message="Sim", history=None, *, prices=PRICES, intent="research", **extra):
    data = full(message, intent=intent, **extra)
    data["history"] = [{"role": "user", "text": "É para mim. Quero consertar motos. Estou só pesquisando."},
                       {"role": "bot", "text": PRICE_INVITE}] if history is None else history
    if prices is not None:
        data["grounded_facts"] = prices
    return data


@pytest.mark.parametrize("text,recognized", [
    ("Se quiser, posso informar os valores do curso.", True),
    ("Quer que eu informe o valor?", True),
    ("Quer receber os valores?", True),
    ("Posso enviar o investimento do curso?", True),
    ("Gostei de saber. Se quiser, posso informar os valores.", True),
    ("Se quiser, posso informar a data de início.", False),  # outro assunto
    ("Se quiser, posso informar os valores do curso e a data de início.", False),  # dois assuntos
    ("Não posso informar os valores.", False),
    ("Posso informar os valores depois da matrícula.", False),  # condição
    ("Qual horário você prefere? Se quiser, posso informar os valores.", False),  # outra pergunta antes
    ("Os valores do curso são R$ 1.500,00.", False),
    ("", False),
])
def test_v1_the_price_invitation_is_recognized_by_a_fixed_conservative_rule(text, recognized):
    from commercial_reasoner.service.reasoning import invites_price
    assert invites_price(text) is recognized


@pytest.mark.parametrize("reply", ["Sim", "Pode ser", "Claro", "Ok"])
@pytest.mark.parametrize("kind", ["inconclusive", "factual", "discovery"])
def test_v1_a_bare_yes_after_the_proven_price_invitation_answers_with_the_published_price(reply, kind):
    out = call(_invite_data(reply), kind=kind, draft=PRICE_DRAFT)
    update = out["qualification_update"]
    assert (update["action"], update["changes"]) == ("answer", [])
    assert out["response_text"] == PRICE_DRAFT and out["state_update"] == {"set": [], "clear": []}
    assert "?" not in out["response_text"]


def test_v1_the_generator_is_told_to_answer_with_the_published_prices_only_after_the_accepted_invitation():
    from commercial_reasoner.service import llm
    seen = []

    def generate(req):
        seen.append(llm.build_messages(req)[0]["content"])
        return GeneratedTurn(response_text=PRICE_DRAFT)

    call(_invite_data("Sim"), kind="inconclusive", generate=generate)
    call(_invite_data("Sim", history=[]), kind="inconclusive", generate=generate)
    assert "aceitou o convite para informar os valores" in seen[0]
    assert len(seen) == 1  # #61 C61-15: without adjacency the yes is an ambiguity with the fixed courtesy, no draft


def test_v1_when_no_draft_is_approved_the_accepted_price_invitation_gets_the_fixed_published_price():
    out = call(_invite_data("Sim"), kind="inconclusive", draft="Texto vetado.", review=False)
    assert out["qualification_update"]["action"] == "answer"
    assert out["response_text"] == PRICE_DRAFT and "vetado" not in out["response_text"]
    # Same gate as any text: a published price that the fixed text must match.
    assert out["commitment_category"] == "preco"


def test_v1_the_accepted_price_invitation_never_records_intent_payer_or_class_choice():
    change = {"id": "intent", "op": "set", "value": "advance", "quote": "Sim"}
    out = call(_invite_data("Sim"), kind="inconclusive", changes=[change],
               facts=[{"kind": "class_choice", "value": "sábado", "source": "customer", "quote": "Sim"}],
               draft=PRICE_DRAFT)
    assert out["qualification_update"]["changes"] == [] and out["state_update"]["set"] == []


@pytest.mark.parametrize("name,data,reply,kind", [
    ("sem comprovante: último item é do cliente", _invite_data("Sim", history=[
        {"role": "bot", "text": PRICE_INVITE}, {"role": "user", "text": "Quero consertar motos."}]), "Sim", "inconclusive"),
    ("sem histórico", _invite_data("Sim", history=[]), "Sim", "inconclusive"),
    ("convite escrito pelo cliente", _invite_data("Sim", history=[
        {"role": "user", "text": PRICE_INVITE}]), "Sim", "inconclusive"),
    ("convite sobre outro assunto", _invite_data("Sim", history=[
        {"role": "bot", "text": "Se quiser, posso informar a data de início."}]), "Sim", "inconclusive"),
    ("convite com outra pergunta antes", _invite_data("Sim", history=[
        {"role": "bot", "text": "Qual horário você prefere? Se quiser, posso informar os valores."}]), "Sim", "inconclusive"),
    ("texto do esclarecimento", _invite_data("Sim", history=[
        {"role": "bot", "text": "Só para esclarecer: o curso é para você ou para outra pessoa?"}]), "Sim", "inconclusive"),
    ("texto da pausa", _invite_data("Sim", history=[
        {"role": "bot", "text": "Entendi. Se surgir alguma dúvida, é só perguntar."}]), "Sim", "inconclusive"),
    ("acho que sim", _invite_data("Acho que sim"), "Acho que sim", "inconclusive"),
    ("não", _invite_data("Não"), "Não", "inconclusive"),
    ("sem preço publicado", _invite_data("Sim", prices=None), "Sim", "inconclusive"),
    ("sem preço à vista publicado", _invite_data("Sim", prices={"prices": [
        {"modality": "installment", "value": 300.0, "description": None}], "other_numbers": []}), "Sim", "inconclusive"),
])
def test_v1_controls_that_must_stay_in_hold(name, data, reply, kind):
    out = call(data, kind=kind, draft="Entendi.")
    assert out["qualification_update"]["action"] == "hold", name
    assert "1.500" not in out["response_text"], name


def test_v1_an_open_focus_blocks_the_accepted_price_invitation():
    data = _invite_data("Sim", intent=None)
    data["qualification"].update(asked=["intent"], focus="intent")
    out = call(data, kind="inconclusive", draft="Que bom.")
    assert out["qualification_update"]["action"] == "hold"


def test_v1_a_change_of_student_a_blocked_kind_or_a_refused_correction_still_block_the_accepted_invitation():
    other = {"id": "beneficiary", "op": "set", "value": "other", "quote": "Sim"}
    out = call(_invite_data("Sim"), kind="inconclusive", changes=[other], draft=PRICE_DRAFT)
    assert out["qualification_update"]["action"] == "clarify"
    out = call(_invite_data("Sim"), kind="blocked", draft=PRICE_DRAFT)
    assert out["qualification_update"]["action"] == "hold"
    # "Sim" quoted as a new intent corrects the one in force and is refused: the turn holds.
    advance = {"id": "intent", "op": "set", "value": "advance", "quote": "Sim"}
    out = call(_invite_data("Sim"), kind="inconclusive", changes=[advance], draft=PRICE_DRAFT)
    assert out["qualification_update"]["action"] == "hold" and out["qualification_update"]["changes"] == []


def test_v1_a_vetoed_offer_after_a_declaration_delivers_only_the_fixed_invitation():
    # Real model (Q4.2): "Gostei. Quero avançar." with a complete record; both drafts vetoed.
    out = call(full("Gostei. Quero avançar.", intent="advance"), kind="discovery", draft="Texto vetado.", review=False)
    update = out["qualification_update"]
    assert update["action"] == "offer" and out["response_text"] == "Quer que eu passe seu atendimento para a secretaria?"
    assert "vetado" not in out["response_text"]


def test_v1_a_vetoed_offer_to_a_message_with_a_question_stays_hold():
    out = call(full("Quero avançar. Quanto custa?", intent="advance"), kind="discovery", draft="Texto vetado.", review=False)
    assert out["qualification_update"]["action"] == "hold" and "Gostaria" not in out["response_text"]


def test_v1_a_vetoed_offer_with_a_pending_or_in_another_kind_stays_hold():
    out = call(full("Quero avançar. Quanto dura o curso?", intent="advance"), kind="factual", draft="", pending="duração")
    assert out["qualification_update"]["action"] == "hold"
    out = call(full("Gostei. Quero avançar.", intent="advance"), kind="factual", draft="Texto vetado.", review=False)
    assert "vetado" not in out["response_text"] and "secretaria" not in out["response_text"]


def test_v1_a_yes_after_our_own_offer_invitation_is_still_a_hold_with_an_inconclusive_extraction():
    # Documents today's behavior (no contract rule for the next step after an accepted offer): not a price
    # invitation, so nothing accepts it and the inconclusive extraction keeps the plan in hold.
    data = full("Sim", intent="advance")
    data["history"] = [{"role": "bot", "text": "Gostaria de conversar sobre o próximo passo?"}]
    out = call(data, kind="inconclusive", draft="Que bom.")
    assert out["qualification_update"]["action"] == "hold"


def test_v1_a_described_price_is_never_put_in_the_fixed_text_because_the_description_may_restrict_it():
    # Codex review (P2): "Somente para ex-alunos" would be lost by the fixed sentence.
    restricted = {"prices": [{"modality": "upfront", "value": 1500.0, "description": "Somente para ex-alunos"}],
                  "other_numbers": []}
    out = call(_invite_data("Sim", prices=restricted), kind="inconclusive", draft="Texto vetado.", review=False)
    assert "1.500" not in out["response_text"] and "vetado" not in out["response_text"]
    assert out["qualification_update"]["action"] == "hold"
    # With an approved draft the generator still answers (the reviewer sees the description).
    out = call(_invite_data("Sim", prices=restricted), kind="inconclusive",
               draft="O valor à vista é R$ 1.500,00, somente para ex-alunos.")
    assert out["qualification_update"]["action"] == "answer" and "ex-alunos" in out["response_text"]


def test_v1_gate_block_is_named_in_the_log(caplog):
    with caplog.at_level("INFO", logger="uvicorn.error.commercial_reasoner"):
        out = call(known_self("Posso pagar no boleto?", []), draft="No boleto fica R$ 987,00.")
    assert out["qualification_update"]["action"] == "handoff"
    assert any("plan=handoff fallback=financial_gate" in r.getMessage() for r in caplog.records)
    assert "987" not in caplog.text
