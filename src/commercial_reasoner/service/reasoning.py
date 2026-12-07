"""Orquestracao do /reason: gera resposta -> grounding -> gate -> envelope.

Stateless: os fatos vem no request (grounded_facts). O gerador de resposta e
INJETAVEL (idioma da lib: como LLMExtractFn) - stub deterministico agora, Qwen +
SOUL + PLAYBOOK na Fase 1 seguinte, sem tocar esta orquestracao nem os testes.

Fronteira (design gate D3): a engine DECIDE. Se o gate bloqueia (valor financeiro
que nao confere), sinaliza `outcome=escalate` -> o LATE mostra a resposta-segura
(template da config) e avisa humano; a engine nao envia nada por conta propria.
"""
from __future__ import annotations

from typing import Callable, NamedTuple, Optional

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
    asks_goal_question,
    asks_known_experience,
    experience_in,
    goal_asked_in,
    has_declared_goal,
    requests_enrollment,
    stated_experience,
    with_qualification,
)

# Gerador de resposta: recebe o request, devolve os campos "de conteudo" do
# envelope. So o texto/tecnica/estagio; o gate e o envelope sao deste modulo.
GenerateFn = Callable[[ReasonRequest], "GeneratedTurn"]

class ReplyReview(NamedTuple):
    supported: bool
    asks_goal: bool


ReviewFn = Callable[[ReasonRequest, str], ReplyReview | None]

_ESCALATION_TEXT = "Vou encaminhar para a equipe."
_REVIEW_TEXT = "Preciso confirmar esse detalhe com a equipe."


class GeneratedTurn(dict):
    """Contrato do gerador: response_text (obrig.) + technique/outcome/rapport/
    stage/commitment_category (opcionais). dict simples p/ ser trivial de mockar."""


def _stub_generate(req: ReasonRequest) -> GeneratedTurn:
    return GeneratedTurn(
        response_text="(stub) resposta de contrato - reasoning real vem na Fase 1",
        technique=Technique.VOSS,
        outcome=Outcome.CONTINUE,
    )


def reason(
    req: ReasonRequest,
    generate: GenerateFn = _stub_generate,
    verify: ReviewFn | None = None,
) -> ResponseEnvelope:
    experience = stated_experience(req.message) or experience_in(req.rapport)
    goal_asked = goal_asked_in(req.rapport)
    goal_addressed = goal_asked or has_declared_goal(req.message)
    req = req.model_copy(update={
        "rapport": with_qualification(req.rapport, experience, goal_asked),
    })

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
        if outcome == Outcome.ESCALATE or check_response(response_text, canonical).decision == "block":
            outcome = Outcome.ESCALATE
            break
        if experience is not None and asks_known_experience(response_text):
            if attempt:
                outcome = Outcome.ESCALATE
                break
            req._retry_reason = "experience"
            continue
        if verify is None:
            break

        review = verify(req, response_text)
        if review is not None:
            asks_goal = review.asks_goal or asks_goal_question(response_text)
            if review.supported and not (goal_addressed and asks_goal):
                goal_asked = goal_asked or asks_goal
                break
            if not attempt:
                req._retry_reason = "goal" if review.supported else "unsupported"
                continue

        # A policy do interlocutor ainda pode substituir o fallback por uma
        # cotação determinística. Sem substituição, OUTRO exige revisão.
        response_text = _REVIEW_TEXT
        outcome = Outcome.CONTINUE
        gen = GeneratedTurn(
            response_text=response_text,
            outcome=outcome,
            commitment_category=CommitmentCategory.OUTRO,
        )
        break

    technique: Technique = gen.get("technique", Technique.VOSS)
    rapport = with_qualification(gen.get("rapport", req.rapport), experience, goal_asked)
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
