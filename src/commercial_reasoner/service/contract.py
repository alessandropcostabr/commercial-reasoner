"""Contrato de API LATE <-> engine (lado engine) - forma do envelope + assinatura.

Fonte de verdade da FORMA e da ASSINATURA do que a engine devolve ao webhook do
LATE. Ver `API_CONTRACT_LATE.md` na raiz. Este modulo NAO gera a resposta de
venda (isso e o reasoning, Fase 1+); ele so monta, serializa e assina o envelope.

Stateless de proposito: o LATE e dono do estado (rapport/estagio na run, fatos na
config, canais). A engine recebe o contexto no request e devolve raciocinio - o
que casa com multi-canal + multiplas chamadas concorrentes.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import math
import re
import uuid
from datetime import date, datetime, timezone
from enum import Enum
from typing import Annotated, Literal, Optional, Union

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    PrivateAttr,
    field_validator,
    model_validator,
)

from .product_qualification import Qualification, QualificationUpdate, TurnProposal, STATE_FIELDS, decide, project

# Namespace fixo para uuid5 -> event_id deterministico por correlation_token.
# Deterministico = idempotente: um retry do LATE (mesmo token) produz o MESMO
# event_id, entao o ledger global do LATE deduplica em vez de duplicar (L41).
_EVENT_NS = uuid.UUID("b4d0c0de-0000-4000-8000-000000000001")

_EVENT_PREFIX = "commercial-reasoner:"


class Technique(str, Enum):
    VOSS = "VOSS"
    CHALLENGER = "CHALLENGER"
    CIALDINI = "CIALDINI"
    SPIN = "SPIN"


class CommitmentCategory(str, Enum):
    # `null` (None) = sem compromisso; qualquer valor abaixo = compromisso a
    # ser TRAVADO pelo LATE (a engine so CLASSIFICA; o gate e do LATE).
    PRECO = "preco"
    PRAZO = "prazo"
    FORMA_PAGAMENTO = "forma_pagamento"
    DESCONTO = "desconto"
    FRETE = "frete"
    OUTRO = "outro"


class Outcome(str, Enum):
    CONTINUE = "continue"
    CLOSE = "close"
    ESCALATE = "escalate"


RapportT = Union[dict, float, int, None]


class StrictContractModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Turn(StrictContractModel):
    # Proveniencia obrigatoria: `role='bot'` e contexto conversacional, NUNCA
    # fonte de fato (so `grounded_facts` e o cliente sao autoritativos).
    role: Literal["user", "bot"]
    text: str = Field(min_length=1, max_length=1000)


class PricePointIn(StrictContractModel):
    modality: str = Field(min_length=1, max_length=80)
    value: float
    description: str | None = Field(default=None, max_length=200)

    @field_validator("value", mode="before")
    @classmethod
    def value_is_bounded_real(cls, value):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError("value deve ser numero finito")
        if not 0 <= value <= 10_000_000:
            raise ValueError("value fora do dominio")
        return float(value)


class GroundedFacts(StrictContractModel):
    # Fatos da conta+setor injetados pelo LATE. Tipado na fronteira: payload
    # malformado (ex.: price sem `value`) vira 422 do FastAPI, nao 500 (L52).
    prices: list[PricePointIn] = Field(default_factory=list, max_length=20)
    other_numbers: list[float] = Field(default_factory=list, max_length=20)

    @field_validator("other_numbers", mode="before")
    @classmethod
    def numbers_are_bounded_reals(cls, values):
        if not isinstance(values, list):
            raise ValueError("other_numbers deve ser lista")
        if any(isinstance(value, bool) or not isinstance(value, (int, float))
               or not math.isfinite(value) or not 0 <= value <= 10_000_000 for value in values):
            raise ValueError("other_numbers deve conter numeros finitos no dominio")
        return [float(value) for value in values]


def _iso_date(value: str) -> str:
    # `date` estrito recusaria string no modo Python; o LATE manda YYYY-MM-DD.
    if len(value) != 10:
        raise ValueError("data deve ser YYYY-MM-DD")
    date.fromisoformat(value)
    return value


IsoDate = Annotated[str, AfterValidator(_iso_date)]


class ContactOpportunity(StrictContractModel):
    # Sem preco (`amount`) por desenho: o historico nunca e fonte de preco.
    pipeline: str = Field(min_length=1, max_length=80)
    stage: str = Field(min_length=1, max_length=80)
    closed: bool
    course: str | None = Field(min_length=1, max_length=120)
    payment: Literal["pending", "paid", "failed"] | None
    created_on: IsoDate
    updated_on: IsoDate


class ContactCrm(StrictContractModel):
    # `unavailable` = nao se sabe; nunca significa "sem compra".
    status: Literal["ok", "unavailable"]
    opportunities: list[ContactOpportunity] = Field(max_length=10)

    @model_validator(mode="after")
    def unavailable_has_no_opportunities(self):
        if self.status == "unavailable" and self.opportunities:
            raise ValueError("crm unavailable exige opportunities vazio")
        return self


class OtherConversation(StrictContractModel):
    channel: str = Field(min_length=1, max_length=80)
    sector: str | None = Field(min_length=1, max_length=80)
    last_activity_on: IsoDate
    turns: list[Turn] = Field(min_length=1, max_length=8)


class ContactContext(StrictContractModel):
    # Evidencia do que ja aconteceu com o contato; nunca fonte de preco,
    # prazo, vaga ou atributo da oferta (SPEC LATE 2026-12-12, #5826).
    crm: ContactCrm
    other_conversations: list[OtherConversation] = Field(max_length=5)


FactKind = Literal[
    "goal", "experience", "schedule_preference", "constraint", "class_choice", "objection",
    # Gravado pelo LATE ao encaminhar uma pendência; a engine só lê.
    "pending_question",
]
# Um valor vigente por tipo; os demais acumulam.
SINGLE_VALUE_KINDS = frozenset({"goal", "experience", "schedule_preference", "class_choice"})


class FactEvidence(StrictContractModel):
    where: Literal["current_conversation", "other_conversation"]
    quote: str = Field(min_length=1, max_length=300)
    on: IsoDate


class CommercialFact(StrictContractModel):
    kind: FactKind
    value: str = Field(min_length=1, max_length=160)
    source: Literal["customer", "engine_inference"]
    evidence: FactEvidence


class CommercialInterest(StrictContractModel):
    course: str | None = Field(min_length=1, max_length=120)


class CommercialState(StrictContractModel):
    # Persistido pelo LATE por contato+interesse. Evidência sobre o cliente,
    # nunca fonte de preço, prazo, vaga ou atributo da oferta.
    interest: CommercialInterest
    facts: list[CommercialFact] = Field(max_length=20)

    @model_validator(mode="after")
    def fits_budget(self):
        if len(self.model_dump_json().encode("utf-8")) > 4096:
            raise ValueError("commercial_state excede 4 KiB")
        return self


class KnowledgeItem(StrictContractModel):
    # Item APROVADO da base de conhecimento do setor, escolhido pelo LATE
    # (SPEC conjunta "conhecimento aprovado do Assist no CR"). Fonte só de
    # atributo descritivo; nunca de preço, pagamento, turma, data, vaga ou matrícula.
    id: str = Field(pattern=r"^[1-9][0-9]{0,18}$")
    # Instante UTC da aprovação vigente, com microssegundos (ex.: 2026-12-13T12:00:00.000000Z).
    revision: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}Z$")
    question: str = Field(min_length=1, max_length=300)
    answer: str = Field(min_length=1, max_length=1500)

    @field_validator("revision")
    @classmethod
    def revision_is_real_instant(cls, value):
        try:
            datetime.strptime(value, "%Y-%m-%dT%H:%M:%S.%fZ")
        except ValueError:
            raise ValueError("revision deve ser instante UTC valido") from None
        return value


class ReasonRequest(StrictContractModel):
    _retry_reason: Literal["experience", "goal", "unsupported", "schedule"] | None = PrivateAttr(default=None)
    _provider_deadline: float | None = PrivateAttr(default=None)
    _attempt: int = PrivateAttr(default=1)
    _qualification_proposal: TurnProposal | None = PrivateAttr(default=None)
    _qualification_plan: QualificationUpdate | None = PrivateAttr(default=None)
    # A bare yes accepted the bot's proven invitation to inform the prices (v1 only).
    _price_invite: bool = PrivateAttr(default=False)
    _act: str | None = PrivateAttr(default=None)
    # The customer asked something and the turn closes with the next catalog question.
    _follow_up: bool = PrivateAttr(default=False)
    _qualification_profile: dict = PrivateAttr(default_factory=dict)
    _state_facts: list[CommercialFact] = PrivateAttr(default_factory=list)
    # Itens que a fala da tentativa atual citou, fora os que o gerador apontou
    # em conflito: é a única evidência de knowledge que o revisor vê.
    _cited_items: list[KnowledgeItem] = PrivateAttr(default_factory=list)
    # Ids que a conferência de divergência apontou neste turno (somados entre tentativas).
    _conflict_ids: list[str] = PrivateAttr(default_factory=list)
    _off_topic_ids: list[str] = PrivateAttr(default_factory=list)

    correlation_token: str = Field(min_length=1, max_length=36)
    message: str = Field(min_length=1, max_length=4096)
    history: list[Turn] = Field(default_factory=list, max_length=20)
    grounded_facts: GroundedFacts = Field(default_factory=GroundedFacts)
    playbook: str | None = None
    rapport: RapportT = None
    stage: str = Field(min_length=1, max_length=100)
    # Ausente com a chave do LATE desligada; `null` equivale a ausente.
    contact_context: ContactContext | None = None
    # Objeto (mesmo com facts vazio) liga os campos novos do envelope; ausente
    # ou null mantém o contrato anterior byte a byte.
    commercial_state: CommercialState | None = None
    # Lista (mesmo vazia) liga a chave `knowledge` do envelope; ausente ou null
    # mantém o contrato anterior byte a byte.
    knowledge: list[KnowledgeItem] | None = Field(default=None, max_length=5)

    qualification: Qualification | None = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def qualification_context(self):
        if "qualification" not in self.model_fields_set:
            return self
        q = self.qualification
        if q is None:
            raise ValueError("qualification must be an object")
        if not {"history", "contact_context", "commercial_state", "playbook"} <= self.model_fields_set:
            raise ValueError("qualification requires explicit context")
        if self.contact_context is None or self.commercial_state is None or self.playbook is None:
            raise ValueError("qualification requires non-null context")
        if not (self.commercial_state.interest.course or "").strip():
            raise ValueError("qualification requires a product interest")
        if len(self.history) + sum(len(c.turns) for c in self.contact_context.other_conversations) > 6:
            raise ValueError("qualification history exceeds six turns")
        beneficiary = next((item.value for item in q.known if item.id == "beneficiary"), None)
        applicable = {field.id for field in q.fields if field.applies(beneficiary) is True}
        facts = [fact.kind for fact in self.commercial_state.facts if fact.kind in STATE_FIELDS]
        if not set(facts) <= applicable or len(set(facts)) != len(facts):
            raise ValueError("qualification state facts must be configured, applicable and unique")
        confirmed = {fact.kind for fact in self.commercial_state.facts
                     if fact.kind in STATE_FIELDS and fact.source == "customer"}
        if confirmed.intersection(q.asked + q.declined):
            raise ValueError("confirmed fact cannot be asked or declined")
        return self

    @field_validator("knowledge")
    @classmethod
    def knowledge_is_unique_and_bounded(cls, items):
        if items is None:
            return items
        if len({item.id for item in items}) != len(items):
            raise ValueError("knowledge repete id")
        size = len(json.dumps([item.model_dump() for item in items], ensure_ascii=False,
                              separators=(",", ":")).encode("utf-8"))
        if size > 8192:
            raise ValueError("knowledge excede 8 KiB")
        return items

    @field_validator("playbook", mode="before")
    @classmethod
    def playbook_is_bounded_utf8(cls, value):
        if not isinstance(value, str):
            raise ValueError("playbook deve ser string")
        try:
            size = len(value.encode("utf-8"))
        except UnicodeEncodeError:
            raise ValueError("playbook deve ser UTF-8 valido") from None
        if size > 2048:
            raise ValueError("playbook excede 2048 bytes")
        return value

    @field_validator("correlation_token")
    @classmethod
    def correlation_token_is_uuid(cls, value):
        try:
            # uuid.UUID aceita espaco, quebra de linha e "_"; o token vai para o log.
            if not re.fullmatch(r"[0-9A-Fa-f{}-]+", value):
                raise ValueError
            uuid.UUID(value)
        except ValueError:
            raise ValueError("correlation_token deve ser UUID") from None
        return value

    @field_validator("rapport", mode="before")
    @classmethod
    def rapport_is_bounded_json(cls, value):
        if value is None:
            return value
        if isinstance(value, bool):
            raise ValueError("rapport nao aceita booleano")
        if isinstance(value, (int, float)):
            if not math.isfinite(value):
                raise ValueError("rapport deve ser numero finito")
            return value
        if not isinstance(value, dict):
            raise ValueError("rapport deve ser objeto, numero ou null")
        try:
            encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        except (TypeError, ValueError):
            raise ValueError("rapport deve ser JSON") from None
        if len(encoded) > 2048 or _json_depth(value) > 3:
            raise ValueError("rapport excede o contrato")
        return value


def _json_depth(value) -> int:
    if not isinstance(value, (dict, list)):
        return 0
    values = value.values() if isinstance(value, dict) else value
    return 1 + max((_json_depth(item) for item in values), default=0)


class ResponseEnvelope(BaseModel):
    event_id: str
    timestamp: str
    correlation_token: str
    response_text: str
    technique: Technique
    rapport: RapportT
    stage: str
    bant: Optional[dict] = None
    commitment_category: Optional[CommitmentCategory] = None
    outcome: Outcome
    # Só com commercial_state no request (state_update não nulo); fora dele as
    # duas chaves não são serializadas. Com estado, pending sai mesmo nulo.
    state_update: Optional[dict] = None
    pending: Optional[dict] = None
    # Só com knowledge no request: [{id, revision, use: support|conflict}].
    knowledge_citations: Optional[list] = None
    qualification_update: QualificationUpdate | None = Field(default=None, exclude_if=lambda value: value is None)


def make_event_id(correlation_token: str) -> str:
    """event_id prefixado global e deterministico por token (L41)."""
    return _EVENT_PREFIX + str(uuid.uuid5(_EVENT_NS, str(correlation_token)))


def build_envelope(
    req: ReasonRequest,
    *,
    response_text: str,
    technique: Technique,
    outcome: Outcome,
    commitment_category: Optional[CommitmentCategory] = None,
    rapport: RapportT = "__inherit__",
    stage: Optional[str] = None,
    bant: Optional[dict] = None,
    state_update: Optional[dict] = None,
    pending: Optional[dict] = None,
    knowledge_citations: Optional[list] = None,
    qualification_update: QualificationUpdate | None = None,
    now: Optional[datetime] = None,
) -> ResponseEnvelope:
    ts = (now or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    if req.qualification is not None:
        q = req.qualification
        if qualification_update is None:
            qualification_update = decide(
                q, project(q, req.commercial_state.facts), outcome=outcome.value,
                blocked=True,
            )
        if qualification_update.identity() != q.identity():
            raise ValueError("qualification response identity mismatch")
        if outcome == Outcome.ESCALATE and (qualification_update.action != "handoff"
                or qualification_update.phase != q.phases[-1].id):
            raise ValueError("qualification handoff mismatch")
        if outcome != Outcome.ESCALATE and qualification_update.action == "handoff":
            raise ValueError("qualification handoff requires escalate")
        if outcome == Outcome.CLOSE and qualification_update.action != "answer":
            raise ValueError("qualification close requires answer")
        stage = req.stage
        if state_update is None:
            state_update = {"set": [], "clear": []}
    elif qualification_update is not None:
        raise ValueError("qualification response requires qualification request")
    return ResponseEnvelope(
        event_id=make_event_id(req.correlation_token),
        timestamp=ts,
        correlation_token=req.correlation_token,
        response_text=response_text,
        technique=technique,
        rapport=req.rapport if rapport == "__inherit__" else rapport,
        stage=stage or req.stage,
        bant=bant,
        commitment_category=commitment_category,
        outcome=outcome,
        state_update=state_update,
        pending=pending,
        knowledge_citations=knowledge_citations,
        qualification_update=qualification_update,
    )


def serialize(envelope: ResponseEnvelope) -> bytes:
    """Bytes CANONICOS do envelope: os MESMOS que sao assinados E enviados.

    A regra de canonicalizacao (L58) e: a engine assina os bytes crus que envia;
    o LATE verifica o HMAC sobre o rawBody recebido, NUNCA sobre um
    JSON.stringify(parsed) - senao whitespace/ordem de chaves quebram o 401.
    `mode='json'` resolve Enum->str e None->null.
    """
    absent = {"state_update", "pending"} if envelope.state_update is None else set()
    if envelope.knowledge_citations is None:
        absent.add("knowledge_citations")
    if envelope.qualification_update is None:
        absent.add("qualification_update")
    data = envelope.model_dump(mode="json", exclude=absent)
    if envelope.qualification_update is not None:
        data["qualification_update"] = envelope.qualification_update.model_dump(
            mode="json", exclude_unset=True,
        )
    return json.dumps(
        data,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")


def sign(raw: bytes, secret: str) -> str:
    """base64(HMAC-SHA256(rawBody, secret)) para o header x-webhook-signature."""
    return base64.b64encode(
        hmac.new(secret.encode("utf-8"), raw, hashlib.sha256).digest()
    ).decode("ascii")
