"""Orquestracao do /reason: gera resposta -> grounding -> gate -> envelope.

Stateless: os fatos vem no request (grounded_facts). O gerador de resposta e
INJETAVEL (idioma da lib: como LLMExtractFn) - stub deterministico agora, Qwen +
SOUL + PLAYBOOK na Fase 1 seguinte, sem tocar esta orquestracao nem os testes.

Fronteira (design gate D3): a engine DECIDE. Se o gate bloqueia (valor financeiro
que nao confere), sinaliza `outcome=escalate` -> o LATE mostra a resposta-segura
(template da config) e avisa humano; a engine nao envia nada por conta propria.
"""
from __future__ import annotations

import logging
import re
from time import perf_counter
from typing import Callable, NamedTuple, Optional

from ..memory import canonical_from_mapping, check_response
from .bant import _plain, score_bant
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

# Herda nível e saída do serviço Uvicorn, inclusive para decisões bem-sucedidas.
_logger = logging.getLogger("uvicorn.error.commercial_reasoner")


def _tokens(text: str) -> list[str]:
    return [word.rstrip("s") for word in re.findall(r"[a-z]+", _plain(text))]


def _pending_notice(topic: str, req: ReasonRequest) -> str:
    """Frase determinística para o ponto sem fonte (o revisor não julga incerteza).

    O tópico vem do gerador sem revisão: só sai se for um trecho contínuo da
    mensagem atual do cliente (artigo inicial à parte), senão vira a frase genérica.
    """
    topic = topic.strip().rstrip(".?!").strip()
    words = _tokens(topic)
    if words[:1] in (["a"], ["o"], ["um"], ["uma"]):
        words = words[1:]
    # Só a mensagem atual: um ponto de turno anterior já foi tratado.
    said = [_tokens(req.message)]
    echoed = words and any(
        spoken[i:i + len(words)] == words for spoken in said for i in range(len(spoken))
    )
    if len(topic) <= 60 and re.fullmatch(r"[^\W\d_]+(?: [^\W\d_]+)*", topic) and echoed:
        return f"Sobre {topic[0].lower()}{topic[1:]}, preciso confirmar com a equipe."
    return _REVIEW_TEXT


def log_reason_decision(req: ReasonRequest, step: str, decision: str, started: float) -> None:
    _logger.info(
        "reason_decision correlation_token=%s step=%s attempt=%d duration_ms=%.1f decision=%s",
        req.correlation_token, step, req._attempt, (perf_counter() - started) * 1000, decision,
    )


class GeneratedTurn(dict):
    """Contrato do gerador: response_text (obrig., pode ser vazio com pending_topic)
    + technique/outcome/rapport/stage/commitment_category/pending_topic (opcionais). dict simples p/ ser trivial de mockar."""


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
    # O que o cliente declarou em outra conversa conta como já respondido.
    earlier = [
        turn.text
        for conversation in (req.contact_context.other_conversations if req.contact_context else [])
        for turn in conversation.turns if turn.role == "user"
    ]
    # Sem ordem confiável entre conversas, declarações em conflito ficam desconhecidas.
    declared = set(filter(None, map(stated_experience, earlier)))
    experience = (
        stated_experience(req.message) or experience_in(req.rapport)
        or (declared.pop() if len(declared) == 1 else None)
    )
    goal_asked = goal_asked_in(req.rapport)
    goal_addressed = goal_asked or any(map(has_declared_goal, [req.message, *earlier]))
    req = req.model_copy(update={
        "rapport": with_qualification(req.rapport, experience, goal_asked),
    })

    canonical = canonical_from_mapping(req.grounded_facts.model_dump())
    # O contrato atual não fornece uma ação verificada de matrícula.
    enrollment_requested = requests_enrollment(req.message)
    for attempt in range(2):
        req._attempt = attempt + 1
        attempt_started = perf_counter()
        if enrollment_requested:
            gen = GeneratedTurn(
                response_text=_ESCALATION_TEXT,
                outcome=Outcome.ESCALATE,
                commitment_category=None,
            )
        else:
            gen = generate(req)
        response_text: str = gen["response_text"]
        topic = gen.get("pending_topic")
        reply = " ".join(filter(None, (response_text, topic and _pending_notice(topic, req))))
        outcome = gen.get("outcome", Outcome.CONTINUE)
        if outcome == Outcome.ESCALATE:
            break
        gate_started = perf_counter()
        if check_response(reply, canonical).decision == "block":
            log_reason_decision(req, "financial_gate", "financial_gate_block", gate_started)
            outcome = Outcome.ESCALATE
            break
        if experience is not None and asks_known_experience(response_text):
            if attempt:
                log_reason_decision(req, "attempt", "retry_exhausted", attempt_started)
                outcome = Outcome.ESCALATE
                break
            req._retry_reason = "experience"
            continue
        if verify is None:
            log_reason_decision(req, "attempt", "accepted", attempt_started)
            response_text = reply
            break

        # Só a parte afirmativa vai ao revisor; sem ela não há o que verificar.
        review = verify(req, response_text) if response_text else ReplyReview(True, False)
        if review is not None:
            # A revisão recebe a fala do cliente como contexto factual. Julgue a
            # sondagem somente no rascunho, sem herdar a intenção dessa fala.
            asks_goal = asks_goal_question(response_text)
            if review.supported and not (goal_addressed and asks_goal):
                goal_asked = goal_asked or asks_goal
                log_reason_decision(req, "attempt", "accepted", attempt_started)
                response_text = reply
                break
            if review.supported:
                log_reason_decision(req, "attempt", "goal_repetition", attempt_started)
            if not attempt:
                req._retry_reason = "goal" if review.supported else "unsupported"
                continue

        if attempt:
            log_reason_decision(req, "attempt", "retry_exhausted", attempt_started)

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
