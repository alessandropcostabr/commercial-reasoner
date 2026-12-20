"""Rodada paga 5 (I28, dados fictícios): a citação do modelo com pontuação a mais no fim derrubava o turno.

A resposta bruta do modelo entra como dublê; o resto do CR roda de verdade. Só pontuação e espaço nas pontas
(`.`, `!`, `,`, `;`, `:`) é aparado, e só quando a citação crua não está na fala.
"""
import json

import pytest
from test_empty_draft_and_refusal import (
    ADVANCE, NO_CONFLICT, NO_OFF_TOPIC, NOTHING, RAW_PROOF_OK, SUPPORTED, _asked_age, _turn,
)
from test_product_qualification import MOTORCYCLES, _opening, full, known_self, payload

from commercial_reasoner.service import llm
from commercial_reasoner.service.contract import ReasonRequest

NOTICE = "Não tenho informação segura para responder a esse ponto agora."
# Chamada 99 da rodada 5: a citação do beneficiário ganhou um ponto final que a fala não tem.
RAW_I28 = ('{"facts":[{"kind":"goal","value":"aprender a consertar motos","source":"customer","quote":"Minha filha '
           'quer aprender a consertar motos"}],"changes":[{"id":"beneficiary","op":"set","quote":"Sou a mãe da Ana. '
           'Minha filha quer aprender a consertar motos.","value":"other"},{"id":"payer","op":"set","quote":"eu vou '
           'pagar tudo","value":"third_party"}],"clear":[],"kind":"discovery","age_rule":false}')
DRAFT = ('{"response_text":"Que bom, a Ana quer aprender a consertar motos.","technique":"SPIN",'
         '"commitment_category":null,"outcome":"continue","pending_topic":null}')


def literal(*args):
    from commercial_reasoner.service.product_qualification import literal_quote
    return literal_quote(*args)


def _run(monkeypatch, data, extract, **queues):
    base = dict(extract=[extract], proof=[RAW_PROOF_OK], generate=[DRAFT, DRAFT], verify=[SUPPORTED, SUPPORTED],
                conflict=[NO_CONFLICT], off_topic=[NO_OFF_TOPIC])
    return _turn(monkeypatch, data, **{**base, **queues})


def _recorded(out):
    return ([(c["id"], c["value"]) for c in out["qualification_update"]["changes"] if c["op"] == "set"],
            [f["kind"] for f in out["state_update"]["set"]])


def test_v1_a_beneficiary_quote_with_an_extra_final_period_is_trimmed_and_the_turn_goes_on(monkeypatch):
    # Real run (call 99): "invalid current evidence" on a beneficiary refused the whole turn.
    _, out = _run(monkeypatch, payload(MOTORCYCLES), RAW_I28)
    changes, facts = _recorded(out)
    assert ("beneficiary", "other") in changes and "goal" in facts
    assert out["response_text"] != NOTICE and out["qualification_update"]["action"] != "hold"
    beneficiary = next(c for c in out["qualification_update"]["changes"] if c["id"] == "beneficiary")
    assert beneficiary["quote"] == "Sou a mãe da Ana. Minha filha quer aprender a consertar motos"
    assert beneficiary["quote"] in MOTORCYCLES  # the receipt only carries literal evidence


@pytest.mark.parametrize("quote,message,expected", [
    ("Quero avançar.", "Gostei. Quero avançar", "Quero avançar"),
    ("  Quero avançar ", "Gostei. Quero avançar", "Quero avançar"),
    ("Quero avançar!", "Gostei. Quero avançar", "Quero avançar"),
    (";Quero avançar:", "Gostei. Quero avançar", "Quero avançar"),
    ("...Quero avançar...", "Gostei. Quero avançar", "Quero avançar"),
])
def test_v1_only_spaces_and_edge_punctuation_are_trimmed_and_only_to_a_literal_quote(quote, message, expected):
    got = literal(quote, message)
    assert got == expected and got in message


@pytest.mark.parametrize("quote,message", [
    ("Quero avançar.", "Gostei. Quero avançar."),  # already literal: untouched
    ("Quero avançar", "Gostei. Quero avançar"),
    ("Quero avancar.", "Gostei. Quero avançar"),  # accent
    ("Quero muito avançar.", "Gostei. Quero avançar"),  # another word
    ("Avançar quero.", "Gostei. Quero avançar"),  # reversed order
    ("Gostei... avançar.", "Gostei. Quero avançar"),  # ellipsis in the middle
    ("Gostei. Avançar.", "Gostei. Quero avançar"),  # only literal if cut in the middle
    ("Agora só posso estudar no sábado de manhã.",
     "Calma, eu ainda não escolhi nenhuma turma. Estou apenas pesquisando."),  # invented (paid data)
    ("Ana", "Prefiro não confirmar se ela atende à idade mínima. Quanto dura o curso?"),  # invented (paid data)
    ("Quero avançar?", "Gostei. Quero avançar?"),  # "?" is never trimmed away
    ("?", "Gostei?"),
    ("...", "Gostei..."),  # nothing left once trimmed
    ("", "Gostei"),
])
def test_v1_anything_else_keeps_the_quote_exactly_as_it_came(quote, message):
    assert literal(quote, message) == quote


# --- cada chamador compara a citação já aparada ---
def _quote_case(monkeypatch, data, extract, **queues):
    _, out = _run(monkeypatch, data, extract, **queues)
    return out


def test_v1_a_fact_quote_with_trailing_punctuation_is_recorded(monkeypatch):
    # reasoning.py keeps a customer fact only if its quote is in the message
    extract = json.dumps({"facts": [{"kind": "goal", "value": "consertar motos", "source": "customer",
                                     "quote": "Quero consertar motos."}], "changes": [], "clear": [],
                          "kind": "discovery", "age_rule": False})
    out = _quote_case(monkeypatch, known_self("Oi. Quero consertar motos"), extract)
    assert "goal" in _recorded(out)[1]
    assert out["state_update"]["set"][0]["evidence"]["quote"] == "Quero consertar motos"


def test_v1_a_change_quote_with_trailing_punctuation_is_recorded(monkeypatch):
    extract = json.dumps({"facts": [], "changes": [{"id": "contact_name", "op": "set", "value": "Ana",
                                                    "quote": "Sou a Ana."}], "clear": [], "kind": "discovery",
                          "age_rule": False})
    out = _quote_case(monkeypatch, _opening("Oi. Sou a Ana"), extract)
    assert ("contact_name", "Ana") in _recorded(out)[0]


def test_v1_the_directed_answer_quote_is_trimmed_before_its_own_check(monkeypatch):
    message = "Prefiro não confirmar a idade dela"
    answer = json.dumps({"changes": [{"id": "age_eligible", "op": "decline", "quote": message + "."}], "facts": []})
    first = '{"facts":[],"changes":[],"clear":[],"kind":"discovery","age_rule":false}'
    out = _quote_case(monkeypatch, _asked_age(message), first, directed=[answer])
    assert [(c["id"], c["op"], c["quote"]) for c in out["qualification_update"]["changes"]] == [
        ("age_eligible", "decline", message)]


def test_v1_the_declaration_of_advance_rule_reads_the_trimmed_quote(monkeypatch):
    change = {"id": "intent", "op": "set", "value": "advance", "quote": "Quero avançar."}
    extract = json.dumps({"facts": [], "changes": [change], "clear": [], "kind": "factual", "age_rule": False})
    out = _quote_case(monkeypatch, full("Gostei. Quero avançar", intent="research"), extract)
    assert out["qualification_update"]["action"] == "offer"


# --- o que continua recusado ---
def test_v1_an_invented_fact_quote_is_still_dropped_and_the_rest_of_the_turn_stays(monkeypatch):
    message = "Calma, eu ainda não escolhi nenhuma turma. Estou apenas pesquisando."
    extract = json.dumps({"facts": [{"kind": "schedule_preference", "value": "sábado de manhã",
                                     "source": "customer",
                                     "quote": "Agora só posso estudar no sábado de manhã."}],
                          "changes": [{"id": "intent", "op": "set", "value": "research",
                                       "quote": "Estou apenas pesquisando."}],
                          "clear": [], "kind": "discovery", "age_rule": False})
    out = _quote_case(monkeypatch, full(message, intent=None), extract)
    changes, facts = _recorded(out)
    assert "schedule_preference" not in facts or out["state_update"]["set"] == []
    assert ("intent", "research") in changes


def test_v1_an_invented_name_quote_is_still_dropped(monkeypatch):
    message = "Prefiro não confirmar se ela atende à idade mínima. Quanto dura o curso?"
    extract = json.dumps({"facts": [], "changes": [{"id": "contact_name", "op": "set", "value": "Ana",
                                                    "quote": "Ana"}], "clear": [], "kind": "factual",
                          "age_rule": False})
    out = _quote_case(monkeypatch, _opening(message), extract)
    assert ("contact_name", "Ana") not in _recorded(out)[0]


@pytest.mark.parametrize("quote", [
    "Sou a mãe da Ana. Quero consertar motos",  # only literal if cut in the middle
    "Quero avançar?",  # "?"
    "Sou a mãe da Ana, Minha filha quer aprender a consertar motos",  # another character inside
    "Sou a madrinha da Ana. Minha filha quer aprender a consertar motos.",  # another word
])
def test_v1_a_truly_invalid_beneficiary_quote_still_refuses_the_whole_turn(monkeypatch, quote):
    extract = json.dumps({"facts": [], "changes": [{"id": "beneficiary", "op": "set", "value": "other",
                                                    "quote": quote}], "clear": [], "kind": "discovery",
                          "age_rule": False})
    out = _quote_case(monkeypatch, payload(MOTORCYCLES), extract)
    assert _recorded(out) == ([], [])
