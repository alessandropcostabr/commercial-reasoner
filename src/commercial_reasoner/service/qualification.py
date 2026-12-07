"""Progresso de qualificação extraído somente de declarações do cliente."""
from __future__ import annotations

import re
from typing import Literal

from .bant import _plain
from .contract import RapportT, ReasonRequest

Experience = Literal["beginner", "experienced"]
EXPERIENCE_KEY = "professional_experience"
FOLLOWUP_KEY = "qualification_followup_used"

_BEGINNER = re.compile(
    r"(?:eu )?(?:(?:(?:estou|to) )?comecando do zero(?: (?:na|nessa) area)?"
    r"|sou iniciante(?: na area)?|nao tenho experiencia(?: profissional| na area)?"
    r"|nunca trabalhei (?:na area|com animais))"
)
_EXPERIENCED = re.compile(
    r"(?:eu )?(?:ja )?(?:trabalho (?:na area|com animais)"
    r"|tenho experiencia (?:profissional(?: na area)?|na area|trabalhando com animais))"
)
_EXPERIENCE_QUESTION = re.compile(
    r"\b(?:comec\w* do zero|experiencia (?:profissional|na area|trabalhando)"
    r"|ja (?:trabalha(?: com| na)|atua(?: com| na)|tem (?:alguma )?experiencia)"
    r"|(?:tem|teve) (?:alguma )?experiencia|(?:e|se considera) iniciante)\b"
)
_NEXT_QUESTION = "Você prefere entender como funciona ou conversar sobre o próximo passo?"


def experience_in(rapport: RapportT) -> Experience | None:
    value = rapport.get(EXPERIENCE_KEY) if isinstance(rapport, dict) else None
    return value if value in ("beginner", "experienced") else None


def stated_experience(message: str) -> Experience | None:
    text = " ".join(_plain(message).strip().rstrip(".!").split())
    if _BEGINNER.fullmatch(text):
        return "beginner"
    if _EXPERIENCED.fullmatch(text):
        return "experienced"
    return None


def with_experience(rapport: RapportT, experience: Experience, followup_used: bool) -> RapportT:
    fields = dict(rapport) if isinstance(rapport, dict) else {}
    if isinstance(rapport, (int, float)):
        fields["score"] = rapport
    fields[EXPERIENCE_KEY] = experience
    if followup_used:
        fields[FOLLOWUP_KEY] = True
    else:
        fields.pop(FOLLOWUP_KEY, None)
    if len(fields) <= 64:
        try:
            return ReasonRequest.rapport_is_bounded_json(fields)
        except ValueError:
            pass
    # A experiência confirmada continua disponível mesmo se a telemetria antiga
    # já ocupava todo o limite de transporte.
    return {key: fields[key] for key in (EXPERIENCE_KEY, FOLLOWUP_KEY) if key in fields}


def advance_past_experience_question(reply: str, followup_used: bool) -> tuple[str | None, bool]:
    parts = re.split(r"(?<=[.!?])\s+|\n+", reply.strip())
    kept = [
        part for part in parts
        if not (part.endswith("?") and _EXPERIENCE_QUESTION.search(_plain(part)))
    ]
    if len(kept) == len(parts):
        return reply, followup_used
    if not any(part.endswith("?") for part in kept):
        if followup_used:
            return None, True
        kept.append(_NEXT_QUESTION)
        followup_used = True
    return " ".join(kept), followup_used
