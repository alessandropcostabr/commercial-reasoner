"""BANT deterministico extraido somente das falas do cliente."""
from __future__ import annotations

import re
import unicodedata


def _plain(text: str) -> str:
    return "".join(
        c for c in unicodedata.normalize("NFD", text.lower()) if unicodedata.category(c) != "Mn"
    )


def _score(text: str, strong: str, weak: str) -> int:
    if re.search(strong, text):
        return 10
    if re.search(weak, text):
        return 5
    return 0


def score_bant(*messages: str) -> dict[str, int]:
    """Retorna sinais 0/5/10 de BANT, sem inferir fatos fora da fala do lead."""
    text = _plain(" ".join(messages))
    return {
        "budget": _score(
            text,
            r"r\$|\b(?:orcamento|investimento|preco|valor)\b",
            r"\b(?:caro|barato|cabe no bolso)\b",
        ),
        "authority": _score(
            text,
            r"\b(?:eu decido|posso aprovar|sou (?:o |a )?responsavel)\b",
            r"\b(?:marido|esposa|socio|socia|consultar|falar com)\b",
        ),
        "need": _score(
            text,
            r"\b(?:preciso|quero|busco|tenho interesse)\b",
            r"\b(?:pensando|pesquisando|avaliando)\b",
        ),
        "timeline": _score(
            text,
            r"\b(?:hoje|amanha|urgente|\d+\s*(?:dia|dias|semana|semanas|mes|meses))\b",
            r"\b(?:em breve|depois|mais pra frente)\b",
        ),
    }
