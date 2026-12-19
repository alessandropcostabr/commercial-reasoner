"""Servico HTTP stateless da engine para o LATE (contrato + gate + reasoning).

/reason retorna 202 IMEDIATO (contrato assincrono); reasoning (LLM) + assinatura
+ entrega do webhook rodam em background. O reasoning e sync (chamada HTTP ao
LLM); roda em threadpool p/ NAO bloquear o event loop (L99). LLM real so com flag
COMMERCIAL_REASONER_LLM=llm + chave; default = stub deterministico.

Rodar: `uv run --extra service uvicorn commercial_reasoner.service.app:app`
Env: LATE_WEBHOOK_SECRET (callback obrig., fail-closed),
LATE_ENGINE_INGRESS_SECRET(S) (ingresso obrig., fail-closed), LATE_WEBHOOK_URL (opcional).
"""
from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import hmac
import json
import logging
import os

import httpx
from fastapi import BackgroundTasks, FastAPI, HTTPException, Request, status
from pydantic import ValidationError

from . import reasoning
from .contract import Outcome, ReasonRequest, Technique, build_envelope, make_event_id, serialize, sign

app = FastAPI(title="Commercial Reasoner - contrato LATE + gate + reasoning")
logger = logging.getLogger(__name__)

MAX_REASON_BYTES = 48 * 1024  # 48 KiB comporta contact_context (SPEC LATE #5826)
BODY_TIMEOUT_SECONDS = 5
CALLBACK_TIMEOUT_SECONDS = 10


def _providers() -> tuple[reasoning.GenerateFn, reasoning.ReviewFn | None, reasoning.ExtractFn | None]:
    """Seleciona o provedor antes de aceitar trabalho em background."""
    mode = os.environ.get("COMMERCIAL_REASONER_LLM", "stub")
    if mode == "llm":
        from .llm import llm_extract, llm_generate, llm_settings, llm_verify

        llm_settings()
        return llm_generate, llm_verify, llm_extract
    if mode == "stub":
        return reasoning._stub_generate, None, None
    raise RuntimeError("COMMERCIAL_REASONER_LLM invalido")


def _secret() -> str:
    s = os.environ.get("LATE_WEBHOOK_SECRET")
    if not s:  # fail-closed: sem segredo, nao assina nada
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="LATE_WEBHOOK_SECRET ausente",
        )
    return s


def _ingress_secrets() -> tuple[str, ...]:
    configured = os.environ.get("LATE_ENGINE_INGRESS_SECRETS")
    secrets = tuple(secret.strip() for secret in configured.split(",") if secret.strip()) if configured else ()
    if not secrets:
        legacy = os.environ.get("LATE_ENGINE_INGRESS_SECRET")
        secrets = (legacy,) if legacy else ()
    if not secrets:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="segredo de ingresso ausente",
        )
    return secrets


def _verify_ingress_signature(request: Request, raw: bytearray) -> None:
    values = request.headers.getlist("webhook-signature")
    if len(values) != 1:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="assinatura ausente ou duplicada")
    try:
        received = base64.b64decode(values[0], validate=True)
    except (ValueError, binascii.Error):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="assinatura invalida") from None
    if not any(
        hmac.compare_digest(received, hmac.new(secret.encode("utf-8"), raw, hashlib.sha256).digest())
        for secret in _ingress_secrets()
    ):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="assinatura invalida")


async def _deliver(raw: bytes, sig: str) -> None:
    url = os.environ.get("LATE_WEBHOOK_URL")
    if not url:  # LATE receiver ainda nao existe (Fase 0) - no-op
        return
    try:
        async with asyncio.timeout(CALLBACK_TIMEOUT_SECONDS), httpx.AsyncClient(
            timeout=CALLBACK_TIMEOUT_SECONDS
        ) as client:
            response = await client.post(
                url,
                content=raw,
                headers={"content-type": "application/json", "x-webhook-signature": sig},
            )
            if not response.is_success:
                logger.warning("callback recusado status=%d", response.status_code)
    except (TimeoutError, httpx.RequestError):
        logger.warning("callback indisponivel")


async def _process(
    req: ReasonRequest,
    secret: str,
    generate: reasoning.GenerateFn,
    verify: reasoning.ReviewFn | None,
    extract: reasoning.ExtractFn | None = None,
) -> None:
    # reasoning.reason e sync (chamada HTTP ao LLM) -> threadpool, sem travar o loop.
    try:
        envelope = await asyncio.to_thread(reasoning.reason, req, generate, verify, extract)
        raw = serialize(envelope)
    except Exception:
        if req.qualification is None:
            raise
        # A valid v1 request must still obtain a scoped callback after a technical
        # failure. Do not log the exception or customer data and never resend a draft.
        logger.warning("qualification_turn_failed")
        envelope = build_envelope(
            req, response_text="Não tenho informação segura para responder agora.",
            technique=Technique.VOSS, outcome=Outcome.CONTINUE,
            knowledge_citations=[] if req.knowledge is not None else None,
        )
        raw = serialize(envelope)
    sig = sign(raw, secret)
    await _deliver(raw, sig)


@app.post("/reason", status_code=status.HTTP_202_ACCEPTED)
async def reason(request: Request, background: BackgroundTasks):
    raw = bytearray()
    try:
        async with asyncio.timeout(BODY_TIMEOUT_SECONDS):
            async for chunk in request.stream():
                if len(raw) + len(chunk) > MAX_REASON_BYTES:
                    raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail="corpo excede limite")
                raw.extend(chunk)
    except TimeoutError:
        raise HTTPException(status_code=status.HTTP_408_REQUEST_TIMEOUT, detail="prazo de leitura excedido") from None
    _verify_ingress_signature(request, raw)
    try:
        # Preserve the old parser for requests without v1. Duplicate keys in a
        # v1 JSON object would make the signed evidence ambiguous.
        duplicates = False

        def collect(pairs):
            nonlocal duplicates
            data = dict(pairs)
            duplicates = duplicates or len(data) != len(pairs)
            return data

        parsed = json.loads(raw, object_pairs_hook=collect)
        if isinstance(parsed, dict) and "qualification" in parsed:
            if duplicates:
                raise ValueError("duplicate JSON key")
            raw.decode("utf-8", errors="strict")
        req = ReasonRequest.model_validate_json(raw)
    except (ValidationError, ValueError, UnicodeError, RecursionError):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="payload invalido") from None
    secret = _secret()  # fail-closed cedo, antes de aceitar
    try:
        generate, verify, extract = _providers()
    except RuntimeError:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="provedor indisponivel") from None
    if req.playbook is None:
        # LEGACY_COMPAT_ALLOWED card=#2790 remove_by=2026-12-31: cada linha e uma chamada contavel.
        logger.warning("legacy_playbook_absent count=1")
    background.add_task(_process, req, secret, generate, verify, extract)
    return {
        "accepted": True,
        "correlation_token": req.correlation_token,
        "event_id": make_event_id(req.correlation_token),
    }


@app.get("/healthz")
async def healthz():
    return {"ok": True}
