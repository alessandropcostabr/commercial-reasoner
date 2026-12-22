"""Issue #68 (opção b): a primeira extração lista os itens da fase atual e aceita os declarados sem pergunta.

Sem chamada paga: provedor de dublê. Nada do contrato muda: mesmas chaves de saída, mesma extração dirigida.
"""
import json
from types import SimpleNamespace

from test_empty_draft_and_refusal import (
    DECLINE, NO_CONFLICT, NO_OFF_TOPIC, RAW_DURATION, REFUSAL_MESSAGE, SUPPORTED, _age_turn, _kinds, _turn,
)
from test_product_qualification import payload

from commercial_reasoner.service import llm
from commercial_reasoner.service.contract import ReasonRequest
from commercial_reasoner.service.product_qualification import phase_items

I24 = "É para minha filha Ana. Ela tem 17 anos e quer consertar motos."
INSTRUCTION = "registre também qualquer um destes que o cliente declarar na mensagem atual sem ter sido perguntado"


def _one_phase(message=I24):
    """Como o produto do aceite 6.4: todos os campos numa única fase SDR (o goal fica na fase atual)."""
    data = payload(message)
    q = data["qualification"]
    q["phases"] = [p for p in q["phases"] if p["id"] not in ("descobrir", "compatibilidade")]
    for field in q["fields"]:
        field["phase"] = "identificar"
    q.update(known=[], asked=[], focus=None)
    return data


def test_phase_items_are_the_current_phase_fields_still_without_value():
    two_phases = ReasonRequest.model_validate(payload()).qualification  # contact_name known; goal is a later phase
    assert phase_items(two_phases) == ["beneficiary", "student_name"]
    assert phase_items(ReasonRequest.model_validate(_one_phase()).qualification) == [
        "beneficiary", "contact_name", "student_name", "goal", "experience", "schedule_preference", "intent"]


def test_phase_items_skip_fields_already_confirmed_in_the_commercial_state():
    goal = SimpleNamespace(kind="goal", value="consertar motos", source="customer")
    inferred = SimpleNamespace(kind="experience", value="nenhuma", source="engine_inference")
    items = phase_items(ReasonRequest.model_validate(_one_phase()).qualification, [goal, inferred])
    assert "goal" not in items and "experience" in items


I24_EXTRACT = json.dumps({
    "facts": [{"kind": "goal", "value": "consertar motos", "source": "customer", "quote": "quer consertar motos"}],
    "changes": [{"id": "beneficiary", "op": "set", "value": "other", "quote": "É para minha filha"}],
    "clear": [], "kind": "discovery", "age_rule": False})
PROOF = '{"rejected":[],"kind_ok":true}'
DRAFT = ('{"response_text":"Que bom.","technique":"SPIN","commitment_category":null,"outcome":"continue",'
         '"pending_topic":null,"cited_item_ids":[],"knowledge_conflict":null}')


def test_first_extraction_prompt_lists_the_phase_items_and_the_instruction():
    seen = []

    async def provider(_req, messages, **_kwargs):
        seen.append(messages)
        return None

    req = ReasonRequest.model_validate(_one_phase())
    original = llm._provider_request
    llm._provider_request = provider
    try:
        llm.llm_extract(req)
    finally:
        llm._provider_request = original
    system, user = " ".join(seen[0][0]["content"].split()), json.loads(seen[0][1]["content"])
    assert len(seen) == 1 and INSTRUCTION in system and "phase_items" in system
    assert user["phase_items"] == phase_items(req.qualification, req.commercial_state.facts) and "goal" in user["phase_items"]


def test_an_unasked_goal_from_the_first_extraction_is_recorded_and_the_output_keeps_its_shape(monkeypatch):
    seen, out = _turn(monkeypatch, _one_phase(), extract=[I24_EXTRACT], proof=[PROOF], generate=[DRAFT],
                      verify=[SUPPORTED], conflict=[NO_CONFLICT], off_topic=[NO_OFF_TOPIC])
    assert _kinds(seen)[:2] == ["extract", "proof"] and "directed" not in _kinds(seen)  # no extra call
    assert [f["kind"] for f in out["state_update"]["set"]] == ["goal"]
    assert [c["id"] for c in out["qualification_update"]["changes"]] == ["beneficiary"]
    # same keys the first extraction has always been asked for
    extraction = " ".join(llm._QUALIFICATION_EXTRACTION.split())
    assert "facts (kind, value, source=customer, quote), changes (id, op, quote, value somente em set), clear" in extraction
    # #61 D9: internal labels added, the keys unchanged
    assert ("kind (factual, discovery, recommendation, age_question, blocked, inconclusive, clarify, acknowledgement, "
            "acceptance, refusal), age_rule") in extraction


def test_the_directed_look_and_the_proof_are_untouched_by_the_phase_items(monkeypatch):
    seen, out = _age_turn(monkeypatch)
    assert _kinds(seen).count("directed") == 1 and out["qualification_update"]["changes"] == [DECLINE]
    payloads = {kind: json.loads(body) for kind, body in seen if kind in ("extract", "directed", "proof")}
    assert "phase_items" in payloads["extract"]
    assert "phase_items" not in payloads["directed"] and "phase_items" not in payloads["proof"]
    assert payloads["directed"]["items"] == ["age_eligible"] and payloads["directed"]["message"] == REFUSAL_MESSAGE
