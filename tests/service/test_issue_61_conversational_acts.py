"""Issue #61 at cdf57a5: what the engine does today with each conversational act (no provider calls).

Characterization: the extractor, the generator and the reviewer are deterministic doubles, so each test pins
one code path, never what the real model would answer. The `xfail(strict=True)` tests are rules of the errata
decided by the maintainer (API_QUALIFICATION_V1.md, section 6, cases C61-xx) that the current code still breaks;
they flip in the separate code PR. Fictional data only; the 2026-12-22 journey is a sanitized paraphrase.
"""
import json
import logging

import pytest
from test_product_qualification import _scripted, full, payload

from commercial_reasoner.service import llm
from commercial_reasoner.service.contract import ReasonRequest, serialize
from commercial_reasoner.service.product_qualification import TurnProposal
from commercial_reasoner.service.reasoning import GeneratedTurn, ReplyReview, reason

NO_SAFE_INFO = "Não tenho informação segura para responder a esse ponto agora."  # _QUALIFIED_HOLD
PAUSE = "Entendi. Se surgir alguma dúvida, é só perguntar."  # _PAUSE_TEXT
INVITE = "Gostaria de conversar sobre o próximo passo?"  # _OFFER_INVITE
SUMMARY = "Entendi, você está pesquisando e pensa em fazer faculdade."  # turn 3, a generated draft
ADVANCE = [{"id": "intent", "op": "set", "value": "advance", "quote": "Quero avançar."}]


def _turn(data, kind, *, changes=(), supported=True, draft="Perfeito.", proposal=True):
    """One v1 turn; `proposal=False` is an extraction that failed (no proposal at all)."""
    def extract(req):
        if proposal:
            req._qualification_proposal = TurnProposal(changes=list(changes), clear=[], kind=kind, age_rule=False)
        return []

    out = json.loads(serialize(reason(ReasonRequest.model_validate(data), lambda _: GeneratedTurn(response_text=draft),
                                      lambda *_: ReplyReview(supported, False), extract)))
    update = out["qualification_update"]
    return update["action"], out["response_text"], update["changes"], out["state_update"]


def _paused_journey(message, last_bot=SUMMARY):
    """Policy beneficiary/goal/intent, record 3/3 (self, goal, research), right after the pause."""
    data = payload(message)
    q = data["qualification"]
    q.update(phases=[q["phases"][0], q["phases"][1], *q["phases"][-2:]],
             fields=[{"id": f, "phase": "identificar", "required": True} for f in ("beneficiary", "goal", "intent")],
             known=[{"id": "beneficiary", "value": "self", "source": "customer"},
                    {"id": "intent", "value": "research", "source": "customer"}],
             asked=[], focus=None, declined=[], fit="pass")
    data["commercial_state"]["facts"] = [{"kind": "goal", "value": "fazer faculdade", "source": "customer", "evidence": {
        "where": "current_conversation", "quote": "penso em fazer faculdade", "on": "2026-12-22"}}]
    data["history"] = [{"role": "user", "text": "pesquisando"}, {"role": "bot", "text": last_bot}]
    return data


def _name_asked_unanswered(message, *, focus=None, declined=False):
    """Complete record except contact_name, asked once (or declined) and never answered."""
    data = full(message, intent="research")
    q = data["qualification"]
    q["known"] = [i for i in q["known"] if i["id"] != "contact_name"]
    q.update(asked=[] if declined else ["contact_name"], declined=["contact_name"] if declined else [], focus=focus)
    return data


# --- Branch (i): "Isso" confirming the engine's own summary after the research pause -----------------------

@pytest.mark.parametrize("kind,proposal", [("inconclusive", True), ("factual", True), ("blocked", True),
                                           ("inconclusive", False)])
def test_i_isso_after_summary_reaches_the_no_safe_information_hold_when_no_draft_survives(kind, proposal):
    # "isso" is not in AFFIRMATIVE, so the adjacency branch (reasoning.py:759) is skipped and the extractor's
    # label decides. Any label but discovery, with both drafts vetoed, ends at reasoning.py:907. The PROD turn
    # (plan hold + this exact text) fits only these rows; which one ran was not logged.
    action, text, changes, state = _turn(_paused_journey("Isso"), kind, supported=False, proposal=proposal)
    assert (action, text) == ("hold", NO_SAFE_INFO)
    assert changes == [] and state == {"set": [], "clear": []}


def test_i_isso_labelled_discovery_can_never_produce_the_observed_text():
    # quiet=True (reasoning.py:805) and plan pause: without a draft the engine says its pause courtesy.
    assert _turn(_paused_journey("Isso"), "discovery", supported=False)[:2] == ("pause", PAUSE)


def test_i_an_approved_draft_goes_out_under_whatever_plan_the_label_chose():
    assert _turn(_paused_journey("Isso"), "inconclusive")[:2] == ("hold", "Perfeito.")
    assert _turn(_paused_journey("Isso"), "factual")[:2] == ("pause", "Perfeito.")


def _draft(text):
    return json.dumps({"response_text": text, "technique": "VOSS", "commitment_category": None,
                       "outcome": "continue", "pending_topic": None})


@pytest.mark.parametrize("label", ["inconclusive", "factual"])
@pytest.mark.parametrize("drafts", [
    [_draft("Perfeito, fico à disposição."), '{"supported":false,"asks_goal":false}'] * 2,  # vetoed twice
    [_draft("Posso ajudar em algo mais?")] * 2,  # any "?" discards the draft before review (reasoning.py:858)
])
def test_i_same_dead_end_through_the_real_extraction_and_generation_code(monkeypatch, label, drafts):
    # Only the provider is a double. No item to prove, so the extraction is the only call before generation.
    extract = json.dumps({"facts": [], "changes": [], "clear": [], "kind": label, "age_rule": False})
    calls = _scripted(monkeypatch, [extract, *drafts])
    out = json.loads(serialize(reason(ReasonRequest.model_validate(_paused_journey("Isso")),
                                      llm.llm_generate, llm.llm_verify, llm.llm_extract)))
    assert (out["qualification_update"]["action"], out["response_text"]) == ("hold", NO_SAFE_INFO)
    assert len(calls) == 1 + len(drafts)


@pytest.mark.parametrize("kind", ["inconclusive", "discovery"])
def test_i_bare_yes_right_after_the_fixed_pause_text_is_always_hold(kind):
    # reasoning.py:769-770 blocks a yes/no adjacent to _PAUSE_TEXT; without a draft it is the same notice.
    assert _turn(_paused_journey("Sim", last_bot=PAUSE), kind, supported=False)[:2] == ("hold", NO_SAFE_INFO)


@pytest.mark.xfail(strict=True, reason="C61-01, I2: an acknowledgement is not an unanswered question")
@pytest.mark.parametrize("kind", ["inconclusive", "factual", "blocked"])
def test_i_errata_acknowledgement_never_gets_the_no_safe_information_text(kind):
    assert _turn(_paused_journey("Isso"), kind, supported=False)[1] != NO_SAFE_INFO


# --- Branch (ii): bare "Sim" to the engine's vague next-step invitation ----------------------------------

@pytest.mark.parametrize("kind,approved", [("inconclusive", "hold"), ("discovery", "answer"), ("factual", "answer")])
def test_ii_yes_to_the_vague_invitation_authorizes_nothing_and_has_no_defined_step(kind, approved):
    data = full("Sim", intent="advance", history=[{"role": "bot", "text": INVITE}])
    # Approved draft: free text under hold/answer; the generator is never told what the next step is.
    assert _turn(data, kind)[:2] == (approved, "Perfeito.")
    # No draft: answer/hold fall through to reasoning.py:907.
    action, text, changes, state = _turn(data, kind, supported=False)
    assert (action, text, changes, state) == ("hold", NO_SAFE_INFO, [], {"set": [], "clear": []})


def test_ii_repeating_advance_after_the_invitation_repeats_the_same_invitation():
    data = full("Quero avançar.", intent="advance", history=[{"role": "bot", "text": INVITE}])
    assert _turn(data, "discovery", supported=False)[:2] == ("offer", INVITE)


@pytest.mark.xfail(strict=True, reason="C61-15, I2: a yes to the old vague invitation is ambiguity, never the no-safe-information text")
@pytest.mark.parametrize("kind", ["inconclusive", "discovery"])
def test_ii_errata_yes_to_the_engine_invitation_never_gets_the_no_safe_information_text(kind):
    data = full("Sim", intent="advance", history=[{"role": "bot", "text": INVITE}])
    assert _turn(data, kind, supported=False)[1] != NO_SAFE_INFO


# --- Branch (iii): explicit advance while a required item stays asked and unanswered -------------------

@pytest.mark.parametrize("kind,supported,expected", [
    ("discovery", True, ("hold", "Perfeito.")),
    ("discovery", False, ("hold", PAUSE)),  # natural hold (reasoning.py:807, 904)
    ("factual", True, ("answer", "Perfeito.")),
    ("factual", False, ("hold", NO_SAFE_INFO)),
    ("inconclusive", False, ("hold", NO_SAFE_INFO)),
])
def test_iii_advance_with_an_asked_required_gap_has_nothing_eligible_and_no_closer(kind, supported, expected):
    # decide(): contact_name is in `asked`, so eligible=() and the phase stays SDR (product_qualification.py:351,
    # 349); discovery without eligible and outside closer is hold (product_qualification.py:383-384).
    action, text, changes, _ = _turn(_name_asked_unanswered("Gostei. Quero avançar."), kind, changes=ADVANCE,
                                     supported=supported)
    assert (action, text) == expected
    assert [c["id"] for c in changes] == ["intent"]  # the intent is recorded; only the way forward is missing


def test_iii_controls_name_present_offers_and_a_declined_name_pauses_even_with_advance():
    assert _turn(full("Gostei. Quero avançar.", intent="research"), "discovery", changes=ADVANCE,
                 supported=False)[:2] == ("offer", INVITE)
    # A declined required field is a "recusa obrigatória": pause, whatever the intent (product_qualification.py:373).
    assert _turn(_name_asked_unanswered("Gostei. Quero avançar.", declined=True), "discovery", changes=ADVANCE,
                 supported=False)[:2] == ("pause", PAUSE)


def test_iii_with_the_focus_still_open_the_advance_is_an_answer_and_dead_ends_without_a_draft():
    data = _name_asked_unanswered("Gostei. Quero avançar.", focus="contact_name")
    assert _turn(data, "discovery", changes=ADVANCE, supported=False)[:2] == ("hold", NO_SAFE_INFO)


@pytest.mark.xfail(strict=True, reason="C61-09, D1: the only invitation names the handoff to the team")
def test_ii_errata_the_vague_next_step_invitation_is_never_emitted():
    data = full("Gostei. Quero avançar.", intent="research")
    assert INVITE not in _turn(data, "discovery", changes=ADVANCE, supported=False)[1]


@pytest.mark.xfail(strict=True, reason="C61-16/17/20, D3 and D5: advance with a record gap is a handoff")
@pytest.mark.parametrize("focus,declined", [(None, False), (None, True), ("contact_name", False)])
def test_iii_errata_advance_with_an_asked_or_declined_gap_hands_off_with_the_partial_record(focus, declined):
    data = _name_asked_unanswered("Gostei. Quero avançar.", focus=focus, declined=declined)
    assert _turn(data, "discovery", changes=ADVANCE, supported=False)[0] == "handoff"


# --- Decision 7 (I13): a bare confirmation is never evidence for a record field ---------------------------

INTENT_QUESTION = "Você está pesquisando, considerando as opções ou quer avançar agora?"  # catalog question


def _intent_asked(message):
    data = full(message, intent=None, history=[{"role": "bot", "text": INTENT_QUESTION}])
    data["qualification"].update(asked=["intent"], focus="intent")
    return data


@pytest.mark.parametrize("word", ["Isso", "Isso mesmo", "Exatamente", "Obrigado"])
def test_7_a_bare_confirmation_is_accepted_today_as_evidence_of_advance_and_invites_in_the_same_turn(word):
    # supported_changes only refuses AFFIRMATIVE/HEDGED quotes (product_qualification.py:521); the proof is the
    # only other barrier, and the LATE literal barrier accepts "Isso".
    action, _, changes, _ = _turn(_intent_asked(word), "discovery",
                                  changes=[{"id": "intent", "op": "set", "value": "advance", "quote": word}])
    assert changes == [{"id": "intent", "op": "set", "value": "advance", "quote": word}] and action == "offer"


@pytest.mark.parametrize("word", ["Sim", "Certo"])
def test_7_regression_affirmative_quotes_stay_refused(word):  # C61-25
    _, _, changes, _ = _turn(_intent_asked(word), "discovery",
                             changes=[{"id": "intent", "op": "set", "value": "advance", "quote": word}])
    assert changes == []


def test_7_same_evidence_through_the_real_extraction_and_proof_code(monkeypatch):
    extract = json.dumps({"facts": [], "changes": [{"id": "intent", "op": "set", "value": "advance", "quote": "Isso"}],
                          "clear": [], "kind": "discovery", "age_rule": False})
    _scripted(monkeypatch, [extract, '{"rejected":[],"kind_ok":true}', _draft("Perfeito."),
                            '{"supported":true,"asks_goal":false}'])
    out = json.loads(serialize(reason(ReasonRequest.model_validate(_intent_asked("Isso")),
                                      llm.llm_generate, llm.llm_verify, llm.llm_extract)))
    assert out["qualification_update"]["changes"][0]["quote"] == "Isso"


@pytest.mark.xfail(strict=True, reason="C61-24, I13: a bare confirmation never supports a record field")
@pytest.mark.parametrize("word", ["Isso", "Isso mesmo", "Exatamente", "Obrigado"])
def test_7_errata_a_bare_confirmation_never_enters_changes(word):
    _, _, changes, _ = _turn(_intent_asked(word), "discovery",
                             changes=[{"id": "intent", "op": "set", "value": "advance", "quote": word}])
    assert changes == []


# --- D10 (I14): the v1 decision is logged without content ------------------------------------------------

@pytest.mark.xfail(strict=True, reason="C61-27, D10: label, plan and fallback reason are logged in v1")
def test_10_errata_v1_logs_label_plan_and_fallback_without_content(caplog):
    with caplog.at_level(logging.INFO, logger="uvicorn.error.commercial_reasoner"):
        _turn(_paused_journey("Isso"), "inconclusive", supported=False)
    lines = [r.getMessage() for r in caplog.records]
    assert any("step=qualification" in line and "plan=hold" in line for line in lines)
    assert not any("Isso" in line or "faculdade" in line for line in lines)
