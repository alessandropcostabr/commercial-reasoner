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
import os
import re
from datetime import date
from time import perf_counter
from typing import Callable, NamedTuple, Optional

from ..memory import canonical_from_mapping, check_response
from .bant import _plain, score_bant
from .class_choice import accepts_choice, choice_reply, retracts_choice
from .commitment import classify_commitment
from pydantic import ValidationError

from .contract import (
    SINGLE_VALUE_KINDS,
    CommercialFact,
    CommitmentCategory,
    Outcome,
    ReasonRequest,
    ResponseEnvelope,
    Technique,
    build_envelope,
)
from .product_qualification import (
    AFFIRMATIVE, AGE_FIELDS, BRIEF_ACTS, HEDGED, STATE_FIELDS, QualificationUpdate, bare_reply, brief_reply, decide,
    answers_only_the_focus, misattributed, project, qualification_question, supported_changes,
    _same_value, corrects_current, refusal_holds,
    verified_conflict_notice,
)
from .qualification import (
    asks_goal_question,
    asks_known_experience,
    asks_schedule_preference,
    experience_in,
    without_schedule_question,
    goal_asked_in,
    has_declared_goal,
    requests_enrollment,
    requests_human,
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
# Propõe declarações do cliente: dicts com kind, value, source e quote.
ExtractFn = Callable[[ReasonRequest], list[dict]]

_ESCALATION_TEXT = "Vou encaminhar para a equipe."
_REVIEW_TEXT = "Preciso confirmar esse detalhe com a equipe."
_UNRESOLVED_TEXT = "Não consigo responder com segurança agora."
_DURATION_NOTICE = "Ainda não tenho a duração confirmada para este curso."

# Herda nível e saída do serviço Uvicorn, inclusive para decisões bem-sucedidas.
_logger = logging.getLogger("uvicorn.error.commercial_reasoner")


def _tokens(text: str) -> list[str]:
    return [word.rstrip("s") for word in re.findall(r"[a-z]+", _plain(text))]


# Só perguntas isoladas. Um prazo de pagamento ou de acesso não é a duração do curso.
_COURSE_DURATION = re.compile(
    r"quanto (?:(?:tempo )?dura|tempo de duracao tem) (?:o|esse|este) curso"
    r"|(?:o|esse|este) curso dura quanto tempo"
    r"|qual (?:e )?(?:a )?duracao (?:do|desse|deste) curso"
)
# Horário de uma aula não é a duração do curso. Uma quantidade avulsa como
# "16h", por outro lado, é ambígua e basta para deixar a decisão em revisão.
_CLASS_SCHEDULE = re.compile(
    r"(?:^|[.;:!?] )(?:ha )?aulas (?=de |as |aos |nas )"
    r"|\b(?:das|as|segunda|terca|quarta|quinta|sexta|sabado|domingo)[,:]? "
    r"\d{1,2} *(?:h\d{0,2}|horas?|:\d\d)\b"
)
_POSSIBLE_DURATION = re.compile(
    r"\b\d{1,2}[/-]\d{1,2}\b|\d+ *(?:h\d{0,2}|aulas?|sem|mes|d|min)\b"
    r"|\b(?:\d+|dois|duas|tres|quatro|cinco|seis|sete|oito|nove|dez|onze|doze) "
    r"(?:segundas|tercas|quartas|quintas|sextas|sabados|domingos)\b"
    r"|(?<![a-z])(?:dura\w*|tempo|prazo|carga|conclu\w*|termin\w*|periodo\w*|"
    r"minutos?|horas?|dias?|seman\w*|quinzen\w*|mes(?:es)?|mensal\w*|"
    r"\w*mestr\w*|anos?|anual\w*|aulas|encontros?|modulos?|"
    r"janeiro|fevereiro|marco|abril|maio|junho|julho|agosto|setembro|outubro|novembro|dezembro)\b"
)


def _possible_duration(req: ReasonRequest) -> bool:
    """Procura indícios nas fontes, sem inferir duração ou confiar no rascunho."""
    sources = [req.playbook or "", *(f"{i.question} {i.answer}" for i in req.knowledge or ())]
    return any(_POSSIBLE_DURATION.search(_CLASS_SCHEDULE.sub(" ", _flat(text))) for text in sources)


def _pending_notice(topic: str, req: ReasonRequest) -> str:
    """Frase determinística para o ponto sem fonte (o revisor não julga incerteza).

    O tópico vem do gerador sem revisão: só sai se for um trecho contínuo da
    mensagem atual do cliente (artigo inicial à parte), senão vira a frase genérica.
    """
    topic = _notice_topic(topic, req)
    if topic:
        return f"Sobre {topic[0].lower()}{topic[1:]}, preciso confirmar com a equipe."
    return _REVIEW_TEXT


def _echoed_topic(topic: str, req: ReasonRequest) -> str | None:
    """O tópico do gerador, se for só letras e trecho contínuo da mensagem atual."""
    topic = topic.strip().rstrip(".?!").strip()
    words = _tokens(topic)
    if words[:1] in (["a"], ["o"], ["um"], ["uma"]):
        words = words[1:]
    # Só a mensagem atual: um ponto de turno anterior já foi tratado.
    spoken = _tokens(req.message)
    echoed = words and any(spoken[i:i + len(words)] == words for i in range(len(spoken)))
    if len(topic) <= 60 and re.fullmatch(r"[^\W\d_]+(?: [^\W\d_]+)*", topic) and echoed:
        return topic
    return None


# ponytail: lista fechada; "pago", "começo" e "ganho" ficam fora porque também são nomes ("curso pago").
_FIRST_PERSON = re.compile(
    r"\b(?:eu|me|mim|comigo|meus?|minhas?|vou|quero|posso|consigo|preciso|tenho|sou|estou|aprendo|recebo|faco)\b")


# "sobre tem certificado", "sobre e o estágio": o trecho literal não completa a frase do aviso.
_NOT_A_TOPIC = re.compile(r"(?:tem|e|da|pode|serve|vale|precisa|existe|ha|vai|mas|ela|ele)\b")


def _notice_topic(topic: str, req: ReasonRequest) -> str | None:
    """O tópico ecoado, se couber na voz do atendente ("sobre o que eu vou aprender" não cabe)."""
    echoed = _echoed_topic(topic, req)
    fits = echoed and not _FIRST_PERSON.search(_plain(echoed)) and not _NOT_A_TOPIC.match(_plain(echoed))
    return echoed if fits else None


# Atributos de conteúdo do curso: sem fonte, são falta de fonte, não pedido a encaminhar.
_CONTENT_TOPIC = re.compile(
    r"\b(?:aprend\w*|conteudos?|programa\w*|ementas?|certificad\w*|grade|materias?|disciplinas?|modulos?)\b"
)
# Promessa de ação, não menção: "o certificado é retirado na secretaria" fica.
_FORWARD_PROMISE = re.compile(
    r"\b(?:vou|vamos|irei|iremos|posso|vou te) (?:\w+ )?(?:encaminh|repass|transfer|passar (?:sua|a|essa) (?:duvida|pergunta))"
    r"|\bencaminhe[im]\b|\bencaminhamos\b|\bfoi encaminhad"
)


def _without_questions(text: str) -> str:
    """V1: a pergunta é só a do catálogo. A do rascunho sai sozinha, sem derrubar o resto da fala."""
    return " ".join(s for s in re.split(r"(?<=[.!?…])\s+|\n+", text.strip()) if s and "?" not in s)


def _without_forward_promise(text: str, pattern: re.Pattern = _FORWARD_PROMISE) -> str:
    """Tira frases que prometem encaminhar: no caminho continue, ninguém encaminha."""
    sentences = re.split(r"(?<=[.!?])\s+", text.strip())
    return " ".join(s for s in sentences if s and not pattern.search(_plain(s)))


# V1: a draft never promises to check. Only the engine writes the missing-source notice, and
# "preciso confirmar se a turma de quarta..." smuggles an unsourced premise past the reviewer.
_V1_PROMISE = re.compile(
    _FORWARD_PROMISE.pattern
    + r"|\b(?:preciso|vou|vamos|irei|posso|devo|precisamos) (?:\w+ )?"
      r"(?:confirmar|verificar|checar|conferir|consultar|perguntar)\b"
    + r"|\b(?:confirmo|verifico|checo|consulto)\b"
)


_TOPIC_FILLER = {
    "o", "a", "os", "as", "um", "uma", "que", "eu", "vou", "vai", "vamos", "do", "da", "dos", "das",
    "de", "e", "no", "na", "em", "para", "pra", "sobre", "curso", "qual", "quais", "como",
    "meu", "minha", "voce", "tem", "ter", "isso", "esse", "essa", "sera", "seria", "nele", "nela",
}
# Frase do playbook que manda passar um tipo de pedido adiante.
_ROUTING_RULE = re.compile(
    r"\b(?:encaminh|repass|transfir|transfer|direcion|redirecion|acion)\w*"
    r"|\b(?:passe|envie|leve|mande)\b[^.]{0,40}\b(?:secretaria|equipe|atendente|humano|consultor)"
)


def _routed_by_playbook(topic: str, playbook: str | None) -> bool:
    """Falso só para tópico de conteúdo do curso quando nenhuma regra de encaminhamento cita conteúdo.

    O escalate do gerador fica como hoje para qualquer outro tópico (vagas,
    disponibilidade, outra turma...): sinônimos não precisam casar com a regra.
    """
    # ponytail: lista fixa de atributos de conteúdo; trocar por regras estruturadas
    # de encaminhamento na config da conta se outra categoria errar do mesmo jeito.
    words = re.findall(r"[a-z0-9]+", _plain(topic))
    # Só tópico puramente de conteúdo deixa de escalar; misturado com outro pedido
    # ("vagas e conteúdo"), o escalate do gerador fica como hoje.
    if not words or any(not _CONTENT_TOPIC.fullmatch(w) and w not in _TOPIC_FILLER for w in words):
        return True
    rules = " ".join(s for s in re.split(r"(?<=[.!?])\s+", playbook or "") if _ROUTING_RULE.search(_plain(s)))
    if re.search(r"\b(?:todas?|todos|qualquer|quaisquer)\b", _plain(rules)):
        return True  # regra ampla ("todas as dúvidas"): na dúvida, escala como hoje
    # Uma só categoria: regra que cita qualquer atributo de conteúdo cobre todos
    # ("conteúdo do curso" cobre "o que vou aprender"); na dúvida, escala como hoje.
    return bool(_CONTENT_TOPIC.search(_plain(rules)))


def _key_words(text: str) -> set[str]:
    """Palavras que identificam o valor: ≥4 letras ou com dígito ("19h")."""
    return {w.rstrip("s") for w in re.findall(r"[a-z0-9]+", _plain(text))
            if len(w) >= 4 or any(c.isdigit() for c in w)}


def _flat(text: str) -> str:
    return " ".join(_plain(text).split())


_ENGINE_SHA = os.environ.get("CR_ENGINE_SHA", "unknown")


def _verified_facts(req: ReasonRequest, proposed: list[dict]) -> list[CommercialFact]:
    """Só aceita fato cuja citação é trecho exato de uma fala do cliente.

    Mesma regra da segunda barreira do LATE: quote.strip() é substring exata
    (sem normalizar caixa nem acento) do texto de um turno do cliente.
    """
    current = [req.message, *(t.text for t in req.history if t.role == "user")]
    other = [
        (conversation.last_activity_on, turn.text)
        for conversation in (req.contact_context.other_conversations if req.contact_context else [])
        for turn in conversation.turns if turn.role == "user"
    ]
    facts = []
    for item in proposed:
        quote = item.get("quote") if isinstance(item, dict) else None
        if not isinstance(quote, str) or not quote.strip() or item.get("kind") == "pending_question":
            continue
        needle = quote.strip()
        # Escolha de turma e objeção só valem ditas na mensagem atual: o history
        # não traz data e pode guardar a escolha de uma turma já encerrada.
        if item.get("kind") in ("class_choice", "objection") and needle not in req.message:
            continue
        if any(needle in text for text in current):
            evidence = {"where": "current_conversation", "on": date.today().isoformat()}
        else:
            on = next((day for day, text in other if needle in text), None)
            if on is None:
                continue
            evidence = {"where": "other_conversation", "on": on}
        source = item.get("source")
        value = item.get("value")
        # Declaração sem nenhuma palavra do valor na fala ("essa mesmo") é inferência.
        if source == "customer" and isinstance(value, str) and not (_key_words(value) & _key_words(needle)):
            source = "engine_inference"
        try:
            fact = CommercialFact.model_validate({
                "kind": item.get("kind"), "value": value, "source": source,
                "evidence": {**evidence, "quote": needle},
            })
        except ValidationError:
            continue
        if fact.kind == "class_choice" and not accepts_choice(req, fact):
            continue
        facts.append(fact)
    return facts


def _merge_facts(current: list[CommercialFact], new: list[CommercialFact], message: str):
    """Fato omitido fica; tipo de valor único é substituído; os demais acumulam.

    Como no LATE, só a mensagem atual substitui um valor vigente: fato citado
    do history ou de outra conversa apenas preenche um kind ainda vazio.
    """
    facts, changed = list(current), []
    filled = {fact.kind for fact in current}
    for fact in new:
        # Reafirmação na mensagem atual volta no set, para o LATE datar o valor de novo.
        def _same(old):
            return old.kind == fact.kind and _flat(old.value) == _flat(fact.value)
        if any(map(_same, facts)):
            if fact.evidence.quote not in message:
                continue
            facts = [old for old in facts if not _same(old)]  # reafirmado substitui, sem duplicar
        if fact.kind in SINGLE_VALUE_KINDS and fact.kind in filled and fact.evidence.quote not in message:
            continue
        if fact.kind in SINGLE_VALUE_KINDS:
            # Um set por kind de valor único em cada update: vale o último proposto.
            facts = [old for old in facts if old.kind != fact.kind]
            changed = [old for old in changed if old.kind != fact.kind]
        facts.append(fact)
        changed.append(fact)
    return facts[-20:], changed


def log_reason_decision(req: ReasonRequest, step: str, decision: str, started: float) -> None:
    _logger.info(
        "reason_decision correlation_token=%s engine_sha=%s step=%s attempt=%d duration_ms=%.1f decision=%s",
        req.correlation_token, _ENGINE_SHA, step, req._attempt, (perf_counter() - started) * 1000, decision,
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
    extract: ExtractFn | None = None,
) -> ResponseEnvelope:
    if req.qualification is not None:
        return _reason_qualified(req, generate, verify, extract)
    # O que o cliente declarou em outra conversa conta como já respondido.
    earlier = [
        turn.text
        for conversation in (req.contact_context.other_conversations if req.contact_context else [])
        for turn in conversation.turns if turn.role == "user"
    ]
    # Sem ordem confiável entre conversas, declarações em conflito ficam desconhecidas.
    declared = set(filter(None, map(stated_experience, earlier)))
    goal_asked = goal_asked_in(req.rapport)
    goal_addressed = goal_asked or any(map(has_declared_goal, [req.message, *earlier]))
    from_state = None
    changed: list[CommercialFact] = []
    cleared: list[str] = []
    if req.commercial_state is not None:
        started = perf_counter()
        proposed = extract(req) if extract else []
        verified = _verified_facts(req, proposed)
        current = req.commercial_state.facts
        # Uma troca explícita já substitui a escolha. Nunca mande set e clear juntos.
        if (any(f.kind == "class_choice" for f in current) and retracts_choice(req.message)
                and not any(f.kind == "class_choice" for f in verified)):
            cleared.append("class_choice")
            current = [f for f in current if f.kind not in cleared]
        req._state_facts, changed = _merge_facts(current, verified, req.message)
        changed = changed[-10:]
        kinds = ",".join(sorted({fact.kind for fact in changed})) or "-"
        log_reason_decision(
            req, "state", f"state_set={kinds} state_discarded={len(proposed) - len(verified)}"
            + (" state_clear=class_choice" if cleared else ""), started,
        )
        # O estado também alimenta as travas determinísticas de repetição.
        goal_addressed = goal_addressed or any(fact.kind == "goal" for fact in req._state_facts)
        # experience é de valor único: o fato vigente corrige rapport e outras conversas.
        from_state = next((stated_experience(fact.evidence.quote)
                           for fact in req._state_facts if fact.kind == "experience"), None)
    experience = (
        stated_experience(req.message) or from_state or experience_in(req.rapport)
        or (declared.pop() if len(declared) == 1 else None)
    )
    experience_known = experience is not None or any(
        fact.kind == "experience" for fact in req._state_facts)
    schedule_facts = [f for f in req._state_facts if f.kind in ("schedule_preference", "class_choice")]
    schedule_known = bool(schedule_facts)
    known_hours = any(re.search(r"\d|\bhorario", _plain(f.value + " " + f.evidence.quote)) for f in schedule_facts)
    facts = req._state_facts
    req = req.model_copy(update={
        "rapport": with_qualification(req.rapport, experience, goal_asked),
    })
    req._state_facts = facts

    own_choice = choice_reply(req)
    canonical = canonical_from_mapping(req.grounded_facts.model_dump())
    # O contrato atual não fornece uma ação verificada de matrícula.
    enrollment_requested = requests_enrollment(req.message)
    pending_topic = None
    structured_review = req.commercial_state is not None and req.knowledge is not None
    duration_question = structured_review and bool(
        _COURSE_DURATION.fullmatch(_flat(req.message).rstrip("?.! ")))
    missing_duration = duration_question and not _possible_duration(req)
    for attempt in range(2):
        req._attempt = attempt + 1
        attempt_started = perf_counter()
        if own_choice:
            # Só declara o estado do contato. Não há informação da oferta para revisar.
            log_reason_decision(req, "attempt", "choice_status", attempt_started)
            response_text = own_choice
            outcome = Outcome.CONTINUE
            gen = GeneratedTurn(response_text=response_text, commitment_category=None)
            break
        if enrollment_requested:
            gen = GeneratedTurn(
                response_text=_ESCALATION_TEXT,
                outcome=Outcome.ESCALATE,
                commitment_category=None,
            )
        else:
            gen = generate(req)
        response_text: str = gen["response_text"]
        req._cited_items, conflict = _knowledge_refs(req, gen)
        if conflict and response_text:
            # Fontes divergentes: nenhum valor sai, só a frase do ponto pendente.
            log_reason_decision(req, "attempt", "knowledge_conflict_text_removed", attempt_started)
            # A fala some, e com ela as citações de apoio.
            gen = GeneratedTurn({**gen, "response_text": "", "cited_item_ids": [],
                                 "pending_topic": gen.get("pending_topic") or req.message})
            req._cited_items = []
            response_text = ""
        if schedule_known and asks_schedule_preference(response_text, known_hours):
            # Preferência já declarada: a pergunta sai da fala, sem nova chamada ao modelo.
            log_reason_decision(req, "attempt", "schedule_question_removed", attempt_started)
            response_text = without_schedule_question(response_text, known_hours)
        topic = gen.get("pending_topic")
        if (gen.get("outcome") == Outcome.ESCALATE and topic and not enrollment_requested
                and not requests_human(req.message) and not _routed_by_playbook(topic, req.playbook)):
            # O ponto não está entre os pedidos que o playbook manda encaminhar:
            # é falta de fonte, tratada como hoje (frase de confirmação).
            log_reason_decision(req, "attempt", "routing_not_in_playbook", attempt_started)
            # A fala foi escrita para um encaminhamento que não acontece: sai só a confirmação.
            gen = GeneratedTurn({**gen, "outcome": Outcome.CONTINUE, "response_text": ""})
            response_text = ""
        if topic and gen.get("outcome", Outcome.CONTINUE) != Outcome.ESCALATE:
            response_text = _without_forward_promise(response_text)
        reply = " ".join(filter(None, (response_text, topic and _pending_notice(topic, req))))
        outcome = gen.get("outcome", Outcome.CONTINUE)
        if outcome == Outcome.ESCALATE:
            pending_topic = topic if not enrollment_requested else None
            break
        gate_started = perf_counter()
        if check_response(reply, canonical).decision == "block":
            log_reason_decision(req, "financial_gate", "financial_gate_block", gate_started)
            outcome = Outcome.ESCALATE
            break
        if experience_known and asks_known_experience(response_text):
            if attempt:
                log_reason_decision(req, "attempt", "retry_exhausted", attempt_started)
                outcome = Outcome.ESCALATE
                break
            req._retry_reason = "experience"
            continue
        # A fala era só a pergunta de horário removida: nova tentativa, depois o fallback.
        emptied = not reply.strip()
        if emptied and not attempt:
            log_reason_decision(req, "attempt", "schedule_question_only", attempt_started)
            req._retry_reason = "schedule"
            continue
        if verify is None and not emptied:
            log_reason_decision(req, "attempt", "accepted", attempt_started)
            response_text, pending_topic = reply, topic
            break

        # Só a parte afirmativa vai ao revisor; sem ela não há o que verificar.
        review = None if emptied else (
            verify(req, response_text) if response_text else ReplyReview(True, False))
        if review is not None:
            # A revisão recebe a fala do cliente como contexto factual. Julgue a
            # sondagem somente no rascunho, sem herdar a intenção dessa fala.
            asks_goal = asks_goal_question(response_text)
            if review.supported and not (goal_addressed and asks_goal):
                goal_asked = goal_asked or asks_goal
                log_reason_decision(req, "attempt", "accepted", attempt_started)
                response_text, pending_topic = reply, topic
                break
            if review.supported:
                log_reason_decision(req, "attempt", "goal_repetition", attempt_started)
            if not attempt:
                req._retry_reason = "goal" if review.supported else "unsupported"
                continue

        # Duas reprovações não provam falta de fonte. A pergunta e as fontes
        # podem comprovar a lacuna independentemente de ambos os rascunhos.
        # Com itens, a verificação de assunto ou conflito pode ter falhado.
        if (attempt and req._retry_reason == "unsupported" and review is not None
                and not review.supported and missing_duration and not req.knowledge):
            pending_topic = req.message.strip()
            response_text = _DURATION_NOTICE
            log_reason_decision(req, "attempt", "missing_course_duration", attempt_started)
        else:
            if attempt:
                log_reason_decision(req, "attempt", "retry_exhausted", attempt_started)
            response_text = _UNRESOLVED_TEXT if structured_review else _REVIEW_TEXT

        # A policy do interlocutor ainda pode substituir o fallback por uma
        # cotação determinística. Sem substituição, OUTRO exige revisão.
        outcome = Outcome.CONTINUE
        gen = GeneratedTurn(
            response_text=response_text,
            outcome=outcome,
            commitment_category=CommitmentCategory.OUTRO,
        )
        break

    # Um tópico ainda pode acompanhar uma fala parcial aceita. Só depois do
    # gate e da revisão, remova a promessa, o texto e eventuais citações sem uso.
    if (duration_question and outcome == Outcome.CONTINUE and pending_topic
            and not _knowledge_refs(req, gen)[1]):
        if not missing_duration:
            log_reason_decision(req, "attempt", "duration_needs_review", attempt_started)
            pending_topic = None
            response_text = _UNRESOLVED_TEXT
        else:
            pending_topic = req.message.strip()
            response_text = _DURATION_NOTICE
        gen = GeneratedTurn(response_text=response_text, commitment_category=CommitmentCategory.OUTRO)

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
        **(_state_fields(req, changed, cleared, outcome, gen, pending_topic) if req.commercial_state is not None else {}),
        **({"knowledge_citations": _knowledge_citations(req, gen, outcome)} if req.knowledge is not None else {}),
    )


def _knowledge_refs(req, gen) -> tuple[list, list[str]]:
    """Itens citados que a engine aceita e ids em conflito, só entre os enviados.

    Um item apontado em conflito nunca conta como citado: sem ele na evidência,
    o revisor reprova a fala que se apoiar nele (regra de conflito da SPEC).
    """
    sent = {item.id: item for item in req.knowledge or ()}
    # Um id basta: a divergência pode ser entre um item e o playbook.
    named = [i for i in gen.get("knowledge_conflict") or () if i in sent]
    conflict = list(dict.fromkeys(named + [i for i in req._conflict_ids if i in sent]))
    cited = [sent[i] for i in dict.fromkeys(gen.get("cited_item_ids") or ()) if i in sent and i not in conflict]
    return cited, conflict


def _knowledge_citations(req, gen, outcome) -> list[dict]:
    started = perf_counter()
    cited, conflict = _knowledge_refs(req, gen)
    if outcome == Outcome.ESCALATE:
        cited = []  # a fala do gerador não sai da engine
    log_reason_decision(req, "knowledge", f"cited={','.join(i.id for i in cited) or '-'} "
                                          f"conflict={','.join(conflict) or '-'}", started)
    revision = {item.id: item.revision for item in req.knowledge}
    return ([{"id": item.id, "revision": item.revision, "use": "support"} for item in cited]
            + [{"id": i, "revision": revision[i], "use": "conflict"} for i in conflict])


def _state_fields(req, changed, cleared, outcome, gen, pending_topic) -> dict:
    # Só o ponto que o gerador nomeou vira pendência; escalate técnico
    # continua sem pendência. A exceção é a recuperação de duração sem
    # fonte após duas reprovações de conteúdo, ancorada na fala do cliente.
    pending = None
    _, conflict = _knowledge_refs(req, gen)
    if conflict and outcome != Outcome.ESCALATE:
        # Itens divergentes: nenhum valor afirmado, o ponto segue como pendência.
        pending = {
            "topic": _echoed_topic(pending_topic or "", req) or req.message.strip()[:120],
            "reason": "knowledge_conflict",
        }
    elif pending_topic and pending_topic.strip():
        # Só o encaminhamento explícito do gerador segue a regra do playbook.
        routed = gen.get("outcome") == Outcome.ESCALATE
        # O tópico não passa pelo revisor: fora do eco, vai a fala do próprio cliente.
        pending = {
            "topic": _echoed_topic(pending_topic, req) or req.message.strip()[:120],
            "reason": "routing_rule" if routed else "missing_source",
        }
    return {
        "state_update": {"set": [fact.model_dump(mode="json") for fact in changed], "clear": cleared},
        "pending": pending,
    }


_CLARIFY_TEXT = "Só para esclarecer: o curso é para você ou para outra pessoa?"
_PAUSE_TEXT = "Entendi. Se surgir alguma dúvida, é só perguntar."
_QUALIFIED_HOLD = "Não tenho informação segura para responder a esse ponto agora."
# D1 (#61): the only concrete step an invitation may name is the handoff to the team; the integrator executes it.
_HANDOFF_INVITE = "Quer que eu passe seu atendimento para a secretaria?"
_HANDOFF_TEXT = "Entendi seu pedido."

# ponytail: fixed and conservative. Only an offer to tell the prices as the whole last sentence of the
# bot's last item; any other shape (another subject, a condition, two offers) is not recognized and the
# reply stays as it was. Widen it when a real transcript shows a missed phrasing.
_PRICE_WORD = r"(?:os |as |o |a )?(?:valor(?:es)?|preco(?:s)?|investimento)(?: do curso)?"
_PRICE_INVITE = re.compile(
    r"^(?:se (?:quiser|preferir)[, ]+)?(?:eu )?posso (?:te |lhe )?(?:informar|enviar|passar|mostrar|apresentar) "
    + _PRICE_WORD + r"$"
    r"|^(?:voce )?quer que eu (?:te )?(?:informe|envie|passe|mostre|apresente) " + _PRICE_WORD + r"$"
    r"|^(?:voce )?(?:quer|gostaria de|deseja) (?:saber|receber|ver) " + _PRICE_WORD + r"$"
)
_NOT_AFFIRMATIVE_ANSWER = frozenset({"nao", "n"})
# ponytail: maintainer decision 2026-12-22 (#61, D2): the short, clear yeses that accept the delivered handoff
# invitation, and nothing else. Never "pode ser" or a hedge. Accepting only: never field evidence (I13).
_SHORT_YES = frozenset({"sim", "s", "ok", "okay", "claro", "certo", "beleza", "uhum", "aham", "pode", "pode sim"})


def invites_price(text: str) -> bool:
    """The text ends by offering to inform the prices, and that is its only question."""
    parts = [x.strip(" ,") for x in re.findall(r"[^.!?]+[.!?]*", _plain(text)) if x.strip(" ,.!?")]
    if not parts or any("?" in earlier for earlier in parts[:-1]):
        return False  # another question came before: a yes could be answering that one
    return bool(_PRICE_INVITE.match(" ".join(parts[-1].strip(" .!?,").split())))


def invites_handoff(text: str) -> bool:
    """The delivered text ends with the engine's own handoff invitation, and that is its only question."""
    parts = [x for x in re.findall(r"[^.!?]+[.!?]*", text) if x.strip(" ,.!?")]
    return (bool(parts) and not any("?" in x for x in parts[:-1])
            and bare_reply(parts[-1]) == bare_reply(_HANDOFF_INVITE))


def _hedged(text: str) -> bool:
    """A hedge anywhere in the message (D2): it never accepts. Refuses only, like `brief_reply`."""
    # ponytail: HEDGED phrases plus their "acho que" stem, matched as whole words; refuses (fails closed), never
    # recognizes. Widen it only when a real transcript shows a hedge that got through.
    words = f" {' '.join(_words(text))} "
    return any(f" {h} " in words for h in HEDGED | {"acho que"})


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", _plain(text))


def _no_safe_answer(req) -> str:
    """I2: the no-safe-information notice answers a question; a message that asks nothing gets the courtesy."""
    return _QUALIFIED_HOLD if "?" in req.message else _PAUSE_TEXT


def _upfront(req) -> list:
    return [p for p in req.grounded_facts.prices if p.modality.strip().lower() == "upfront"]


def _price_text(req) -> str | None:
    """Fixed text with the published upfront price(s), or None when it cannot be stated safely.

    A description may carry a restriction (who the price is for, what it covers) that a fixed sentence
    would drop, so a described price is never put in the fixed text: the drafts or the hold remain.
    """
    prices = _upfront(req)
    if not prices or any((p.description or "").strip() for p in prices):
        return None
    money = [f"R$ {p.value:,.2f}".replace(",", "_").replace(".", ",").replace("_", ".") for p in prices]
    return f"O valor à vista do curso é {' ou '.join(money)}." if len(money) == 1 else (
        f"Os valores à vista do curso são {', '.join(money[:-1])} e {money[-1]}.")


def _reason_qualified(req, generate, verify, extract) -> ResponseEnvelope:
    """V1 uses published fields and explicit declarations, not legacy rapport.

    Offer verification, knowledge citations, financial gate and outcome semantics
    remain in force. The plan never writes the integrator's asked/focus marks.
    """
    q = req.qualification
    original_facts = req.commercial_state.facts
    req = req.model_copy(update={"rapport": None})
    req._state_facts = [f for f in original_facts if f.source == "customer"]
    p = project(q, req._state_facts)
    changes, changed, clear, conflicts = [], [], [], []
    enrollment = requests_enrollment(req.message)
    started, label = perf_counter(), "none"
    asks_nothing = False

    def finish(text, plan, outcome=Outcome.CONTINUE, gen=None, topic=None, fallback="-"):
        gen = gen or {}
        if conflicts and plan.action == "hold" and outcome == Outcome.CONTINUE:
            # A verified record is never edited by the conversation: say so, without asking.
            text = " ".join(filter(None, (text, verified_conflict_notice(conflicts[0]))))
        update = plan.model_dump(exclude_unset=True)
        update["changes"] = [change.model_dump(exclude_unset=True) for change in changes]
        state = _state_fields(req, changed, clear, outcome, gen, topic)
        if asks_nothing and topic is None:
            # Diverging items without an asked point: the citations report them, nothing is left pending.
            state["pending"] = None
        try:
            extension = QualificationUpdate.model_validate(update)
        except ValidationError:
            # Never truncate evidence or keep a draft dependent on discarded data.
            extension = decide(q, project(q, original_facts), outcome=outcome.value, blocked=True)
            state["state_update"] = {"set": [], "clear": []}
            fallback = "invalid_update"
            if outcome == Outcome.CONTINUE:
                text, gen, state["pending"] = _no_safe_answer(req), {}, None
        # D10: label, plan and fallback reason only, never the conversation.
        log_reason_decision(req, "qualification",
                            f"label={label} plan={extension.action} fallback={fallback}", started)
        return build_envelope(
            req, response_text=text, technique=gen.get("technique", Technique.VOSS),
            outcome=outcome, commitment_category=gen.get(
                "commitment_category", classify_commitment(text)),
            bant=score_bant(req.message), qualification_update=extension,
            **state,
            **({"knowledge_citations": _knowledge_citations(req, gen, outcome)}
               if req.knowledge is not None else {}),
        )

    if requests_human(req.message) or enrollment:
        # Even a complete profile is not proof that a transfer or enrollment occurred.
        return finish(_HANDOFF_TEXT, decide(q, p, outcome="escalate"), Outcome.ESCALATE)

    proposed = extract(req) if extract else []
    proposal = req._qualification_proposal
    if proposal is not None:
        label = proposal.kind
    mixed = False  # a brief act carrying an item or a question: the model contradicts itself (fail closed)
    if proposal is not None and proposal.kind in BRIEF_ACTS:
        # I13: a brief act (acknowledgement, acceptance, refusal) declares nothing, so nothing it carries enters.
        # An item or a question next to it is the model contradicting itself: the turn is inconclusive (fail closed).
        mixed = bool(proposal.changes or proposal.clear or proposed) or "?" in req.message
        proposal = proposal.model_copy(update={
            "changes": [], "clear": [], "kind": "inconclusive" if mixed else proposal.kind})
        req._qualification_proposal, proposed = proposal, []
    blocked = hard_block = proposal is None
    # I13: a brief message is never evidence; its items are refused one by one below (`brief_reply`).
    brief = proposal is not None and brief_reply(req.message) and bool(proposal.changes or proposal.clear or proposed)
    if proposal is not None:
        old_beneficiary = p.confirmed.get("beneficiary")
        proposed_beneficiary = next((c.value for c in proposal.changes
                                     if c.id == "beneficiary" and c.op == "set"), old_beneficiary)
        if (proposal.kind == "clarify"
                or any(c.id == "beneficiary" and c.op == "clear" for c in proposal.changes)
                or (old_beneficiary is not None and old_beneficiary != proposed_beneficiary)):
            # Do not generate personalized text from the previous beneficiary's profile.
            plan = QualificationUpdate(
                **q.identity(), changes=[], phase=q.ordered_fields[0].phase,
                action="clarify", target="beneficiary",
            )
            return finish(_CLARIFY_TEXT, plan)
        try:
            changes, conflicts, rejected = supported_changes(q, proposal, req.message, original_facts)
            # A refused item leaves alone, but the turn must not invite on an outdated value or insist
            # on a field the person may have refused.
            insist = any(refusal_holds(q, original_facts, c.id, c.value, c.op) for c in rejected)
            beneficiary = proposed_beneficiary
            applicable = {f.id for f in q.fields if f.applies(beneficiary) is True}
            verified = [
                f for f in _verified_facts(req, proposed)
                if f.source == "customer" and f.evidence.quote in req.message
                and "?" not in f.evidence.quote
                and not brief_reply(f.evidence.quote) and not brief_reply(req.message)
                and not misattributed(f.kind, f.evidence.quote, beneficiary)
                and (f.kind not in STATE_FIELDS or f.kind in applicable)
            ]
            # Annex C: only an explicit retraction in the current message removes a choice.
            retracted = retracts_choice(req.message)
            insist = insist or any(
                corrects_current(q, original_facts, f["kind"], f.get("value")) for f in proposed
                if isinstance(f, dict) and isinstance(f.get("kind"), str)
                and not any(v.kind == f["kind"] and _same_value(v.value, f.get("value")) for v in verified))
            clear = []
            for kind in proposal.clear:
                if kind in {f.kind for f in verified}:
                    continue  # redundant: saving the new value already replaces the old one
                if (brief or (kind == "class_choice" and not retracted) or kind not in {f.kind for f in original_facts}
                        or (kind in STATE_FIELDS and kind not in applicable)):
                    insist = True  # an invalid clear leaves alone, the rest of the turn stays
                    continue
                clear.append(kind)
            if (retracted and "class_choice" not in clear
                    and any(f.kind == "class_choice" for f in original_facts)
                    and not any(f.kind == "class_choice" for f in verified)):
                clear.append("class_choice")
            clashes = {c.id for c in changes}.intersection(f.kind for f in verified)
            if clashes:  # same id in both slots: nothing of it enters, and the turn does not go on as if it did
                insist = True
                changes = [c for c in changes if c.id not in clashes]
                verified = [f for f in verified if f.kind not in clashes]
            remaining = [
                f for f in req._state_facts if f.kind not in clear
                and (f.kind not in STATE_FIELDS or f.kind in applicable)
            ]
            req._state_facts, changed = _merge_facts(remaining, verified, req.message)
            if len(changed) > 10:
                raise ValueError("state update exceeds contract")
            # Enforce the same projection budget before any text can rely on it.
            req.commercial_state.__class__(
                interest=req.commercial_state.interest, facts=req._state_facts)
            changed_kinds = set(clear) | {
                f.kind for f in changed if not any(
                    old.kind == f.kind and old.value == f.value for old in original_facts)
            }
            p = project(q, req._state_facts, changes, changed_kinds=changed_kinds)
        except (ValueError, ValidationError):
            changes, changed, clear, conflicts = [], [], [], []
            req._state_facts = [f for f in original_facts if f.source == "customer"]
            p = project(q, req._state_facts)
            return finish(_no_safe_answer(req), decide(q, p, blocked=True), fallback="invalid_proposal")
        # What the extractor's own doubt ("inconclusive") must not hide: a real conflict, a refused
        # correction or an objection still block, even when a bare yes accepts a price invitation.
        hard_block = proposal.kind == "blocked" or bool(conflicts) or insist or any(
            f.kind == "objection" for f in changed
        )
        blocked = hard_block or proposal.kind == "inconclusive" or brief

    kind = proposal.kind if proposal else "blocked"
    if kind == "factual" and not blocked and answers_only_the_focus(q, req.message, changes, changed, clear):
        kind = "discovery"
    reply = bare_reply(req.message)
    price_invite = False
    last_bot = req.history[-1].text if req.history and req.history[-1].role == "bot" else None
    invited = last_bot is not None and invites_handoff(last_bot)
    advancing = any(c.id == "intent" and c.op == "set" and c.value == "advance" for c in changes)
    hedged = _hedged(req.message)
    # D2: a short clear yes accepts the first delivered invitation; an earlier one was not accepted (I7).
    # D9: an acceptance in other words is the extractor's label plus the adjacency checked here. A hedge, a "no"
    # or another brief confirmation never accepts, whatever the label.
    first_invite = sum(m.role == "bot" and invites_handoff(m.text) for m in req.history) == 1
    accepts = (reply in _SHORT_YES and first_invite) or advancing or (
        kind == "acceptance" and not hedged and not brief_reply(req.message)
        and not _NOT_AFFIRMATIVE_ANSWER.intersection(_words(req.message)))
    if (invited and not hard_block and not mixed and p.focus is None and "?" not in req.message
            and p.fit != "fail" and accepts):
        # D2: a yes (or a new declared advance) right after the delivered invitation accepts the handoff, and only
        # that: the integrator transfers and confirms with its own receipt; nothing is enrolled or promised.
        return finish(_HANDOFF_TEXT, decide(q, p, outcome="escalate"), Outcome.ESCALATE)
    if (advancing and kind == "discovery" and not blocked and "?" not in req.message and p.missing
            and set(p.missing) <= set(p.asked) | set(p.declined) and not p.unresolved
            and "beneficiary" in p.confirmed and p.fit != "fail"):
        # D3/D5: advancing with a required item asked or declined goes to the team with the partial record; the
        # item is neither asked again nor insisted on. A required item never asked keeps its one question.
        return finish(_HANDOFF_TEXT, decide(q, p, outcome="escalate"), Outcome.ESCALATE)
    # The customer's brief act on the engine's last delivered sentence (section 6.3). Recognized by the
    # extractor's label plus verified adjacency (D9), and by the existing bare-no reading for a refusal or a
    # negation. None of them writes anything.
    act = None
    ambiguous = False
    if last_bot is not None and "?" not in req.message and p.focus is None and not hard_block:
        # A statement (summary, pause, courtesy): no question and no offer a yes could accept.
        statement = "?" not in last_bot and not invites_price(last_bot)
        if invited and (reply in _NOT_AFFIRMATIVE_ANSWER or kind == "refusal"):
            act = "refusal"
        elif statement and reply in _NOT_AFFIRMATIVE_ANSWER:
            act = "negation"
        elif statement and kind == "acknowledgement":
            act = "acknowledgement"
    if act:
        blocked, kind = act == "negation", "factual"
    elif kind in BRIEF_ACTS or (invited and hedged):
        # No verified adjacency, or a hesitation to the invitation: an ambiguity, never an authorization (a yes
        # to a price invitation still is, below). The hold gets the courtesy, never the invitation again (I7).
        blocked, ambiguous = True, p.focus is None
    if not act and reply in AFFIRMATIVE | HEDGED:
        # No affirmative signal may complete a field or authorize a sale. A hedge
        # authorizes nothing; an affirmation only answers the adjacent invitation.
        # The clarification and the pause text leave no focus; a yes/no answers neither of them.
        adjacent = bool(req.history) and req.history[-1].role == "bot"
        # A bare yes right after a proven invitation to inform the prices accepts that one thing: the
        # extractor's "inconclusive" does not block it, anything else that blocks still does.
        price_invite = (adjacent and reply in AFFIRMATIVE - _NOT_AFFIRMATIVE_ANSWER and not hard_block
                        and p.focus is None and invites_price(req.history[-1].text)
                        and bool(_upfront(req)))
        # Anything else a bare yes or no could answer (an old vague invitation, a question, a summary with a
        # wrong label) is an ambiguity, whatever the extractor's label (C61-15).
        recognized = adjacent and invites_price(req.history[-1].text)
        blocked = (blocked and not price_invite) or reply in HEDGED or p.focus is not None or not recognized
        # The beneficiary clarification keeps its own hold (section 4): the courtesy would drop its question.
        ambiguous = ambiguous or (p.focus is None and (reply in HEDGED or not recognized) and not (
            adjacent and bare_reply(req.history[-1].text) == bare_reply(_CLARIFY_TEXT)))
        kind = "factual"
    priority = ("schedule_preference" if kind == "recommendation" else
                next((f.id for f in q.fields if f.id in AGE_FIELDS), None)
                if kind == "age_question" else None)
    discovery = kind == "discovery" or (
        kind in {"recommendation", "age_question"} and priority in p.eligible)
    if kind == "age_question" and proposal and not proposal.age_rule:
        blocked = True
    # A doubt gets its answer and then the next open question; never after a brief reply, which asked nothing.
    # Nothing personal is asked before knowing who the course is for: "você já trabalha na área?" would guess it.
    follow_up = (not discovery and kind in {"factual", "recommendation"} and not act
                 and proposal.kind in {"factual", "recommendation"} and not brief_reply(req.message)
                 and ("beneficiary" in p.confirmed or "beneficiary" in p.eligible))
    plan = decide(q, p, blocked=blocked, factual=not discovery, discovery=discovery,
                  priority=priority, follow_up=follow_up)
    if follow_up and plan.target in AGE_FIELDS and not proposal.age_rule:
        # Without the published rule the age is not asked, and the answer still goes out alone.
        plan = decide(q, p, blocked=blocked, factual=True)
    req._follow_up = follow_up = follow_up and plan.action == "ask"
    if plan.action == "ask" and plan.target in AGE_FIELDS and (not proposal or not proposal.age_rule):
        plan = decide(q, p, blocked=True)
    if plan.action == "offer" and not advancing and any(
            m.role == "bot" and invites_handoff(m.text) for m in req.history):
        # I7: an invitation delivered and not accepted is not repeated without a new declaration of advance.
        plan = decide(q, p, blocked=blocked, factual=True)
    if price_invite and plan.action == "pause":
        # Pausing the questions does not refuse a price the customer just accepted.
        plan = QualificationUpdate(**q.identity(), changes=[], phase=plan.phase, action="answer", target=None)
    if brief and plan.action == "hold":
        # I13: what the extractor read into a brief confirmation was refused. A short courtesy, without a question
        # and without asking the field again; no draft, so nothing can restate the refused value.
        return finish(_PAUSE_TEXT, plan, fallback="brief_confirmation")
    if own_choice := choice_reply(req):
        # Annex C: a statement about the contact's own decision needs no offer source.
        return finish(own_choice, decide(q, p, blocked=blocked, factual=True))
    if ambiguous and plan.action == "hold" and "?" not in req.message:
        # C61-15, I7: a bare yes or no that answers nothing proven, a hesitation to the invitation or a brief act
        # without adjacency gets the fixed courtesy, whatever the label; no draft, no offer and no invitation.
        return finish(_PAUSE_TEXT, plan, fallback="ambiguous_reply")
    req._price_invite = price_invite and plan.action == "answer"
    req._act = act
    req._qualification_profile = {
        "confirmed": p.confirmed, "missing": p.missing, "unresolved": p.unresolved,
        "asked": p.asked, "declined": p.declined, "focus": p.focus, "fit": p.fit,
    }
    canonical = canonical_from_mapping(req.grounded_facts.model_dump())
    # Annex A: the question and the sources, not the drafts, prove a missing duration.
    duration_question = req.knowledge is not None and bool(
        _COURSE_DURATION.fullmatch(_flat(req.message).rstrip("?.! ")))
    missing_duration = duration_question and not _possible_duration(req)
    vetoes = 0
    # A real pending or source conflict, or a drafted text the reviewer vetoed, in any attempt:
    # no catalog-only fallback (a rejected draft stays a hold).
    spoiled = real_spoil = False
    # The customer only declared something: asked nothing, so nothing is left unanswered if a step is
    # carried by the engine's own sentence.
    asks_nothing = (proposal is not None and (kind == "discovery" or act is not None)
                    and "?" not in req.message)
    quiet = asks_nothing and verify is not None
    # A hold that blocks nothing (no refusal, conflict or impediment): there is just nothing to ask or offer.
    natural_hold = plan.action == "hold" and not blocked and p.fit != "fail"
    for attempt in range(2):
        req._attempt = attempt + 1
        req._qualification_plan = plan
        gen = generate(req) if verify is not None else GeneratedTurn(response_text="")
        outcome = gen.get("outcome", Outcome.CONTINUE)
        if (outcome == Outcome.ESCALATE and gen.get("failed") and quiet
                and (plan.action in {"ask", "offer", "pause"} or natural_hold)):
            # A broken generation (error, invalid JSON) says nothing. Where the engine has its own sentence
            # the customer is not handed off for it: it is the same as an empty draft.
            outcome = Outcome.CONTINUE
            gen = GeneratedTurn({k: v for k, v in gen.items() if k != "failed"} | {
                "outcome": outcome, "response_text": ""})
        topic = notice_topic = gen.get("pending_topic")
        if topic and outcome != Outcome.ESCALATE and asks_nothing:
            # A general opening without a pointed question has nothing unsourced to record: a topic the
            # customer did not ask (or the greeting itself) must not turn the planned step into a hold.
            topic = None
            gen = GeneratedTurn({k: v for k, v in gen.items() if k != "pending_topic"})
        draft = gen["response_text"].strip()
        req._cited_items, conflict = _knowledge_refs(req, gen)
        if conflict:
            draft = ""
            gen = GeneratedTurn({**gen, "cited_item_ids": []})
            req._cited_items = []
            if asks_nothing and outcome != Outcome.ESCALATE:
                # No point was asked, so there is no answer to withhold: the text goes, the step stays.
                req._retry_reason, conflict = "unsupported", []
                if not attempt:
                    continue
            else:
                # A statement is not a topic: "sobre ela ama animais" would be the whole message echoed.
                notice_topic = topic or ("?" in req.message and req.message) or ""
                topic = topic or req.message
        if outcome == Outcome.ESCALATE:
            if last_bot is not None and bare_reply(last_bot) == bare_reply(_HANDOFF_TEXT):
                # #61: the handoff was requested in the last turn. The generator's escalate (with or without a
                # routing topic) would only repeat it: draft and topic are dropped and the turn goes on, so a
                # question gets the honest notice (I2/I6).
                outcome, draft, topic = Outcome.CONTINUE, "", None
                gen = GeneratedTurn({k: v for k, v in gen.items() if k != "pending_topic"} | {
                    "outcome": outcome, "cited_item_ids": []})
            elif topic and not (_ROUTING_RULE.search(_plain(req.playbook or ""))
                                and _routed_by_playbook(topic, req.playbook)):
                # Without any routing rule in the playbook, `routing_rule` would name a rule that does not exist.
                outcome, draft = Outcome.CONTINUE, ""
                gen = GeneratedTurn({**gen, "outcome": outcome, "cited_item_ids": []})
            else:
                return finish(_HANDOFF_TEXT, decide(q, p, outcome="escalate"),
                              Outcome.ESCALATE, gen, topic)
        spoiled = spoiled or bool(topic or conflict)
        real_spoil = real_spoil or bool(topic or conflict)
        if topic or conflict:
            outcome = Outcome.CONTINUE
            final_plan = decide(q, p, blocked=True)
        elif outcome == Outcome.CLOSE:
            final_plan = decide(q, p, outcome="close")
        else:
            final_plan = plan
        req._qualification_plan = final_plan
        if topic and duration_question and not conflict:
            # A partial draft never accompanies the notice; a source hint is no proof.
            if missing_duration:
                return finish(_DURATION_NOTICE, final_plan, topic=req.message.strip(), fallback="missing_duration")
            return finish(_QUALIFIED_HOLD, final_plan, fallback="duration_review")
        # The model supplies declarative text only, and the reviewer judges all of it. The catalog supplies the
        # single allowed solicitation, which claims nothing: reviewed along, it vetoed answers that had a source.
        draft = _without_forward_promise(_without_questions(draft), _V1_PROMISE)
        drafted = bool(draft)
        judged = draft
        if final_plan.action == "ask" and (drafted or not follow_up):
            # Without an answer, the question would talk over what the customer asked.
            draft = " ".join(filter(None, (draft, qualification_question(
                final_plan.target, p.confirmed.get("beneficiary"), req.playbook))))
        elif final_plan.action == "offer":
            # The invitation is judged along: celebrating the decision only makes sense next to it.
            judged = draft = " ".join(filter(None, (draft, _HANDOFF_INVITE)))
        if check_response(draft, canonical).decision == "block":
            return finish(_HANDOFF_TEXT, decide(q, p, outcome="escalate"), Outcome.ESCALATE, fallback="financial_gate")
        if topic:
            # No promise of contact: an unresolved question is not a handoff receipt.
            echoed = _notice_topic(notice_topic or "", req)
            notice = f"Não tenho informação confirmada sobre {echoed}." if echoed else _QUALIFIED_HOLD
            if not draft:
                return finish(notice, final_plan, Outcome.CONTINUE, gen, topic, fallback="pending_notice")
        if draft and len(draft) <= 4000 and verify is not None:
            review = verify(req, judged or draft)
            vetoes += review is not None and not review.supported
            spoiled = spoiled or (drafted and not (review is not None and review.supported))
            if review is not None and review.supported:
                return finish(" ".join(filter(None, (draft, notice if topic else ""))),
                              final_plan, outcome, gen, topic)
        req._retry_reason = "unsupported"
    if outcome == Outcome.CLOSE:
        # Discard the unreviewed text, never the closing: answer, no question.
        return finish(_no_safe_answer(req), decide(q, p, outcome="close"), Outcome.CLOSE, fallback="close_unreviewed")
    if vetoes == 2 and missing_duration and not req.knowledge:
        return finish(_DURATION_NOTICE, decide(q, p, blocked=True), topic=req.message.strip(),
                      fallback="missing_duration")
    # Every step with a sentence of the engine's own converges here when no draft is publishable (vetoed,
    # empty, over the limit, no review or a broken generation): the drafts never go out and the sentence
    # states nothing about the offer. A customer question left unanswered, a real pending or a conflict
    # never gets it: the honest notice below stays right.
    quiet = quiet and not real_spoil
    if req._price_invite and not real_spoil and verify is not None:
        # The accepted invitation: no approved draft, so the published price in a fixed text (same gate).
        text = _price_text(req)
        if text and check_response(text, canonical).decision != "block":
            return finish(text, plan, fallback="price_text")
    if plan.action == "ask" and not follow_up and verify is not None and (not spoiled or quiet):
        # No draft survived, but the plan is to ask: the catalog question states nothing about the offer.
        return finish(qualification_question(plan.target, p.confirmed.get("beneficiary"), req.playbook), plan,
                      fallback="engine_sentence")
    if plan.action == "offer" and quiet:
        return finish(_HANDOFF_INVITE, plan, fallback="engine_sentence")
    if (plan.action == "pause" or natural_hold or act) and quiet:
        # The customer asked nothing and no draft survived: a fixed courtesy, not "no safe information".
        return finish(_PAUSE_TEXT, plan, fallback="engine_sentence")
    return finish(_no_safe_answer(req), decide(q, p, blocked=True), fallback="no_publishable_draft")
