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
    FOLLOWUP_KEY,
    advance_past_experience_question,
    experience_in,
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
    previous_experience = experience_in(req.rapport)
    experience = stated_experience(req.message) or previous_experience
    followup_used = isinstance(req.rapport, dict) and (
        experience == previous_experience and req.rapport.get(FOLLOWUP_KEY) is True
    )
    if experience is not None:
        req = req.model_copy(update={"rapport": with_experience(req.rapport, experience, followup_used)})
    gen = generate(req)
    response_text: str = gen["response_text"]
    technique: Technique = gen.get("technique", Technique.VOSS)
    outcome: Outcome = gen.get("outcome", Outcome.CONTINUE)
    rapport = gen.get("rapport", req.rapport)
    if experience is None and isinstance(rapport, dict):
        # O gerador não estabelece fatos que o cliente não declarou.
        rapport = {key: value for key, value in rapport.items() if key not in (EXPERIENCE_KEY, FOLLOWUP_KEY)}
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

    # Gate financeiro deterministico sobre os fatos da conta (payload) - sem LLM.
    canonical = canonical_from_mapping(req.grounded_facts.model_dump())
    verdict = check_response(response_text, canonical)
    if verdict.decision == "block":
        outcome = Outcome.ESCALATE
    if outcome == Outcome.CONTINUE and experience is not None:
        advanced, followup_used = advance_past_experience_question(response_text, followup_used)
        if advanced is None:
            outcome = Outcome.ESCALATE
        else:
            response_text = advanced
    if outcome == Outcome.ESCALATE:
        # O envelope exige texto nao vazio, mas a fala recusada nao pode sair da engine.
        response_text = _ESCALATION_TEXT
    if experience is not None:
        rapport = with_experience(rapport, experience, followup_used)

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
