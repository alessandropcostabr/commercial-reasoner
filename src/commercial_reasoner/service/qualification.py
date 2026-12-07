"""Progresso de qualificação extraído somente de declarações do cliente."""
from __future__ import annotations

import re
from typing import Literal

from .bant import _plain
from .contract import RapportT, ReasonRequest

Experience = Literal["beginner", "experienced"]
EXPERIENCE_KEY = "professional_experience"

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


def with_experience(rapport: RapportT, experience: Experience) -> RapportT:
    fields = dict(rapport) if isinstance(rapport, dict) else {}
    if isinstance(rapport, (int, float)):
        fields["score"] = rapport
    fields[EXPERIENCE_KEY] = experience
    if len(fields) <= 64:
        try:
            return ReasonRequest.rapport_is_bounded_json(fields)
        except ValueError:
            pass
    # A experiência confirmada continua disponível mesmo se a telemetria antiga
    # já ocupava todo o limite de transporte.
    return {EXPERIENCE_KEY: experience}


def asks_known_experience(reply: str) -> bool:
    for sentence in _SENTENCE_BREAK.split(reply.strip()):
        if not sentence.endswith("?"):
            continue
        question = _CONFIRMATION_TAG.sub("?", _plain(sentence))
        if _EXPERIENCE_QUESTION.match(re.split(r"[:,]", question)[-1].strip()):
            return True
    return False
