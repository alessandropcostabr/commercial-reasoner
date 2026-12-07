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
_GOAL_QUESTION = re.compile(
    r"\b(?:qual (?:e )?(?:o )?seu objetivo|o que (?:te|voce) (?:trouxe|busca|interessa mais))\b"
    r"|\b(?:conhecer|explorar|entender) (?:a|essa) (?:area|profissao|carreira)\b"
    r"|\b(?:por lazer|por diversao|por hobby|(?:prestar|oferecer) (?:um )?servicos?)\b"
    r"|\b(?:trabalhar|buscar (?:trabalho|emprego)) (?:na|nessa) area\b"
)
_DECLARED_GOAL = re.compile(
    r"(?:(?:eu )?quero |estou )(?:conhecer|conhecendo) (?:a|essa) (?:area|profissao|carreira)"
    r"|(?:eu )?quero (?:trabalhar|buscar (?:trabalho|emprego)) (?:na|nessa) area"
    r"|(?:eu )?quero [\w ]{1,60} por (?:lazer|diversao|hobby)"
)
_QUESTION_INVITATION = re.compile(r"\bme (?:conta|diz|conte|diga) (?:se|qual|o que)\b")
_SENTENCE_BREAK = re.compile(r"(?<=[.!?])\s+|\n+")
_CONFIRMATION_TAG = re.compile(r",\s*(?:certo|correto|confere|ne|nao e|ou nao)\s*\?$")


_ENROLLMENT_REQUEST = re.compile(
    r"(?:eu )?(?:quero|gostaria de) (?:me (?:matricular|inscrever)"
    r"|fazer (?:a|minha) (?:matricula|inscricao))"
    r"(?:[.!]+ (?:como faco|como devo proceder))?[.!?]*"
    r"|como (?:faco (?:para|pra)|posso) me (?:matricular|inscrever)[.!?]*"
)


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


def asks_goal_question(reply: str) -> bool:
    """Reconhece formulações frequentes mesmo se a avaliação omitir o tópico."""
    for sentence in _SENTENCE_BREAK.split(reply.strip()):
        text = _plain(sentence)
        if _GOAL_QUESTION.search(text) and (sentence.endswith("?") or _QUESTION_INVITATION.search(text)):
            return True
    return False


def has_declared_goal(message: str) -> bool:
    """Usa uma declaração direta no turno atual para evitar uma nova pergunta."""
    for sentence in _SENTENCE_BREAK.split(message.strip()):
        if sentence.endswith("?"):
            continue
        text = _plain(sentence).rstrip(".!")
        for part in re.split(r", | e ", text):
            if _DECLARED_GOAL.fullmatch(part):
                return True
    return False
