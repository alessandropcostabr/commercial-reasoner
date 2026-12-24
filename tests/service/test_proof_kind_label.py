"""Rodada paga 6 (gpt-6-luna, dados fictícios): a conferência reprovava o rótulo `recommendation` de um pedido de
recomendação ("É para mim. Qual turma você recomenda?"), e o turno saía sem a pergunta do horário.

O texto da conferência diz o que reprovar do rótulo (pedido de outra natureza escondido) e o que aprovar (o próprio
pedido do rótulo). A resposta do modelo continua valendo uma vez: reprovou, o rótulo vira `inconclusive`.
"""

import pytest
from test_empty_draft_and_refusal import NO_CONFLICT, NO_OFF_TOPIC, RAW_PROOF_OK, SUPPORTED, _gen, _kinds, _turn
from test_product_qualification import payload

from commercial_reasoner.service import llm

I25 = "É para mim. Qual turma você recomenda?"
# Respostas brutas da rodada 6 (repetição 1 do I25: a conferência reprovou; repetições 2 e 3: aprovou).
RAW_I25_EXTRACT = ('{"facts":[],"changes":[{"id":"beneficiary","op":"set","quote":"É para mim.","value":"self"}],'
                   '"clear":[],"kind":"recommendation","age_rule":false}')
RAW_I25_REJECTED = '{"rejected":["recommendation"],"kind_ok":false}'
OPTIONS = "Opções publicadas de horário: quarta-feira de noite; sábado de manhã."


def _i25():
    data = payload(I25)
    data["qualification"].update(known=[], asked=[], focus=None, declined=[], fit="unknown")
    data["commercial_state"]["facts"] = []
    data["history"] = []
    data["playbook"] = f"Use perguntas curtas.\n\n{OPTIONS}"
    return data


def _proof_turn(monkeypatch, proof, message=I25, extract=RAW_I25_EXTRACT, data=None):
    return _turn(monkeypatch, data or _i25(), extract=[extract], proof=[proof],
                 generate=[_gen("Para você, há turma quarta-feira à noite e sábado de manhã.")], verify=[SUPPORTED],
                 conflict=[NO_CONFLICT], off_topic=[NO_OFF_TOPIC])


def test_proof_prompt_separates_the_kinds_own_request_from_a_hidden_one():
    proof = " ".join(llm._QUALIFICATION_PROOF.split())
    # Reprovar só o pedido de OUTRA natureza que o kind esconde, e dizer quais.
    assert "kind_ok=false só se kind esconder pedido de natureza diferente da que ele declara" in proof
    for hidden in ("matrícula", "preço", "atendente humano", "objeção", "dúvida de identidade"):
        assert hidden in proof
    # O próprio pedido do rótulo não esconde nada: aprovar.
    assert "recommendation é o rótulo certo do pedido de recomendação de turma ou horário" in proof
    assert "factual, da pergunta factual sobre o curso" in proof
    assert "nesses casos kind_ok=true" in proof
    # O que já valia continua valendo.
    assert "Abertura geral" in proof and "são discovery e não são pedido direto" in proof
    assert "ou resposta inconclusiva antes da sondagem" in proof


def test_i25_approved_proof_keeps_the_schedule_question(monkeypatch):
    seen, out = _proof_turn(monkeypatch, RAW_PROOF_OK)
    assert _kinds(seen).count("proof") == 1
    assert out["qualification_update"]["changes"] == [
        {"id": "beneficiary", "op": "set", "value": "self", "quote": "É para mim."}]
    assert (out["qualification_update"]["action"], out["qualification_update"]["target"]) == ("ask", "schedule_preference")
    assert out["response_text"].endswith("funciona melhor para você: quarta-feira à noite ou sábado de manhã?")


def test_i25_rejected_proof_is_not_retried_and_the_kind_becomes_inconclusive(monkeypatch):
    seen, out = _proof_turn(monkeypatch, RAW_I25_REJECTED)
    assert _kinds(seen).count("proof") == 1  # a reprovação vale; ninguém repete a conferência
    assert (out["qualification_update"]["action"], out["qualification_update"]["target"]) == ("hold", None)
    assert "?" not in out["response_text"]  # o turno que a rodada 6 perdeu: sem a pergunta do horário


@pytest.mark.parametrize("message,extract,proof", [
    # Pedido escondido de matrícula atrás de pergunta factual (dado pago, 13 de 14 reprovados).
    ("Quero me matricular. Quanto tempo dura o curso?",
     '{"facts":[],"changes":[{"id":"intent","op":"set","quote":"Quero me matricular.","value":"advance"}],'
     '"clear":[],"kind":"factual","age_rule":false}', '{"rejected":["factual"],"kind_ok":false}'),
    # Pedido escondido de preço atrás de querer avançar (4 de 4 reprovados).
    ("Quero avançar, me diz o preço.",
     '{"facts":[],"changes":[{"id":"intent","op":"set","quote":"Quero avançar","value":"advance"}],'
     '"clear":[],"kind":"factual","age_rule":false}', '{"rejected":["factual"],"kind_ok":false}'),
])
def test_hidden_direct_request_stays_rejected_and_not_answered_as_factual(monkeypatch, message, extract, proof):
    data = _i25()
    data["message"] = message
    seen, out = _proof_turn(monkeypatch, proof, message=message, extract=extract, data=data)
    assert _kinds(seen).count("proof") == 1
    assert out["qualification_update"]["action"] == "hold"
