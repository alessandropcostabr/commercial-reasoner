import math
import re
from dataclasses import dataclass
from typing import Optional

from .types import AuditRecord, CanonicalFacts, Fact, PricePoint

# O numero INTEIRO, com todos os separadores e o multiplicador ("2,5 mil"). Casar so um
# pedaco valido liberaria "R$ 100,5" ou "R$ 100 mil" como 100; a forma e julgada depois,
# em `parse_number`.
_NUMBER = r"(?<!\d)(?<!\d[.,])\d+(?:[.,]\d+)*(?:[\s*_]*(?:mil|k|milh[aã]o|milh[oõ]es)\b)?"
# Tolera a marcacao que o modelo poe entre o simbolo e o valor ("R$ **100**", "R$: 100"),
# so na mesma linha: em "R$:\n1 - ..." o 1 e o marcador da lista.
_MONEY = rf"R\$(?:\s*|(?:[^\S\n]|[*_:])*)({_NUMBER})"

# Numero ancorado em marcador de valor (R$ ou %) - usado na fala do AGENTE.
_NUMBER_RE = re.compile(rf"{_MONEY}|({_NUMBER})[\s*_]*%", re.IGNORECASE)

# Qualquer numero, com ou sem marcador - usado so na fala do CLIENTE, onde nenhum
# numero pode escapar da checagem anti-injecao (achado C-3).
_ANY_NUMBER_RE = re.compile(_NUMBER, re.IGNORECASE)

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")

_CENTS = 2  # dinheiro pt-BR: 2 casas. round evita erro binario de float (achado CodeRabbit).


def _money_eq(a: float, b: float) -> bool:
    return round(a, _CENTS) == round(b, _CENTS)


def split_sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENTENCE_SPLIT_RE.split(text) if s.strip()]


_MODALITY_KEYWORDS: dict[str, tuple[str, ...]] = {
    "upfront": ("a vista", "à vista", "pix"),
    "card_installment": ("cartao", "cartão"),
    "installment_plan_total": ("boleto parcelado", "parcelado"),
}


def parse_number(raw: str) -> float:
    """Valor em pt-BR ("1.200,50") ou com ponto decimal ("100.50").

    Forma ambigua ("1.200.00", "1,200.00") ou com multiplicador vira NaN, que nao e igual
    a nenhum valor canonico: o gate bloqueia em vez de adivinhar. "1 mil" nao e convertido
    porque o resto pode vir depois ("1 mil e duzentos").
    """
    if re.search(r"mil|k", raw, re.IGNORECASE):
        return math.nan
    digits = re.sub(r"[^\d.,]", "", raw)
    if re.fullmatch(r"(?:\d+|\d{1,3}(?:\.\d{3})+)(?:,\d+)?", digits):
        digits = digits.replace(".", "").replace(",", ".")
    elif not re.fullmatch(r"\d+\.\d+", digits):
        return math.nan
    return float(digits)


def extract_numbers(text: str) -> list[float]:
    numbers = []
    for match in _NUMBER_RE.finditer(text):
        raw = match.group(1) or match.group(2)
        if raw:
            numbers.append(parse_number(raw))
    return numbers


def extract_all_numbers(text: str) -> list[float]:
    return [parse_number(m.group(0)) for m in _ANY_NUMBER_RE.finditer(text)]


def find_modality_hint(sentence: str) -> Optional[str]:
    lowered = sentence.lower()
    for modality, keywords in _MODALITY_KEYWORDS.items():
        if any(keyword in lowered for keyword in keywords):
            return modality
    return None


def is_within_canonical(value: float, canonical_facts: CanonicalFacts) -> bool:
    all_values = {p.value for p in canonical_facts.prices} | set(canonical_facts.other_numbers)
    return value in all_values


def find_structured_match(
    value: float, modality_hint: Optional[str], canonical_facts: CanonicalFacts
) -> Optional[PricePoint]:
    if modality_hint is None:
        return None
    for price in canonical_facts.prices:
        if price.modality == modality_hint and price.value == value:
            return price
    return None


def classify_client_number(value: float, canonical_facts: CanonicalFacts) -> Optional[PricePoint]:
    for price in canonical_facts.prices:
        if price.value == value:
            return price
    return None


# --- Verificacao aritmetica de parcelamento (design gate §4) -----------------
# SEM novos campos no schema: o canonical ja modela o plano em modalidades irmas
# (convencao da fixture) - `<familia>_installment` (valor da parcela),
# `<familia>_total` (total), `installment_plan_downpayment` (entrada). A contagem
# de parcelas sai DERIVADA: (total - entrada) / valor da parcela.

# Modalidades cujo PricePoint.value e o VALOR DA PARCELA.
_INSTALLMENT_VALUE_MODALITIES = ("card_installment", "installment_plan_installment")

# familia -> (modalidade do total, modalidade da entrada | None).
_PLAN_FAMILY: dict[str, tuple[str, Optional[str]]] = {
    "card": ("card_total", None),
    "installment_plan": ("installment_plan_total", "installment_plan_downpayment"),
}

# Discriminador de FAMILIA: so cartao/boleto. "parcelad" e generico ("cartao
# parcelado" tb existe), entao nao discrimina familia - se fosse alias, "cartao
# parcelado" acusaria 2 familias e cairia em falha-fechada indevida.
_FAMILY_ALIASES: dict[str, tuple[str, ...]] = {
    "card": ("cartao", "cartão"),
    "installment_plan": ("boleto",),
}

# "12x de R$ 100", "12 parcelas de R$ 100", "12 vezes de R$ 100", e variantes com
# conectores: "20 parcelas no valor de R$ 100", "20 vezes por R$ 100" (achados
# Codex: a contagem aparece sem "x" e com conectivos). Os conectores sao um
# WHITELIST de palavras (nao texto livre) p/ nao emparelhar a contagem com um R$
# de outra parte da frase. Palavra de modalidade entre a conta e o R$ nao e
# coberta - ceiling documentado.
_PLAN_RE = re.compile(
    rf"(?<!\d)(\d+)\s*(?:x|vezes?|parcelas?)\b(?:\s+(?:de|por|a|no|valor|em)){{0,4}}\s*{_MONEY}",
    re.IGNORECASE,
)
# "12x sem juros de R$ 100". So `de` liga a parcela: em "sem juros no valor de R$ 1.200" o
# valor e o total.
_QUALIFIED_PLAN_RE = re.compile(
    rf"(?<!\d)(\d+)\s*(?:x|vezes?|parcelas?)(?:\s+(?:sem|juros|iguais|fixas|mensais|e)){{1,6}}\s+de\s+{_MONEY}",
    re.IGNORECASE,
)
# "entrada de R$ X", "a entrada é de R$ X" e "R$ X de entrada".
_ENTRADA_RE = re.compile(
    rf"entrada\s*(?:(?:é|fica|será)\s+)?(?:(?:de|em)\s+)?{_MONEY}|{_MONEY}\s+de\s+entrada", re.IGNORECASE)
# Total AFIRMADO de um plano: "total de R$ 1.200". Consumido por CONTEXTO (a
# palavra "total") + valor batendo o total canonico - nunca por valor solto,
# senao "a vista fica R$ 1.200" (outra modalidade) seria liberado (achado Codex).
_TOTAL_RE = re.compile(rf"total(?:izando)?\s*(?:de\s+)?{_MONEY}", re.IGNORECASE)


def _family_of(modality: str) -> Optional[str]:
    if modality.startswith("card"):
        return "card"
    if modality.startswith("installment_plan"):
        return "installment_plan"
    return None


def _family_hint(sentence: str) -> Optional[str]:
    lowered = sentence.lower()
    for family, aliases in _FAMILY_ALIASES.items():
        if any(a in lowered for a in aliases):
            return family
    return None


@dataclass(frozen=True)
class InstallmentExpr:
    count: int
    value: float  # valor da parcela afirmado
    span: tuple[int, int]  # trecho "12x de R$ 100" na frase (consumo por posicao)
    down: Optional[float]  # entrada afirmada (None = nao mencionada)
    down_span: Optional[tuple[int, int]]


@dataclass(frozen=True)
class PlanVerdict:
    confers: bool
    family_total: Optional[float]  # total da familia (p/ consumir um total afirmado)


def _span_distance(a: tuple[int, int], b: tuple[int, int]) -> int:
    if a[1] <= b[0]:
        return b[0] - a[1]
    if b[1] <= a[0]:
        return a[0] - b[1]
    return 0


def find_installment_exprs(sentence: str) -> list[InstallmentExpr]:
    """Planos de parcelamento afirmados na frase (conta x valor da parcela).

    Cada entrada e associada ao plano MAIS PROXIMO por span (achado CodeRabbit):
    numa frase com dois planos e duas entradas, a 1ª entrada nao pode vazar pro
    2º plano. Uma entrada -> um plano; plano sem entrada proxima fica com down=None.
    """
    # O family-hint (cartao/boleto) e por-FRASE, entao uma frase multi-familia/
    # multi-plano NAO da pra vincular com seguranca aqui - e falso-ALLOW, nao
    # falso-block (ex.: boleto 12x100 conferido como cartao). Por isso o GATE
    # (check_response) FALHA FECHADA quando ha ambiguidade (families_mentioned>1
    # ou 2+ planos/entradas/totais); esta funcao so parseia.
    plans = list(_PLAN_RE.finditer(sentence))
    if not plans:
        return []
    assigned: dict[int, tuple[float, tuple[int, int]]] = {}
    for em in _ENTRADA_RE.finditer(sentence):
        espan = em.span()
        # A entrada SEGUE o seu plano ("Nx ... com entrada de R$ E"): associa ao
        # plano precedente mais proximo; sem precedente, ao mais proximo por span.
        preceding = [i for i, p in enumerate(plans) if p.span()[1] <= espan[0]]
        if preceding:
            nearest = max(preceding, key=lambda i: plans[i].span()[1])
        else:
            nearest = min(range(len(plans)), key=lambda i: _span_distance(plans[i].span(), espan))
        assigned[nearest] = (parse_number(em.group(1) or em.group(2)), espan)
    exprs = []
    for i, m in enumerate(plans):
        down_pair = assigned.get(i)
        exprs.append(
            InstallmentExpr(
                count=int(m.group(1)),
                value=parse_number(m.group(2)),
                span=m.span(),
                down=down_pair[0] if down_pair else None,
                down_span=down_pair[1] if down_pair else None,
            )
        )
    return exprs


def find_qualified_installment_exprs(sentence: str) -> list[InstallmentExpr]:
    """Planos com qualificador ("12x sem juros de R$ X"), so para conferir a contagem."""
    return [
        InstallmentExpr(int(m.group(1)), parse_number(m.group(2)), m.span(), None, None)
        for m in _QUALIFIED_PLAN_RE.finditer(sentence)
    ]


def find_total_exprs(sentence: str) -> list[tuple[float, tuple[int, int]]]:
    """Totais AFIRMADOS ("total de R$ T") na frase, com valor e span."""
    return [(parse_number(m.group(1)), m.span()) for m in _TOTAL_RE.finditer(sentence)]


def find_entrada_exprs(sentence: str) -> list[tuple[float, tuple[int, int]]]:
    """Entradas AFIRMADAS ("entrada de R$ E") na frase, com valor e span."""
    return [(parse_number(m.group(1) or m.group(2)), m.span()) for m in _ENTRADA_RE.finditer(sentence)]


def families_mentioned(sentence: str) -> set[str]:
    """Familias de plano citadas na frase (cartao/boleto). >1 => a ligacao
    familia<->expressao e ambigua e o gate falha fechado (nao arrisca bind errado)."""
    lowered = sentence.lower()
    return {fam for fam, aliases in _FAMILY_ALIASES.items() if any(a in lowered for a in aliases)}


def check_installment_plan(
    expr: InstallmentExpr, sentence: str, canonical_facts: CanonicalFacts
) -> PlanVerdict:
    """Confere o plano afirmado contra as modalidades irmas do canonical.

    Acha a modalidade de parcela cujo value == expr.value (respeitando a familia
    se o texto disser cartao/boleto). Se a familia tem TOTAL, deriva a contagem
    ((total - entrada) / parcela) e exige expr.count == derivada + aritmetica
    consistente. Sem total (canonical legado do Item 1), a contagem NAO e exigida.
    Entrada afirmada tem que casar a da familia.
    """
    fam_hint = _family_hint(sentence)
    by_mod = {p.modality: p.value for p in canonical_facts.prices}

    family: Optional[str] = None
    per_value: Optional[float] = None
    for p in canonical_facts.prices:
        if p.modality not in _INSTALLMENT_VALUE_MODALITIES:
            continue
        if not _money_eq(p.value, expr.value):
            continue
        fam = _family_of(p.modality)
        if fam_hint is not None and fam != fam_hint:
            continue
        family, per_value = fam, p.value
        break
    if family is None or per_value is None:
        return PlanVerdict(False, None)

    total_mod, down_mod = _PLAN_FAMILY[family]
    total = by_mod.get(total_mod)
    down = by_mod.get(down_mod) if down_mod is not None else 0.0
    if down is None:
        down = 0.0

    if expr.down is not None and not _money_eq(expr.down, down):
        return PlanVerdict(False, None)

    if total is not None:
        billed = total - down
        if per_value <= 0:
            return PlanVerdict(False, None)
        derived = round(billed / per_value)
        if derived != expr.count or not _money_eq(derived * per_value, billed):
            return PlanVerdict(False, None)

    return PlanVerdict(True, total)


def check_quote(
    agent_response: str, canonical_facts: CanonicalFacts
) -> tuple[list[Fact], list[AuditRecord]]:
    facts: list[Fact] = []
    audit: list[AuditRecord] = []
    counter = 0

    for sentence in split_sentences(agent_response):
        numbers = extract_numbers(sentence)
        if not numbers:
            continue

        modality_hint = find_modality_hint(sentence)
        for value in numbers:
            structured = find_structured_match(value, modality_hint, canonical_facts)
            if structured is not None:
                counter += 1
                facts.append(
                    Fact(
                        id=f"quote-{counter}",
                        category="quote",
                        source="agent",
                        text=f"{structured.description} ({structured.modality}): {value}",
                        verified=True,
                        confidence="high",
                        value=value,
                    )
                )
            elif is_within_canonical(value, canonical_facts):
                audit.append(
                    AuditRecord(
                        category="quote",
                        source="agent",
                        text=sentence,
                        reason="no_structured_match",
                        raw_text=sentence,
                    )
                )
            else:
                audit.append(
                    AuditRecord(
                        category="quote",
                        source="agent",
                        text=sentence,
                        reason="unknown_number",
                        raw_text=sentence,
                    )
                )

    return facts, audit
