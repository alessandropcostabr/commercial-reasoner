"""Evidência de escolha e de retratação na mensagem atual do cliente."""
from __future__ import annotations

import re

from .bant import _plain
from .contract import CommercialFact, ReasonRequest

# Aceite é diferente de disponibilidade. O extrator propõe a turma, mas uma
# substring como "a de sábado" também cabe em "tem vaga na de sábado?".
_DAY = r"(?:segunda|terca|quarta|quinta|sexta|sabado|domingo)"
_CLOCK = r"\d{1,2}(?:h\d{0,2}|:\d{2})"
_TIME = rf"(?:manha|tarde|noite|{_CLOCK})"
_CODE = r"[a-z]{1,4}-\d{1,4}"
_RANGE = rf"{_CLOCK} (?:ate (?:as )?|as ){_CLOCK}"
_SLOT = rf"(?:{_RANGE}|(?:{_DAY}(?: (?:de |a |as )?{_TIME})?|{_TIME}|{_CODE})(?:,? das {_RANGE})?)"
_LABEL = rf"(?:a |as |na |no |aos? )?(?:turma )?(?:de |da |do |das |dos )?({_SLOT})"
_PICK = re.compile(
    r"(?:(?:sim|agora|entao|na verdade),? )?(?:eu )?(?:ja )?"
    r"(?:escolho|escolhi|quero|vou (?:de|ficar com)|fico com|opto por|decidi pela|"
    r"pode ser|troco (?:para|pra)|mudei para|quero trocar (?:para|pra)) " + _LABEL + r"(?:,? por favor)?"
)
_REFERENCE = re.compile(r"(?:(?:sim|quero|escolho),? )?(?:essa|esta)(?: turma)?(?: mesm[ao])?")
_RETRACT = re.compile(
    r"(?:(?:calma|na verdade|desculpa|opa|nao),? )?(?:eu )?(?:ainda )?"
    r"(?:nao (?:escolhi|decidi|selecionei|confirmei) (?:nenhuma |uma |a |minha )?turma"
    r"|nao tenho (?:nenhuma )?turma (?:escolhida|definida)"
    r"|desfaco (?:a )?minha escolha de turma)(?: ainda)?"
)
_REJECT = re.compile(
    r"(?:(?:calma|na verdade|desculpa|opa|nao),? )?(?:eu )?(?:ainda )?"
    r"(?:nao (?:quero(?: mais)?|escolhi|escolho|confirmei)|desisti da) " + _LABEL
)
_ONLY_RESEARCH = re.compile(r"(?:eu )?(?:estou|to) (?:apenas|so) (?:pesquisando|avaliando)")
_STATUS = re.compile(r"(?:eu )?(?:ja )?escolhi (?:alguma turma\??|(?:uma|minha) turma\?)")
_OFFER_SLOT = re.compile(rf"\b{_SLOT}\b")
_COMPONENT = re.compile(rf"\b(?:{_DAY}|{_TIME}|{_CODE})\b")
_OFFER_DOUBT = re.compile(r"\b(?:nao|sem|indisponivel|lotad[ao]|cancelad[ao]|talvez)\b")
_OFFER = re.compile(r"\b(?:turmas?|aulas?|recomendo|opcao|opcoes)\b")
_INTERVAL = re.compile(_RANGE)


def _text(text: str) -> str:
    text = " ".join(_plain(text).split())
    return re.sub(rf"\b({_DAY})s?(?:-feiras?)?\b", r"\1", text)


def _statements(message: str) -> list[str]:
    """Conserva a interrogação no trecho ao qual ela se aplica."""
    return [_text(s).strip(" .!") for s in re.split(r"(?<=[.!?])\s+", message) if s.strip()]


def retracts_choice(message: str) -> bool:
    """Só uma declaração explícita sobre a escolha inteira pode removê-la."""
    return any(_RETRACT.fullmatch(s) for s in _statements(message))


def _slots(text: str) -> set[str]:
    # O término faz parte do intervalo, mas não identifica o início de outra turma.
    if interval := _INTERVAL.search(text):
        end = interval[0].split()[-1]
        return set(_COMPONENT.findall(text[:-len(end)])) | {f"fim={end}"}
    return set(_COMPONENT.findall(text))


def _offers(req: ReasonRequest) -> list[set[str]]:
    """Mantém cada dia com seu próprio período, sem combinar turmas diferentes."""
    last = req.history[-1] if req.history else None
    if not last or last.role != "bot":
        return []
    offers = []
    for part in _statements(last.text):
        if _OFFER_DOUBT.search(part) or re.search(r"\b(?:secretaria|atendimento|expediente)\b", part):
            continue
        if not (_OFFER.search(part) or re.fullmatch(_LABEL, part.rstrip("?"))):
            continue
        # "Sábado de manhã, das 9h às 11h30" é uma só opção.
        labels = _OFFER_SLOT.findall(part)
        offers.extend(_slots(label) for label in labels)
    return offers


def accepts_choice(req: ReasonRequest, fact: CommercialFact) -> bool:
    """Exige um aceite da turma indicada, inclusive em respostas elípticas."""
    label = re.fullmatch(_LABEL, _text(fact.value).strip(" .!"))
    if not label:
        return False
    wanted = _slots(label[1])
    offered = _offers(req)
    evidence = _statements(fact.evidence.quote)
    refusals = []
    # A última decisão na mensagem prevalece, mesmo que o extrator cite a primeira.
    for statement in reversed(_statements(req.message)):
        if _RETRACT.fullmatch(statement):
            return False
        if rejected := _REJECT.fullmatch(statement):
            refused = _slots(rejected[1])
            if refused <= wanted or wanted <= refused:
                return False
            refusals.append(refused)
            continue
        if _REFERENCE.fullmatch(statement):
            return statement in evidence and len(offered) == 1 and wanted <= offered[0]
        pick = _PICK.fullmatch(statement)
        match = pick or re.fullmatch(_LABEL, statement)
        if not match:
            continue
        if statement not in evidence:
            return False
        selected = _slots(match[1])
        if any(r <= selected or selected <= r for r in refusals):
            return False
        if pick and wanted <= selected:
            # Um valor resumido exige oferta anterior em que identifique uma única
            # turma, a mesma que o cliente nomeou por extenso.
            options = [slot for slot in offered if wanted <= slot]
            if not options:
                return selected == wanted
            return len(options) == 1 and selected <= options[0]
        # Dia isolado precisa de oferta anterior. Só uma opção compatível
        # permite completar o período que o cliente deixou implícito.
        options = [slot for slot in offered if selected <= slot]
        return len(options) == 1 and selected <= wanted <= options[0]
    return False


def choice_reply(req: ReasonRequest) -> str | None:
    """Atos sobre a própria escolha, sem alegar nada sobre a oferta ou a inscrição."""
    if req.commercial_state is None or any(f.kind == "class_choice" for f in req._state_facts):
        return None
    parts = _statements(req.message)
    if len(parts) == 1 and _STATUS.fullmatch(parts[0]):
        return "Não tenho registro de uma turma escolhida por você."
    if (parts and _RETRACT.fullmatch(parts[0])
            and all(_ONLY_RESEARCH.fullmatch(s) for s in parts[1:])):
        return "Entendi. Você ainda não escolheu uma turma."
    return None
