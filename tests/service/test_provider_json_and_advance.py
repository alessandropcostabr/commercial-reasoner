"""Medição paga 5 (gpt-6-luna, dados fictícios): o provedor recusou a extração dirigida e o rótulo `factual`
oscilou para a fala que só declara avanço.

Respostas brutas da medição entram como dublê; o resto do CR roda de verdade.
"""
import json

import httpx
import pytest
from test_empty_draft_and_refusal import (
    ADVANCE, NO_CONFLICT, NO_OFF_TOPIC, RAW_PROOF_OK, SUPPORTED, _asked_age, _routed, _turn,
)
from test_product_qualification import full

from commercial_reasoner.service import llm
from commercial_reasoner.service.contract import ReasonRequest, serialize
from commercial_reasoner.service.product_qualification import Change
from commercial_reasoner.service.reasoning import reason

INVITE = "Quer que eu passe seu atendimento para a secretaria?"  # D1 (#61): the vague next-step invitation is gone


def declares_only_advance(*args):
    from commercial_reasoner.service.product_qualification import declares_only_advance as rule
    return rule(*args)


# --- o provedor exige a palavra "json" em toda chamada com response_format json_object ---
_PROMPTS = (("Extraia somente", "extract"), ("O atendente acabou de perguntar", "directed"),
            ("Revise a extração", "proof"), ("Você verifica", "verify"), ("Você confere divergência", "conflict"),
            ("Você classifica itens", "off_topic"), ("Você extrai declarações", "legacy_extract"))
_ANSWERS = {
    "extract": '{"facts":[],"changes":[],"clear":[],"kind":"factual","age_rule":true}',
    "directed": '{"changes":[],"facts":[]}', "proof": '{"rejected":[],"kind_ok":true}',
    "verify": '{"supported":true,"asks_goal":false}', "conflict": '{"conflict":false,"item_ids":[]}',
    "off_topic": '{"items": [{"id": "9001", "on_topic": true}]}', "legacy_extract": '{"facts": []}',
    "generate": ('{"response_text":"O curso dura 16 semanas.","technique":"SPIN","commitment_category":null,'
                 '"outcome":"continue","pending_topic":null,"cited_item_ids":["9001"],"knowledge_conflict":null}'),
}


def _strict_provider(monkeypatch):
    """HTTP double that answers 400, as the real provider does, to a json_object request without the word json."""
    monkeypatch.setenv("LLM_API_KEY", "k")
    monkeypatch.setenv("LLM_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.setenv("LLM_MODEL", "gpt-6-luna")
    monkeypatch.setattr(llm, "_BACKOFF_SECONDS", (0, 0, 0))
    seen = []

    async def post(self, url, **kwargs):
        payload = kwargs["json"]
        kind = next((name for prefix, name in _PROMPTS if payload["messages"][0]["content"].startswith(prefix)),
                    "generate")
        text = " ".join(str(m["content"]) for m in payload["messages"]).lower()
        refused = payload["response_format"] == {"type": "json_object"} and "json" not in text
        seen.append((kind, 400 if refused else 200))
        request = httpx.Request("POST", url)
        if refused:
            return httpx.Response(400, json={"error": {"message": "'messages' must contain the word 'json' in some "
                                                       "form, to use 'response_format' of type 'json_object'.",
                                                       "type": "invalid_request_error", "param": "messages"}},
                                  request=request)
        return httpx.Response(200, json={"choices": [{"message": {"content": _ANSWERS[kind]}}]}, request=request)

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    return seen


def test_v1_every_prompt_sent_as_json_object_contains_the_word_json_at_the_single_payload_point(monkeypatch):
    # Real run: HTTP 400 in 77 of 77 directed calls ("'messages' must contain the word 'json'").
    seen = _strict_provider(monkeypatch)
    # v1: extraction, directed look, proof, generation, review, source conflict and relevance
    request = ReasonRequest.model_validate(_asked_age("Prefiro não esperar. Quanto dura o curso?"))
    out = json.loads(serialize(reason(request, llm.llm_generate, llm.llm_verify, llm.llm_extract)))
    assert "16 semanas" in out["response_text"]
    # legacy: state extraction, generation and review
    legacy = {"correlation_token": "00000000-0000-4000-8000-000000000004", "message": "quanto custa?",
              "history": [{"role": "user", "text": "oi"}, {"role": "bot", "text": "ola!"}],
              "grounded_facts": {"prices": [{"modality": "upfront", "value": 1000}]}, "rapport": {"heat": "quente"},
              "stage": "closing", "commercial_state": {"interest": {"course": "Curso"}, "facts": []}}
    req = ReasonRequest.model_validate(legacy)
    llm.llm_extract(req)
    llm.llm_generate(req)
    llm.llm_verify(req, "Oi.")
    kinds = {kind for kind, _ in seen}
    assert kinds == {"extract", "directed", "proof", "generate", "verify", "conflict", "off_topic", "legacy_extract"}
    assert [(kind, status) for kind, status in seen if status != 200] == []


def test_v1_the_strict_provider_double_refuses_a_json_object_request_without_the_word(monkeypatch):
    seen = _strict_provider(monkeypatch)
    request = ReasonRequest.model_validate(_asked_age())
    assert llm.asyncio.run(llm._provider_request(
        request, [{"role": "system", "content": "Responda em texto."}, {"role": "user", "content": "{}"}],
        temperature=0, max_tokens=10)) is None
    assert seen == [("generate", 400)]


# --- "Gostei. Quero avançar.": o rótulo factual oscila para a fala que só declara avanço ---
ADV = {"id": "intent", "op": "set", "quote": "Quero avançar.", "value": "advance"}


def _extract(kind="factual", message_changes=(ADV,), facts=()):
    return json.dumps({"facts": list(facts), "changes": list(message_changes), "clear": [], "kind": kind,
                       "age_rule": False})


DRAFT = ('{"response_text":"Que bom, Ana. As aulas aos sábados de manhã combinam com o horário que você informou.",'
         '"technique":"SPIN","commitment_category":null,"outcome":"continue","pending_topic":null}')


def _advance(monkeypatch, message=ADVANCE, *, extract, proof=RAW_PROOF_OK, directed=None):
    queues = dict(extract=[extract], proof=[proof], generate=[DRAFT, DRAFT], verify=[SUPPORTED, SUPPORTED],
                  conflict=[NO_CONFLICT], off_topic=[NO_OFF_TOPIC])
    if directed:
        queues["directed"] = [directed]
    seen, out = _turn(monkeypatch, full(message, intent="research"), **queues)
    update = out["qualification_update"]
    return update["action"], [c["id"] for c in update["changes"]], out["response_text"], seen


@pytest.mark.parametrize("kind", ["factual", "discovery"])
def test_v1_a_bare_declaration_of_advance_is_an_offer_whatever_the_model_labeled_it(monkeypatch, kind):
    # Real run, 5 of 18: intent=advance right, kind=factual, proof approved everything -> plan answer.
    action, changes, text, _ = _advance(monkeypatch, extract=_extract(kind))
    assert (action, changes) == ("offer", ["intent"]) and "Que bom, Ana" in text


@pytest.mark.parametrize("message,quote", [
    ("Gostei. Quero avançar.", "Quero avançar."),
    ("Quero avançar.", "Quero avançar."),
    ("Gostei muito! Quero avançar.", "Quero avançar."),
    ("Ótimo, quero avançar", "quero avançar"),
])
def test_v1_the_declaration_rule_reads_the_structure_not_a_phrase(message, quote):
    change = Change(id="intent", op="set", value="advance", quote=quote)
    assert declares_only_advance(message, [change], [], [])


@pytest.mark.parametrize("message,quote", [
    ("Quero avançar, mas me explica a matrícula.", "Quero avançar"),  # request after the declaration
    ("Quero avançar, mas me explica a matrícula.", "Quero avançar, mas me explica a matrícula."),  # broad quote
    ("Quero avançar. Me passa o preço.", "Quero avançar."),  # direct request without a question mark
    ("Quero avançar. Me explica a matrícula", "Quero avançar. Me explica a matrícula"),
    ("Quero avançar, quanto custa", "Quero avançar"),  # a request of only two words
    ("Se for barato, quero avançar.", "quero avançar"),  # condition
    ("Não quero avançar ainda.", "quero avançar"),  # negation
    ("Quero avançar ainda hoje.", "Quero avançar"),  # contrast/time
    ("Talvez eu queira avançar.", "queira avançar"),
    ("Quero avançar, só que está caro.", "Quero avançar"),  # objection (mais words than allowed)
    ("Gostei da turma de sábado e do preço. Quero avançar.", "Quero avançar."),
    ("Gostei. Quero avançar?", "Quero avançar"),  # question mark
])
def test_v1_a_request_a_negation_a_condition_or_a_doubt_is_never_a_plain_declaration_of_advance(message, quote):
    change = Change(id="intent", op="set", value="advance", quote=quote)
    assert not declares_only_advance(message, [change], [], [])


@pytest.mark.parametrize("changes,facts,clear", [
    ([], [], []),
    ([Change(id="intent", op="set", value="considering", quote="Quero avançar.")], [], []),
    ([Change(id="intent", op="decline", quote="Quero avançar.")], [], []),
    ([Change(id="intent", op="set", value="advance", quote="Quero avançar."),
      Change(id="contact_name", op="set", value="Ana", quote="Gostei.")], [], []),
    ([Change(id="intent", op="set", value="advance", quote="Quero avançar.")], [{"kind": "goal"}], []),
    ([Change(id="intent", op="set", value="advance", quote="Quero avançar.")], [], ["goal"]),
    ([Change(id="intent", op="set", value="advance", quote="Frase que não está na fala.")], [], []),
])
def test_v1_the_declaration_rule_needs_the_one_approved_advance_and_nothing_else(changes, facts, clear):
    assert not declares_only_advance("Gostei. Quero avançar.", changes, facts, clear)


@pytest.mark.parametrize("message,quote", [
    ("Quero avançar, mas me explica a matrícula.", "Quero avançar"),
    ("Quero avançar. Me passa o preço.", "Quero avançar."),
    ("Se for barato, quero avançar.", "quero avançar"),
    ("Não quero avançar ainda.", "quero avançar"),
])
def test_v1_a_factual_request_keeps_being_answered_and_never_becomes_an_unanswered_offer(monkeypatch, message, quote):
    change = {**ADV, "quote": quote}
    action, _, _, _ = _advance(monkeypatch, message, extract=_extract("factual", [change]))
    assert action == "answer"


def test_v1_the_independent_proof_is_never_overridden_for_the_declaration(monkeypatch):
    # Real run (the 4 that stayed): proof rejected the intent, rejected the label, or said kind_ok=false.
    action, changes, _, _ = _advance(monkeypatch, extract=_extract("discovery"), proof='{"rejected":["intent"],"kind_ok":true}')
    assert changes == [] and action != "offer"
    action, changes, text, _ = _advance(monkeypatch, extract=_extract("discovery"),
                                        proof='{"rejected":[],"kind_ok":false}')
    assert action != "offer" and "?" not in text
    action, _, _, _ = _advance(monkeypatch, extract=_extract("factual"), proof='{"rejected":["factual"],"kind_ok":false}')
    assert action != "offer"


# --- sexta medição real: a conferência reprovava o `factual` errado da fala que só declara avanço ---
def _proof_by_label(monkeypatch, message, extract, *, label_rejected="factual", intent_ok=True):
    """Conferência que reprova o rótulo `label_rejected` e aprova o resto; devolve o que ela recebeu."""
    got = []
    queues = dict(extract=[extract], generate=[DRAFT, DRAFT], verify=[SUPPORTED, SUPPORTED], conflict=[NO_CONFLICT],
                  off_topic=[NO_OFF_TOPIC], proof=[])
    _routed(monkeypatch, **queues)
    inner = llm._provider_request

    async def provider(req, messages, **kwargs):
        if messages[0]["content"].startswith("Revise a extração"):
            proposal = json.loads(messages[-1]["content"])["proposal"]
            got.append(proposal["kind"])
            rejected = [] if intent_ok else ["intent"]
            return json.dumps({"rejected": rejected + ([label_rejected] if proposal["kind"] == label_rejected else []),
                               "kind_ok": proposal["kind"] != label_rejected})
        return await inner(req, messages, **kwargs)

    monkeypatch.setattr(llm, "_provider_request", provider)
    out = json.loads(serialize(reason(ReasonRequest.model_validate(full(message, intent="research")), llm.llm_generate,
                                      llm.llm_verify, llm.llm_extract)))
    return got, out["qualification_update"], out["response_text"]


def test_v1_the_proof_receives_discovery_for_a_bare_declaration_of_advance_labeled_factual(monkeypatch):
    # Real run: "Gostei. Quero avançar." came back factual (intent=advance right) and the proof rejected the
    # wrong `factual`, which took the offer down (0 of 6 rejected before the new proof text, 2 of 6 after).
    got, update, text = _proof_by_label(monkeypatch, ADVANCE, _extract("factual"))
    assert got == ["discovery"]
    assert (update["action"], [c["id"] for c in update["changes"]]) == ("offer", ["intent"]) and "Que bom, Ana" in text


@pytest.mark.parametrize("message,quote", [
    ("Quero avançar, mas me explica a matrícula.", "Quero avançar"),
    ("Quero avançar. Me passa o preço.", "Quero avançar."),
    ("Se for barato, quero avançar.", "quero avançar"),
    ("Não quero avançar ainda.", "quero avançar"),
])
def test_v1_a_request_labeled_factual_still_reaches_the_proof_as_factual(monkeypatch, message, quote):
    got, update, _ = _proof_by_label(monkeypatch, message, _extract("factual", [{**ADV, "quote": quote}]))
    assert got == ["factual"] and update["action"] != "offer"


def test_v1_when_the_proof_rejects_the_intent_of_the_declaration_there_is_still_no_offer(monkeypatch):
    got, update, _ = _proof_by_label(monkeypatch, ADVANCE, _extract("factual"), intent_ok=False)
    assert got == ["discovery"] and update["changes"] == [] and update["action"] != "offer"
