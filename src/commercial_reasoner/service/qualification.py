"""Progresso de qualificação extraído somente de declarações do cliente."""
from __future__ import annotations

import re
from typing import Literal

from .bant import _plain
from .contract import RapportT, ReasonRequest

Experience = Literal["beginner", "experienced"]
EXPERIENCE_KEY = "professional_experience"
GOAL_ASKED_KEY = "goal_question_asked"

_BEGINNER = re.compile(
    r"(?:(?:estou|to) )?comecando do zero(?: (?:na|nessa) area)?"
    r"|sou iniciante(?: na area)?|nao tenho experiencia(?: profissional| na area)?"
    r"|nunca trabalhei (?:na area|com animais)"
)
_EXPERIENCED = re.compile(
    r"(?:ja )?(?:trabalho (?:na area|com animais)"
    r"|tenho experiencia (?:profissional(?: na area)?|na area|trabalhando com animais))"
    r"(?: ha (?:\d+|um|dois|tres|quatro|cinco|seis|sete|oito|nove|dez) (?:mes(?:es)?|anos?))?"
)
_EXPERIENCE_QUESTION = re.compile(
    r"^(?:ou )?(?:voce )?(?:(?:(?:esta|ta) )?comec\w* do zero"
    r"|(?:ja )?(?:tem|teve|possui) (?:alguma )?experiencia"
    r"|ja (?:trabalha|trabalhou|atua|atuou) (?:com|na|nessa)"
    r"|(?:e|se considera) iniciante)\b"
)
_DIRECT_GOAL_QUESTION = re.compile(
    r"^(?:qual (?:e |seria )?(?:o |a )?(?:seu |sua )?(?:objetivo|motivacao|proposito|finalidade)"
    r"|(?:seu objetivo|sua motivacao) (?:e|seria)"
    r"|o que (?:te|voce|essa pessoa|quem vai estudar) (?:trouxe|busca|interessa mais|motiva)"
    r"|o que (?:te|voce) (?:motivou|levou) (?:a |para )"
    r"|o objetivo (?:principal|dessa pessoa|de quem vai estudar) e"
    r"|por que (?:voce )?(?:quer|deseja|pretende|decidiu|resolveu|escolheu|se interessou|esta interessad[oa])"
    r"|(?:para|pra) que (?:voce )?(?:quer|pretende|vai usar))\b"
)
_GOAL_QUESTION_START = re.compile(
    r"^(?:(?:voce )?(?:ja )?(?:quer|prefere|pretende|pensa em|gostaria de)|como (?:voce )?quer usar)\b"
)
_OFFER_INFORMATION_QUESTION = re.compile(
    r"^(?:voce )?(?:ja )?(?:quer|prefere|pretende|gostaria de) "
    r"(?:saber|entender) (?:mais |melhor )?"
    r"(?:sobre|como|quando|quanto|qual|onde|os horarios|o valor|o preco)\b"
)
_GOAL_TOPIC = re.compile(
    r"\b(?:conhecer|explorar|entender) (?:a|essa) (?:area|profissao|carreira)\b"
    r"|\b(?:por lazer|por diversao|por hobby|(?:prestar|oferecer) (?:um )?servicos?)\b"
    r"|\b(?:trabalhar|atuar|buscar (?:trabalho|emprego)) (?:na|nessa) area\b"
)
_DECLARED_GOAL = re.compile(
    r"(?:(?:eu )?quero |estou )(?:conhecer|conhecendo) (?:a|essa) (?:area|profissao|carreira)"
    r"|(?:eu )?quero (?:trabalhar|atuar|buscar (?:trabalho|emprego)) (?:na|nessa) area"
    r"|(?:eu )?quero (?:trabalhar|atuar) (?:em|numa?|com) [a-z ]{3,40}"
    r"|(?:eu )?quero [\w ]{1,60} por (?:lazer|diversao|hobby)"
)
# Testada antes da divisão em " e ", que partiria o "é" normalizado.
_GOAL_CONFIRMATION = re.compile(r"(?:esse|este|isso) e (?:o )?meu objetivo")
_QUESTION_INVITATION = re.compile(r"\bme (?:conta|diz|conte|diga) (?=se |qual |o que )")
_SENTENCE_BREAK = re.compile(r"(?<=[.!?])\s+|\n+")
_CONFIRMATION_TAG = re.compile(r",\s*(?:certo|correto|confere|ne|nao e|ou nao)\s*\?$")


_ENROLLMENT_REQUEST = re.compile(
    r"(?:(?:oi|ola|sim|entao)[,.!]* )?(?:eu )?(?:ja )?(?:quero|gostaria de|vou|queria|pode)(?: ja)? "
    r"(?:me (?:matricular|inscrever)"
    r"|(?:matricular|inscrever) (?:(?:a )?minha|(?:o )?meu) [a-z]+"
    r"|fazer (?:a|minha|a minha) (?:matricula|inscricao)"
    r"|(?:garantir|reservar) (?:a |uma |minha |a minha )?vaga)"
    r"(?: no curso| nesse curso| neste curso)?(?: agora| hoje| ja| logo)?(?:,? por favor)?"
    r"(?:[.!]+ (?:como faco|como devo proceder))?[.!?]*"
    r"|como (?:faco (?:para|pra)|posso) me (?:matricular|inscrever)[.!?]*"
)


_HUMAN_REQUEST = re.compile(
    r"\b(?:falar|conversar|atendimento|atender)\b[^.?!]{0,20}\b(?:com|por) "
    r"(?:uma? |o |a )?(?:pessoa|humano|atendente|alguem|consultora?|secretaria|equipe|vendedora?)\b"
    r"|\batendente humano\b|\bpessoa de verdade\b"
    # "quero um atendente", "me passa pra uma pessoa"; "quero um atendente de clinica" e a profissao.
    r"|\b(?:quero|preciso de|gostaria de) (?:uma? )?(?:atendente|humano|consultora?|vendedora?)\b(?! (?:d[eao]|n[ao]|em|veterin))"
    r"|\bme (?:passa|passe|passar|transfere|transfira|transferir|encaminha|encaminhe|encaminhar) (?:para|pra|pro) "
    r"(?:uma? |o |a )?(?:atendente|humano|pessoa|alguem|consultora?|vendedora?|secretaria|equipe)\b"
)


_NEGATION = re.compile(r"\b(?:nao|sem|nem|nunca|jamais)\b")


def requests_human(message: str) -> bool:
    """Pedido explícito de atendimento humano; negado na mesma oração não conta."""
    text = _plain(message)
    # ponytail: negação só na mesma oração; ampliar se surgir um caso real de dupla negação.
    return any(not _NEGATION.search(re.split(r"[.?!,;]", text[:m.start()])[-1])
               for m in _HUMAN_REQUEST.finditer(text))


def requests_enrollment(message: str) -> bool:
    """Reconhece pedidos explícitos sem confundir pesquisa, citação ou negação."""
    return _ENROLLMENT_REQUEST.fullmatch(" ".join(_plain(message).split())) is not None


def experience_in(rapport: RapportT) -> Experience | None:
    value = rapport.get(EXPERIENCE_KEY) if isinstance(rapport, dict) else None
    return value if value in ("beginner", "experienced") else None


def stated_experience(message: str) -> Experience | None:
    found: set[Experience] = set()
    for part in _SENTENCE_BREAK.split(message.strip()):
        text = " ".join(_plain(part).rstrip(".!").split())
        text = text.removeprefix("na verdade, ").removeprefix("eu ")
        if _BEGINNER.fullmatch(text):
            found.add("beginner")
        elif _EXPERIENCED.fullmatch(text):
            found.add("experienced")
    return found.pop() if len(found) == 1 else None


def goal_asked_in(rapport: RapportT) -> bool:
    return isinstance(rapport, dict) and rapport.get(GOAL_ASKED_KEY) is True


def with_qualification(rapport: RapportT, experience: Experience | None, goal_asked: bool) -> RapportT:
    if not isinstance(rapport, dict) and experience is None and not goal_asked:
        return rapport

    fields = dict(rapport) if isinstance(rapport, dict) else {}
    fields.pop(EXPERIENCE_KEY, None)
    fields.pop(GOAL_ASKED_KEY, None)
    if isinstance(rapport, (int, float)):
        fields["score"] = rapport

    progress = {}
    if experience is not None:
        progress[EXPERIENCE_KEY] = experience
    if goal_asked:
        progress[GOAL_ASKED_KEY] = True
    fields.update(progress)

    if len(fields) <= 64:
        try:
            return ReasonRequest.rapport_is_bounded_json(fields)
        except ValueError:
            pass
    # Preserva o progresso se a telemetria antiga exceder o limite.
    return progress


def asks_known_experience(reply: str) -> bool:
    for sentence in _SENTENCE_BREAK.split(reply.strip()):
        if not sentence.endswith("?"):
            continue
        question = _CONFIRMATION_TAG.sub("?", _plain(sentence))
        if _EXPERIENCE_QUESTION.match(re.split(r"[:,]", question)[-1].strip()):
            return True
    return False


# Só predicados de preferência: "qual é a sua dúvida sobre a turma?" não pergunta preferência.
_SCHEDULE_ASK = re.compile(
    r"\b(?:prefer\w*|prefira|encaixa\w*|consegue|combina\w*|gostaria|escolhe\w*)\b"
    r"|\bmelhor (?:para|pra) (?:voce|vc|sua rotina)\b"
)
_SCHEDULE_WORD = re.compile(
    r"\b(?:noites?|manhas?|tardes?|sabados?|quartas?(?:-feiras?)?|dias?|horarios?|turnos?|periodos?|turmas?)\b"
)


_HOUR_DETAIL = re.compile(r"\d|\bhorarios?\b")
_DAY_PERIOD = re.compile(r"\b(?:dias?|noites?|manhas?|tardes?|sabados?|domingos?|segundas?|tercas?|quartas?|quintas?|sextas?)\b")


def mentions_schedule(message: str) -> bool:
    """Sinal de assunto para o prompt. Não comprova horário, preferência ou escolha."""
    text = _plain(message)
    return bool(_SCHEDULE_WORD.search(text) or _DAY_PERIOD.search(text)
                or re.search(r"\b(?:escala|disponibilidade|agenda)\b", text))


def _asks_schedule(sentence: str, known_hours: bool = True) -> bool:
    question = _plain(sentence)
    if not known_hours and _HOUR_DETAIL.search(question) and not _DAY_PERIOD.search(question):
        return False  # só refina um horário que o cliente ainda não declarou
    return sentence.endswith("?") and bool(_SCHEDULE_ASK.search(question) and _SCHEDULE_WORD.search(question))


def asks_schedule_preference(reply: str, known_hours: bool = True) -> bool:
    """Pergunta sobre dia, horário ou turma preferidos (não sobre outro assunto).

    Com known_hours falso, uma pergunta sobre horário ("9h ou 14h?") não conta:
    a preferência guardada só cobre dia ou período.
    """
    return any(_asks_schedule(s, known_hours) for s in _SENTENCE_BREAK.split(reply.strip()))


def without_schedule_question(reply: str, known_hours: bool = True) -> str:
    """Tira as perguntas de preferência de horário, mantendo o resto da fala."""
    return " ".join(s for s in _SENTENCE_BREAK.split(reply.strip()) if s and not _asks_schedule(s, known_hours))


def asks_goal_question(reply: str) -> bool:
    """Reconhece perguntas de objetivo sem confundir uma menção com o pedido."""
    for sentence in _SENTENCE_BREAK.split(reply.strip()):
        text = _plain(sentence)
        marked_question, marker, _ = text.partition("?")
        if marker:
            text = marked_question
        elif not _QUESTION_INVITATION.search(text):
            continue
        for clause in re.split(r"[,;:]\s*", text):
            invitation = _QUESTION_INVITATION.search(clause)
            question = clause.strip()
            if invitation:
                question = clause[invitation.end():].strip().removeprefix("se ")
            if _DIRECT_GOAL_QUESTION.match(question):
                return True
            if _GOAL_QUESTION_START.match(question) and _GOAL_TOPIC.search(question):
                if not _OFFER_INFORMATION_QUESTION.match(question):
                    return True
    return False


def has_declared_goal(message: str) -> bool:
    """Usa uma declaração direta no turno atual para evitar uma nova pergunta."""
    for sentence in _SENTENCE_BREAK.split(message.strip()):
        text = _plain(sentence).rstrip(".!?")
        # Afirmação inteira entre vírgulas: "não sei se esse é meu objetivo" não conta.
        if not sentence.endswith("?") and any(
            _GOAL_CONFIRMATION.fullmatch(part.strip()) for part in text.split(",")
        ):
            return True
        clauses = re.split(r",\s*| e ", text)
        if sentence.endswith("?"):
            clauses = clauses[:-1]
        if any(_DECLARED_GOAL.fullmatch(part.strip()) for part in clauses):
            return True
    return False
