"""Product qualification v1: a closed wire contract and stateless projection.

No storage, transport, offer policy or LLM dependency belongs in this module.
The integrator owns the published policy, beneficiary scope and delivery receipts.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Literal
import json
import re

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .bant import _plain

FieldId = Literal[
    "beneficiary", "contact_name", "student_name", "age_eligible", "student_age",
    "payer", "goal", "experience", "schedule_preference", "intent",
]
STATE_FIELDS = frozenset({"goal", "experience", "schedule_preference"})
AGE_FIELDS = frozenset({"age_eligible", "student_age"})
# Independent compatibility dimensions; the beneficiary underlies all of them.
FIT_DIMENSIONS = (AGE_FIELDS, frozenset({"schedule_preference", "constraint", "class_choice"}))
FIT_FIELDS = frozenset({"beneficiary"}).union(*FIT_DIMENSIONS)
# A bare reply never confirms a field. An affirmation may only authorize an
# informative answer right after a delivered invitation; a hedge never does.
AFFIRMATIVE = frozenset({"sim", "nao", "ok", "okay", "pode ser", "claro", "certo", "beleza",
                         "uhum", "aham", "s", "n"})
HEDGED = frozenset({"talvez", "acho que sim", "acho que nao", "nao sei", "sei la"})
# Extractor labels for a brief act on the bot's last delivered sentence (#61): they carry no item.
BRIEF_ACTS = frozenset({"acknowledgement", "acceptance", "refusal"})
# Attributes of the person who will study; contact_name is the interlocutor's.
STUDENT_FIELDS = frozenset({"student_name", "student_age", "age_eligible", "goal", "experience",
                            "schedule_preference"})
# ponytail: subject markers, not a parser. They only reject (fail closed); widen them when
# a real transcript shows a missed subject. A relative named as a complement
# ("babá de uma criança") is not a subject: only pronouns or a clause-initial relative are.
# "trabalho"/"estudo" are also nouns, so they only mark the speaker at a clause start.
_CLAUSE = r"(?:^|[.;!?,]\s*)"
_FIRST_PERSON = re.compile(
    r"\b(?:eu|me chamo|meu nome|tenho|posso|sou|quero|prefiro|consigo|moro)\b"
    rf"|{_CLAUSE}(?:(?:so|ja|agora|hoje|tambem)\s+)?(?:trabalho|estudo)\b")
_THIRD_PERSON = re.compile(
    rf"\b(?:ela|ele)\b|{_CLAUSE}(?:(?:a|o)\s+)?(?:(?:minha|meu)\s+)?"
    r"(?:filh[oa]|net[oa]|sobrinh[oa]|entead[oa]|esposa|marido|irma|irmao|alun[oa])\b")


_QUOTE_EDGE = " \t\r\n.!,;:"


def literal_quote(quote, message: str):
    """The quote as literal evidence of the message.

    Unchanged when it is already in the message. Otherwise, when it is only the spaces and the edge
    punctuation (. ! , ; :) that make it differ, the trimmed text, which is literal. Nothing else is
    repaired: another word, accent, order, an ellipsis inside, a cut in the middle or a "?" stay as they
    came and fail the callers' own check. Every consumer of a quote reads it through this function's result,
    applied once where the extraction enters (see `_literal_quotes` in llm.py).
    """
    if not isinstance(quote, str) or quote in message:
        return quote
    trimmed = quote.strip(_QUOTE_EDGE)
    return trimmed if trimmed and trimmed in message else quote


def bare_reply(text: str) -> str:
    """Normalized text of a short reply, to compare with AFFIRMATIVE and HEDGED."""
    return " ".join(_plain(text).split()).strip(" .!?,")


# ponytail: closed grammatical class of brief confirmations (anaphoric words and interjections of agreement or
# thanks), like `_NOT_A_PLAIN_DECLARATION`. Maintainer decision 2026-12-22 (#61, exception to D9): it only REFUSES
# evidence, never recognizes an acknowledgement (that is the extractor's label plus adjacency). Widen it only
# when a real transcript shows a brief confirmation that got through.
_BRIEF_CONFIRMATION = frozenset({
    "isso", "isto", "esse", "essa", "este", "esta", "aquilo", "ai", "mesmo", "mesma", "e", "eh", "pois", "ta",
    "bom", "sim", "s", "ok", "okay", "certo", "certa", "certinho", "exato", "exata", "exatamente", "justamente",
    "perfeito", "perfeita", "claro", "beleza", "combinado", "correto", "correta", "verdade", "positivo", "otimo",
    "otima", "show", "uhum", "aham", "obrigado", "obrigada", "brigado", "brigada", "obg", "valeu", "grato", "grata",
    "agradeco", "muito",
    "pode",  # maintainer D2 decision of 22/12: a short yes to the handoff invitation, never field evidence (I13)
})


def brief_reply(text: str) -> bool:
    """A bare or hedged reply, or a brief confirmation: never evidence of any field (I13).

    Checked on the customer's whole message as well as on the quote, so a partial quote of a brief message
    ("Si" of "Sim") is refused too.
    """
    words = re.findall(r"[a-z0-9]+", _plain(text))
    return bare_reply(text) in AFFIRMATIVE | HEDGED or (bool(words) and set(words) <= _BRIEF_CONFIRMATION)


def misattributed(field: str, quote: str, beneficiary: str | None) -> bool:
    """The quote's grammatical subject contradicts whose attribute the field is."""
    text = _plain(quote)
    first, third = bool(_FIRST_PERSON.search(text)), bool(_THIRD_PERSON.search(text))
    if field == "contact_name":
        return third and not first
    if field in STUDENT_FIELDS and beneficiary == "other":
        return first and not third
    if field in STUDENT_FIELDS and beneficiary == "self":
        return third and not first
    return False


TOKEN = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")]
PRODUCT = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9-]{0,63}$")]
PHASE = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,31}$")]
Value = str | bool | int


class WireModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


def compact_bytes(value: dict) -> int:
    """Count Unicode UTF-8 bytes without escaping non-ASCII characters."""
    try:
        return len(json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode())
    except (ValueError, UnicodeError) as error:
        raise ValueError("invalid UTF-8 JSON") from error


def valid_value(field: str, value: Value) -> bool:
    """Validate the field's own domain, without coercion or inference."""
    if field in {"contact_name", "student_name"}:
        return type(value) is str and 1 <= len(value) <= 80 and bool(value.strip())
    if field == "age_eligible":
        return type(value) is bool
    if field == "student_age":
        return type(value) is int and 0 <= value <= 120
    domains = {
        "beneficiary": {"self", "other"},
        "payer": {"contact", "student", "third_party"},
        "intent": {"research", "considering", "advance"},
    }
    return type(value) is str and value in domains.get(field, set())


class Identity(WireModel):
    version: Literal[1]
    product: PRODUCT
    revision: TOKEN
    scope: TOKEN
    snapshot: TOKEN

    @model_validator(mode="before")
    @classmethod
    def integer_version(cls, value):
        if not isinstance(value, dict) or type(value.get("version")) is not int:
            raise ValueError("qualification version must be an integer")
        return value

    def identity(self) -> dict:
        """Echo only the version and opaque identifiers."""
        return self.model_dump(include=set(Identity.model_fields))


class Phase(WireModel):
    id: PHASE
    role: Literal["asr", "sdr", "closer", "handoff"]


class Condition(WireModel):
    field: Literal["beneficiary"]
    equals: Literal["self", "other"]


class FieldPolicy(WireModel):
    id: FieldId
    phase: PHASE
    required: bool
    when: Condition | None = None

    @model_validator(mode="after")
    def validate_condition(self):
        if "when" in self.model_fields_set and self.when is None:
            raise ValueError("when must be omitted or a condition")
        if self.id in {"beneficiary", "intent"} and (not self.required or self.when):
            raise ValueError("beneficiary and intent must be required and unconditional")
        if self.id in AGE_FIELDS and not self.required:
            raise ValueError("age field must be required")
        if self.id == "student_name" and (not self.when or self.when.equals != "other"):
            raise ValueError("student_name requires beneficiary=other")
        return self

    def applies(self, beneficiary: str | None) -> bool | None:
        """None means the condition cannot yet be evaluated."""
        return True if self.when is None else (
            None if beneficiary is None else self.when.equals == beneficiary
        )


class Known(WireModel):
    id: FieldId
    value: Value
    source: Literal["customer", "verified"]

    @model_validator(mode="after")
    def validate_value(self):
        if not valid_value(self.id, self.value):
            raise ValueError("invalid known value")
        if self.id in {"beneficiary", "intent"} and self.source != "customer":
            raise ValueError("declaration required")
        return self


class Qualification(Identity):
    phases: list[Phase] = Field(min_length=4, max_length=8)
    fields: list[FieldPolicy] = Field(min_length=2, max_length=9)
    known: list[Known] = Field(max_length=9)
    asked: list[FieldId] = Field(max_length=9)
    focus: FieldId | None
    declined: list[FieldId] = Field(max_length=9)
    fit: Literal["unknown", "pass", "fail"]

    @property
    def ordered_fields(self) -> list[FieldPolicy]:
        order = {phase.id: index for index, phase in enumerate(self.phases)}
        return sorted(self.fields, key=lambda field: order[field.phase])

    @model_validator(mode="after")
    def validate_policy(self):
        roles = [phase.role for phase in self.phases]
        if roles != ["asr"] + ["sdr"] * (len(roles) - 3) + ["closer", "handoff"]:
            raise ValueError("invalid qualification phase order")
        if len({phase.id for phase in self.phases}) != len(self.phases):
            raise ValueError("duplicate phase")
        sdrs = {phase.id for phase in self.phases if phase.role == "sdr"}
        if {field.phase for field in self.fields} != sdrs:
            raise ValueError("each field must belong to an SDR and each SDR must have a field")
        ids = [field.id for field in self.ordered_fields]
        if len(set(ids)) != len(ids) or ids[0] != "beneficiary" or ids[-1] != "intent":
            raise ValueError("invalid qualification field order")
        if len(set(ids) & AGE_FIELDS) > 1:
            raise ValueError("multiple age fields")
        known = {item.id: item.value for item in self.known}
        beneficiary = known.get("beneficiary")
        applicable = {field.id for field in self.fields if field.applies(beneficiary) is True}
        all_ids = [item.id for item in self.known] + self.asked + self.declined
        if len(all_ids) != len(set(all_ids)) or not set(all_ids) <= applicable:
            raise ValueError("known, asked and declined must be applicable and disjoint")
        required = {field.id for field in self.fields if field.required}
        if self.focus is not None and (self.focus not in self.asked or self.focus not in required):
            raise ValueError("focus must be an applicable required field in asked")
        if compact_bytes(self.model_dump(exclude_unset=True)) > 8192:
            raise ValueError("qualification exceeds 8 KiB")
        return self


class Change(WireModel):
    id: FieldId
    op: Literal["set", "clear", "decline", "reopen"]
    value: Value | None = None
    quote: str = Field(min_length=1, max_length=300)

    @model_validator(mode="after")
    def validate_operation(self):
        if not self.quote.strip():
            raise ValueError("empty evidence")
        if self.op == "set":
            if not valid_value(self.id, self.value):
                raise ValueError("invalid set value")
        elif "value" in self.model_fields_set:
            raise ValueError("value only permitted for set")
        if self.id in STATE_FIELDS and self.op not in {"decline", "reopen"}:
            raise ValueError("state fields use state_update")
        return self


class QualificationUpdate(Identity):
    changes: list[Change] = Field(max_length=9)
    phase: PHASE
    action: Literal["ask", "clarify", "answer", "pause", "hold", "offer", "handoff"]
    target: FieldId | None

    @model_validator(mode="after")
    def validate_update(self):
        if len({change.id for change in self.changes}) != len(self.changes):
            raise ValueError("duplicate change")
        if self.action == "ask":
            if self.target is None:
                raise ValueError("ask requires target")
        elif self.action == "clarify":
            if self.target != "beneficiary":
                raise ValueError("clarify requires beneficiary")
        elif self.target is not None:
            raise ValueError("target only permitted for ask or clarify")
        if compact_bytes(self.model_dump(exclude_unset=True)) > 8192:
            raise ValueError("qualification_update exceeds 8 KiB")
        return self


@dataclass(frozen=True)
class Projection:
    """Derived state, never a delivery receipt or a CRM stage transition."""
    phase: str
    confirmed: dict
    missing: tuple[str, ...]
    unresolved: tuple[str, ...]
    declined: tuple[str, ...]
    asked: tuple[str, ...]
    focus: str | None
    fit: str
    covered: int
    total: int
    eligible: tuple[str, ...]


def project(qualification: Qualification, facts=(), changes=(), *, changed_kinds=()) -> Projection:
    """Derive progress after already verified changes; independent of product names."""
    q = qualification
    known = {item.id: item.value for item in q.known}
    asked, declined = set(q.asked), set(q.declined)
    fit = q.fit
    focus = q.focus
    touched = set(changed_kinds)
    for change in changes:
        field = change.id
        if change.op == "set":
            if field not in known or known[field] != change.value:
                touched.add(field)
            known[field] = change.value
        elif change.op == "clear":
            if field in known:
                touched.add(field)
            known.pop(field, None)
        elif change.op == "decline":
            declined.add(field)
        elif change.op == "reopen":
            declined.discard(field)
        asked.discard(field)
        if field == focus:
            focus = None
    ordered = q.ordered_fields
    beneficiary = known.get("beneficiary")
    applicable = {field.id for field in ordered if field.applies(beneficiary) is True}
    known = {key: value for key, value in known.items() if key in applicable}
    for fact in facts:
        if fact.kind in STATE_FIELDS & applicable and fact.source == "customer":
            known[fact.kind] = fact.value
    for field in known:
        asked.discard(field)
        declined.discard(field)
        if focus == field:
            focus = None
    asked &= applicable
    declined &= applicable
    if focus not in asked:
        focus = None
    required = [field for field in ordered if field.required and field.id in applicable]
    unresolved = tuple(field.id for field in ordered if field.applies(beneficiary) is None)
    missing = tuple(field.id for field in required if field.id not in known)
    has_requirements = any(
        field.required and (field.id in AGE_FIELDS or field.id == "schedule_preference")
        and field.applies(beneficiary) is not False for field in ordered
    )
    if has_requirements and touched & FIT_FIELDS:
        # ponytail: v1 `fit` is one verdict without a reason. A fail survives while an
        # untouched dimension keeps its evidence; the integrator recomputes next turn.
        evidence = set(known) | {fact.kind for fact in facts if fact.source == "customer"}
        independent = "beneficiary" not in touched and any(
            dimension & evidence and not dimension & touched for dimension in FIT_DIMENSIONS)
        fit = "fail" if q.fit == "fail" and independent else "unknown"
    elif not has_requirements and not unresolved:
        fit = "pass"
    if known.get("age_eligible") is False:
        fit = "fail"
    pending = next((field.phase for field in ordered
                    if field.id in missing or field.id in unresolved), None)
    phase = pending or q.phases[-3].id
    if not missing and not unresolved and fit == "pass" and known.get("intent") == "advance":
        phase = q.phases[-2].id
    eligible = tuple(field for field in missing if field not in asked and field not in declined)
    return Projection(
        phase, known, missing, unresolved, tuple(field.id for field in ordered if field.id in declined),
        tuple(field.id for field in ordered if field.id in asked), focus, fit,
        len(required) - len(missing), len(required), eligible,
    )


def decide(q: Qualification, projection: Projection, *, outcome="continue",
           blocked=False, factual=False, discovery=False, priority=None,
           follow_up=False) -> QualificationUpdate:
    """Propose a phase/action for verified inputs, without claiming any delivery.

    `follow_up`: the answer to a doubt closes with the next question still open, when there is one.

    Caller must verify the final wording and bind the callback to the persisted request.
    """
    p = projection
    phase, action, target = p.phase, "answer", None
    if outcome == "escalate":
        phase, action = q.phases[-1].id, "handoff"
    elif outcome == "close":
        action = "answer"
    elif blocked or p.fit == "fail":
        action = "hold"
    elif p.confirmed.get("intent") == "research" or any(field in p.missing for field in p.declined):
        action = "pause"
    elif p.focus is not None or (factual and not (follow_up and p.eligible)):
        action = "answer"
    elif (discovery or follow_up) and p.eligible:
        action = "ask"
        target = ("beneficiary" if "beneficiary" in p.eligible else
                  priority if priority in p.eligible else p.eligible[0])
    elif discovery and p.phase == q.phases[-2].id:
        action = "offer"
    elif discovery:
        action = "hold"
    return QualificationUpdate(**q.identity(), changes=[], phase=phase, action=action, target=target)


class TurnProposal(WireModel):
    """Internal untrusted extraction, distinct from the signed callback."""
    changes: list[Change] = Field(max_length=9)
    clear: list[Literal["goal", "experience", "schedule_preference", "class_choice"]] = Field(max_length=4)
    # BRIEF_ACTS (#61, internal, never on the wire): `acknowledgement` confirms or thanks for the bot's last
    # delivered sentence; `acceptance` and `refusal` accept or refuse the handoff invitation it just made. None
    # declares anything; the engine adds the adjacency check.
    kind: Literal["factual", "discovery", "recommendation", "age_question", "blocked", "inconclusive", "clarify",
                  "acknowledgement", "acceptance", "refusal"]
    age_rule: bool

    @model_validator(mode="after")
    def unique_operations(self):
        ids = [change.id for change in self.changes] + self.clear
        if len(set(ids)) != len(ids):
            raise ValueError("multiple operations on same field")
        return self


NOT_COLLECTED = "not collected by this policy"
IMPEDIMENTS = frozenset({"constraint", "objection"})
INSISTING_OPS = frozenset({"decline", "reopen", "clear"})


def _same_value(a, b) -> bool:
    return str(a).strip().casefold() == str(b).strip().casefold()


def phase_items(q: Qualification, facts=()) -> list[str]:
    """Fields of the current phase still without value that may apply, in policy order.

    Read-only hint for the first extraction (issue #68): the customer may declare any of them unasked.
    `facts` are the commercial-state facts, so the phase matches the one `project` derives elsewhere.
    """
    projection = project(q, facts)
    known = {k.id for k in q.known} | {f.kind for f in facts if f.source == "customer"}
    declined = set(q.declined)
    beneficiary = next((k.value for k in q.known if k.id == "beneficiary"), None)
    return [f.id for f in q.ordered_fields
            if f.phase == projection.phase and f.id not in known | declined and f.applies(beneficiary) is not False]


def pending_targets(q: Qualification, message: str, said: set[str]) -> list[str]:
    """Items just asked and still unanswered that the first extraction said nothing about.

    `said` holds every id or kind the extraction touched (set, decline, clear, fact). The open focus is
    the question just delivered; with no focus, the marks left in `asked`. Empty when a directed second
    look would be useless: no question open, a bare reply (never an answer), or a message that only
    asks. An age pair counts as one dimension.
    """
    if brief_reply(message):
        return []
    if not any("?" not in sentence for sentence in re.findall(r"[^.!?]+[.!?]?", message) if sentence.strip(" .!?,")):
        return []
    closed = {k.id for k in q.known} | set(q.declined) | said | (AGE_FIELDS if said & AGE_FIELDS else set())
    return [item for item in ([q.focus] if q.focus else q.asked) if item not in closed]


# ponytail: function words that turn a declared advance into a negation, a condition or a contrast. A
# closed class of the language, not a list of phrases; any of them keeps the model's label as it is.
_NOT_A_PLAIN_DECLARATION = frozenset({
    "nao", "nem", "nunca", "jamais", "se", "caso", "talvez", "depois", "mas", "porem", "ainda", "quando",
    "sera", "senao",
})


# What may surround a declaration without asking anything. A closed list, because two words are enough for a
# request ("quanto custa", "aceita pix"): an unknown word keeps the label of the extractor.
_ASKS_NOTHING = _BRIEF_CONFIRMATION | frozenset({
    "oi", "ola", "gostei", "adorei", "amei", "legal", "que", "maravilha", "eu", "ela", "ele", "a", "o", "as", "os",
    "um", "uma", "para", "pra", "por", "de", "do", "da", "em", "no", "na", "minha", "meu", "vou", "vai", "quer",
    "quero", "seria",
})


_INTERROGATIVES = frozenset({"quanto", "quantos", "quantas", "qual", "quais", "quando", "onde", "como", "quem"})


def _asks_nothing(message: str, quote: str) -> bool:
    if _INTERROGATIVES.intersection(re.findall(r"[a-z0-9]+", _plain(quote))):
        return False  # a broad quote can swallow the request
    rest = re.findall(r"[a-z0-9]+", _plain(message.replace(quote, " ", 1)))
    return len(rest) <= 2 and _ASKS_NOTHING.issuperset(rest)


def declares_only_advance(message: str, changes, facts, clear) -> bool:
    """The message only declares that the person wants to move on: nothing else was extracted or asked.

    A narrow structural reading used to settle the `factual` label of the extractor (it oscillates between
    `factual` and `discovery` for the same words): no question mark, the one approved item is
    `intent=advance` with a literal short quote, and what is left of the message besides that quote is at
    most two words that ask nothing. No negation, condition or contrast anywhere; anything not clearly in
    this shape keeps the label as it came.
    """
    if "?" in message or facts or clear or len(changes) != 1:
        return False
    change = changes[0]
    if (change.id, change.op, change.value) != ("intent", "set", "advance") or change.quote not in message:
        return False
    words = lambda text: re.findall(r"[a-z0-9]+", _plain(text))  # noqa: E731
    return (len(words(change.quote)) <= 4 and _asks_nothing(message, change.quote)
            and not _NOT_A_PLAIN_DECLARATION.intersection(words(message)))


def answers_only_the_focus(q: Qualification, message: str, changes, facts, clear) -> bool:
    """The message is just the answer to the open question, so nothing in it is a doubt or a request.

    Same narrow structural reading as `declares_only_advance`: one approved item, the one in focus, whose
    literal quote leaves at most two words out, none of them a request, and no question mark.
    """
    said = [(c.id, c.quote) for c in changes if c.op == "set"] + [(f.kind, f.evidence.quote) for f in facts]
    if "?" in message or clear or len(said) != 1 or len(changes) + len(facts) != 1 or said[0][0] != q.focus:
        return False
    return _asks_nothing(message, said[0][1])


def corrects_current(q: Qualification, facts, field: str, value) -> bool:
    """The item would have replaced a value already in force (known data or a recorded fact)."""
    current = [i.value for i in q.known if i.id == field] + [f.value for f in facts if f.kind == field]
    return bool(current) and not any(_same_value(c, value) for c in current)


def refusal_holds(q: Qualification, facts, field, value=None, op="set") -> bool:
    """Whether a refused item must leave the turn in hold instead of silently continuing.

    Refusing the whole utterance used to block the turn; refusing one item must not let the turn
    invite on an outdated value or on a field the person may have refused: a decline, reopen or
    clear, an age item the policy collects, an impediment, or a correction of a value in force.
    A refused item on an empty field does not block.
    """
    if isinstance(op, str) and op in INSISTING_OPS:
        return True  # a refusal whose field id is malformed still must not be asked again
    if not isinstance(field, str) or not isinstance(op, str):
        return False
    if field in IMPEDIMENTS:
        return True
    if field in AGE_FIELDS and field in {f.id for f in q.fields}:
        return True
    return corrects_current(q, facts, field, value)


def supported_changes(
    q: Qualification, proposal: TurnProposal, message: str, facts=(),
) -> tuple[list[Change], list[str], list[Change]]:
    """Check structure and literal evidence after semantic verification, item by item.

    Returns (accepted, conflicts, rejected). An invalid item leaves alone: nothing enters without
    passing every check below, and the other items of the turn stay. The whole proposal is refused
    only when the beneficiary itself is invalid (the other items depend on who the course is for).
    A change that contradicts the integrator's verified record is dropped and its id returned so
    the reply can say so while the turn's other evidence stays. The provider must separately verify
    that the quote entails the operation.
    """
    changes, conflicts, rejected, silent = [], [], [], set()
    known = {item.id: item.value for item in q.known}
    configured = {field.id: field for field in q.fields}
    beneficiary = known.get("beneficiary")
    confirmed = set(known) | {fact.kind for fact in facts if fact.source == "customer"}
    for change in proposal.changes:
        if change.id == "beneficiary" and change.op == "set":
            if beneficiary is not None and beneficiary != change.value:
                raise ValueError("beneficiary conflict requires a new scope")
            beneficiary = change.value

    def invalid(change: Change) -> str | None:  # noqa: C901
        if not change.quote.strip() or change.quote not in message or "?" in change.quote:
            return "invalid current evidence"
        if brief_reply(change.quote) or brief_reply(message):
            return "bare, hedged or brief confirmation is never evidence"
        # Decline, reopen and clear are the interlocutor's acts on the collection.
        if change.op == "set" and misattributed(change.id, change.quote, beneficiary):
            return "evidence attributed to the wrong person"
        field = configured.get(change.id)
        if field is None:
            return NOT_COLLECTED  # e.g. a payer: the extra item goes, the rest stays
        if field.applies(beneficiary) is not True:
            return "inapplicable change"
        if change.op == "clear" and change.id not in known:
            return "nothing to clear"
        if change.op == "clear" and change.id == "beneficiary":
            return "scope change requires integrator"
        if change.op == "decline" and change.id in confirmed:
            return "decline requires a gap"
        if change.op == "reopen" and change.id not in q.asked + q.declined:
            return "reopen requires a mark"
        if change.id == "age_eligible" and change.op == "set" and not proposal.age_rule:
            return "eligibility requires verified age rule"
        return None

    for change in proposal.changes:
        if reason := invalid(change):
            if change.id == "beneficiary":
                raise ValueError("invalid beneficiary")
            rejected.append(change)
            if reason == NOT_COLLECTED:
                silent.add(change.id)
        elif change.op in {"set", "clear"} and any(
            item.id == change.id and item.source == "verified"
            and (change.op == "clear" or item.value != change.value)
            for item in q.known
        ):
            # A conversation never edits or erases the integrator's verified record.
            conflicts.append(change.id)
        else:
            changes.append(change)
    if any(c.id == "student_age" and c.id not in silent for c in rejected):
        # A positive eligibility derived from an age that did not stand does not stand either. An age
        # that left only because the policy does not collect it affects nothing, and a negative
        # eligibility is an impediment that keeps its own checks.
        rejected += [c for c in changes if c.id == "age_eligible" and c.value is True]
        changes = [c for c in changes if not (c.id == "age_eligible" and c.value is True)]
    order = [field.id for field in q.ordered_fields]
    return changes, sorted(conflicts, key=order.index), rejected


VERIFIED_CONFLICT_NOTICE = {
    "contact_name": "O nome que você informou é diferente do que consta no cadastro, "
                    "e por aqui não consigo alterá-lo.",
    "student_name": "O nome informado para quem vai estudar é diferente do que consta no cadastro, "
                    "e por aqui não consigo alterá-lo.",
    "age_eligible": "A informação sobre o requisito de idade é diferente da que consta no cadastro, "
                    "e por aqui não consigo alterá-la.",
    "student_age": "A idade que você informou é diferente da que consta no cadastro, "
                   "e por aqui não consigo alterá-la.",
    "payer": "A informação sobre quem fica responsável pelo pagamento é diferente da que consta "
             "no cadastro, e por aqui não consigo alterá-la.",
}


def verified_conflict_notice(field: str) -> str:
    """Catalog statement, no question and no promise: the conversation never edits the record.
    A question would make the customer repeat the value and loop on every turn."""
    return VERIFIED_CONFLICT_NOTICE.get(
        field, "Esse dado é diferente do que consta no cadastro, e por aqui não consigo alterá-lo.")


# The integrator renders the published class times as this exact line of the playbook, from a closed vocabulary.
_DAY = r"(?:segunda-feira|terça-feira|quarta-feira|quinta-feira|sexta-feira|sábado|domingo)"
_SLOT = rf"{_DAY} de (?:manhã|tarde|noite)"
_PUBLISHED_SLOTS = re.compile(rf"^Opções publicadas de horário: ({_SLOT}(?:; {_SLOT})*)\.$", re.MULTILINE)


def _slot_choice(playbook: str | None) -> str | None:
    """Two or three published times as a choice. One would make a yes/no question, which no answer to a
    bare yes can record; more than three would be a form."""
    lines = _PUBLISHED_SLOTS.findall(playbook or "")
    slots = [re.sub(r" de (tarde|noite)$", r" à \1", slot) for slot in lines[0].split("; ")] if len(lines) == 1 else []
    if len(slots) not in (2, 3):
        return None
    *others, last = slots
    return f"{', '.join(others)} ou {last}"


def qualification_question(target: str, beneficiary: str | None, playbook: str | None = None) -> str:
    """Use one catalog question; never interpolate untrusted profile values.

    Closed questions of choice: the answer is a short declaration, while a bare yes/no is never evidence.
    """
    subject = "a pessoa que vai estudar" if beneficiary == "other" else "você"
    student = "Quem vai estudar" if beneficiary == "other" else "Você"
    slots = _slot_choice(playbook) if target == "schedule_preference" else None
    return {
        "beneficiary": "O curso é para você ou para outra pessoa?",
        "contact_name": "Como posso chamar você?",
        "student_name": "Como se chama a pessoa que vai estudar?",
        "age_eligible": f"{subject.capitalize()} atende ao requisito de idade informado?",
        "student_age": "Qual é a idade da pessoa que vai estudar?" if beneficiary == "other" else "Qual é a sua idade?",
        "payer": "Quem ficará responsável pelo pagamento?",
        # It presupposes no job: the experience question before it may have brought "do zero".
        "goal": (f"O objetivo {'de quem vai estudar' if beneficiary == 'other' else 'principal'} é trabalhar na área, "
                 "crescer na profissão ou aprender por interesse próprio?"),
        "experience": f"{student} já trabalha na área ou vai começar do zero?",
        "schedule_preference": (f"Qual horário funciona melhor para {subject}: {slots}?" if slots
                                else f"Em que dias e horários {subject} pode estudar?"),
        "intent": "Você já quer avançar ou ainda está pesquisando?",
    }[target]
