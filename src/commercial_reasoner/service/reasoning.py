"""Orquestracao do /reason: gera resposta -> grounding -> gate -> envelope.

Stateless: os fatos vem no request (grounded_facts). O gerador de resposta e
INJETAVEL (idioma da lib: como LLMExtractFn) - stub deterministico agora, Qwen +
SOUL + PLAYBOOK na Fase 1 seguinte, sem tocar esta orquestracao nem os testes.

Fronteira (design gate D3): a engine DECIDE. Se o gate bloqueia (valor financeiro
que nao confere), sinaliza `outcome=escalate` -> o LATE mostra a resposta-segura
(template da config) e avisa humano; a engine nao envia nada por conta propria.
"""
from __future__ import annotations

from typing import Callable, Optional

from ..memory import canonical_from_mapping, check_response
from .bant import score_bant
from .commitment import classify_commitment
from .contract import (
    CommitmentCategory,
    Outcome,
    ReasonRequest,
    ResponseEnvelope,
    Technique,
    build_envelope,
)
from .qualification import (
    EXPERIENCE_KEY,
    asks_known_experience,
    experience_in,
    requests_enrollment,
    stated_experience,
    with_experience,
)

# Gerador de resposta: recebe o request, devolve os campos "de conteudo" do
# envelope. So o texto/tecnica/estagio; o gate e o envelope sao deste modulo.
GenerateFn = Callable[[ReasonRequest], "GeneratedTurn"]

_ESCALATION_TEXT = "Vou encaminhar para a equipe."


class GeneratedTurn(dict):
    """Contrato do gerador: response_text (obrig.) + technique/outcome/rapport/
    stage/commitment_category (opcionais). dict simples p/ ser trivial de mockar."""


def _stub_generate(req: ReasonRequest) -> GeneratedTurn:
    return GeneratedTurn(
        response_text="(stub) resposta de contrato - reasoning real vem na Fase 1",
        technique=Technique.VOSS,
        outcome=Outcome.CONTINUE,
    )


def reason(req: ReasonRequest, generate: GenerateFn = _stub_generate) -> ResponseEnvelope:
    experience = stated_experience(req.message) or experience_in(req.rapport)
    if experience is not None:
        req = req.model_copy(update={"rapport": with_experience(req.rapport, experience)})

    canonical = canonical_from_mapping(req.grounded_facts.model_dump())
    # O contrato atual não fornece uma ação verificada de matrícula.
    enrollment_requested = requests_enrollment(req.message)
    for attempt in range(2):
        if enrollment_requested:
            gen = GeneratedTurn(
                response_text=_ESCALATION_TEXT,
                outcome=Outcome.ESCALATE,
                commitment_category=None,
            )
        else:
            gen = generate(req)
        response_text: str = gen["response_text"]
        outcome = gen.get("outcome", Outcome.CONTINUE)
        if check_response(response_text, canonical).decision == "block":
            outcome = Outcome.ESCALATE
        if outcome == Outcome.ESCALATE or experience is None or not asks_known_experience(response_text):
            break
        if attempt:
            outcome = Outcome.ESCALATE
        else:
            req._qualification_retry = True

    technique: Technique = gen.get("technique", Technique.VOSS)
    rapport = gen.get("rapport", req.rapport)
    if experience is None and isinstance(rapport, dict):
        # O gerador não estabelece fatos que o cliente não declarou.
        rapport = {key: value for key, value in rapport.items() if key != EXPERIENCE_KEY}
    # Categoria do compromisso: o gerador tem prioridade (structured output do LLM,
    # passo futuro); sem ele, classificador deterministico rotula pelo texto.
    # Presenca da CHAVE, nao truthiness: um None EXPLICITO do gerador ("decidi que
    # nao ha compromisso") tem que vencer o heuristico, senao "nao damos desconto"
    # vira DESCONTO e o LATE segura um nao-compromisso (achado Codex).
    commitment: Optional[CommitmentCategory] = (
        gen["commitment_category"]
        if "commitment_category" in gen
        else classify_commitment(response_text)
    )

    if outcome == Outcome.ESCALATE:
        # O envelope exige texto nao vazio, mas a fala recusada nao pode sair da engine.
        response_text = _ESCALATION_TEXT
    if experience is not None:
        rapport = with_experience(rapport, experience)

    bant = (
        gen["bant"]
        if "bant" in gen
        else score_bant(*(turn.text for turn in req.history if turn.role == "user"), req.message)
    )

    return build_envelope(
        req,
        response_text=response_text,
        technique=technique,
        outcome=outcome,
        commitment_category=commitment,
        rapport=rapport,
        stage=gen.get("stage"),
        bant=bant,
    )
