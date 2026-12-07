"""Gerador de resposta via LLM OpenAI-compatible (default: OpenRouter).

Injetavel em reasoning.reason(generate=llm_generate) - troca so o "cerebro"; a
orquestracao (grounding + gate financeiro + envelope) continua no reasoning.py.

Provider-agnostico: qualquer endpoint OpenAI-compatible. Default aponta pro
OpenRouter - o mesmo provider que o engine ja usa.

Structured output (passo 3): o LLM devolve um objeto JSON com a fala E as
etiquetas (technique/stage/commitment_category/outcome). `parse_structured` (pura,
sem rede) valida com leniencia: etiqueta torta/faltando e OMITIDA -> cai no
fallback que ja existe no reasoning (classificador deterministico / default VOSS
/ continue / gate). JSON quebrado -> usa o texto cru como fala. Nada quebra.

Env:
- LLM_API_KEY   (obrig.) - valor da chave; so vai no header, NUNCA logado.
- LLM_BASE_URL  (default https://openrouter.ai/api/v1)
- LLM_MODEL     (default qwen/qwen3-30b-a3b-instruct-2507 - pago barato, JSON confiavel)
- LLM_SOUL_PATH (voz HTTP opcional) / LLM_PLAYBOOK_PATH (playbook legado)

Caveat de CUSTO: o default e um modelo PAGO (centavos por chamada), escolhido por
confiabilidade de JSON (passo 4). Modelos :free existem no OpenRouter mas dao 429
(rate/cota) e devolvem prosa - so p/ teste; aponte LLM_MODEL p/ um :free se quiser
custo zero, ciente do 429.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
from time import monotonic
from pathlib import Path
from typing import Any, Optional

import httpx

from .contract import CommitmentCategory, Outcome, ReasonRequest, Technique
from .reasoning import GeneratedTurn

_DEFAULT_BASE = "https://openrouter.ai/api/v1"
# Modelo de producao (passo 4): pago barato, JSON confiavel, bom pt-BR. Ainda
# sobrescrevivel por LLM_MODEL.
_DEFAULT_MODEL = "qwen/qwen3-30b-a3b-instruct-2507"

_BACKOFF_SECONDS = (0.5, 1.0, 2.0)  # 1 tentativa + 3 retries
LLM_TIMEOUT_SECONDS = 225  # 225 s + callback de 10 s dentro dos 300 s do nó LATE.


def _is_transient(status: int) -> bool:
    """429 + TODA a faixa 5xx (inclui 507/520/522/524 de CDN). Erro nao-transitorio
    (4xx) nao repete - e do request; escala em vez de levantar (achado Codex)."""
    return status == 429 or 500 <= status < 600

# SOUL.md traz uma secao de FATOS de EXEMPLO ficticios; os fatos reais vem do
# grounded_facts (por conta+setor). Remover a secao de exemplo evita o LLM
# confundir/citar numero ficticio como se fosse da conta.
_SOUL_EXAMPLES_MARKER = "## Fatos do curso"

_MISSING = object()  # distingue "etiqueta ausente/invalida" (omitir) de None (null do LLM).


def _read(path: Optional[str]) -> str:
    if not path:
        return ""
    p = Path(path)
    return p.read_text(encoding="utf-8") if p.exists() else ""


def _persona_sem_exemplos(soul: str) -> str:
    idx = soul.find(_SOUL_EXAMPLES_MARKER)
    return soul[:idx].rstrip() if idx != -1 else soul


def build_system_prompt(req: ReasonRequest) -> str:
    """Persona (SOUL, sem os fatos-exemplo) + playbook + FATOS da conta do payload.

    Testavel sem rede.
    """
    soul = _persona_sem_exemplos(_read(os.environ.get("LLM_SOUL_PATH")))
    # LEGACY_COMPAT_ALLOWED card=#2790 remove_by=2026-12-31: caller antigo
    # ainda omite playbook; string vazia do LATE novo suprime o arquivo global.
    playbook = req.playbook if req.playbook is not None else _read(os.environ.get("LLM_PLAYBOOK_PATH", "docs/PLAYBOOK.md"))
    facts = json.dumps(req.grounded_facts.model_dump(), ensure_ascii=False)
    rapport = json.dumps(req.rapport, ensure_ascii=False)
    retry_instruction = (
        "Sua primeira resposta repetiu a pergunta de experiência profissional. "
        "Gere uma resposta nova que trate o pedido atual. Se precisar esclarecer "
        "algo, pergunte sobre outro ponto que mude o próximo passo.\n"
        if req._qualification_retry else ""
    )
    return (
        f"{soul}\n\n{playbook}\n\n"
        "== DIRETRIZES OBRIGATÓRIAS DO ATENDIMENTO HTTP ==\n"
        "Use a persona para o tom e o playbook para a abordagem do produto, "
        "respeitando as regras a seguir. Escreva em português brasileiro, com "
        "palavras comuns, frases curtas e tom cordial. Ajuste o detalhe à dúvida "
        "apresentada.\n"
        "Em um primeiro contato vago, acolha e descubra o motivo do interesse "
        "antes de sugerir turma ou cotação. Na qualificação, retome o que a pessoa "
        "já informou. Quando o cliente esclarecer um ponto, avance para outro "
        "em vez de reformular o ponto respondido como pergunta. Faça uma pergunta "
        "fechada por vez, quando a resposta mudar o próximo passo. "
        "Quando já houver contexto suficiente, esclareça "
        "a objeção ou proponha o próximo passo disponível.\n"
        "Traga a cotação no fechamento ou se a pessoa perguntar diretamente "
        "sobre preço ou pagamento. Responda a pergunta direta antes de retomar "
        "a qualificação. Uma resposta de preço mantém outcome=continue. "
        "Com o próximo passo claro, pode responder sem pergunta. "
        "Só confirme uma ação comercial que tenha sido comprovadamente realizada. "
        "Use outcome=close apenas se a pessoa encerrar a conversa ou o atendimento "
        "estiver concluído. Quando a pessoa pedir atendimento humano, use outcome=escalate.\n"
        "== FATOS VERIFICADOS DA OFERTA ==\n"
        "Use EXCLUSIVAMENTE os fatos abaixo ao afirmar valores, condições ou "
        "características da oferta. Fatos da persona, do playbook e da mensagem "
        "do cliente não comprovam uma condição comercial. Para pontos sem fonte verificada, "
        "diga que precisa confirmar com a equipe, sem supor uma resposta. "
        "Ao acolher uma objeção, use o que a pessoa disse sem inventar turmas, "
        "características ou garantias. Um preço ausente não prova que varia por turma.\n"
        f"{facts}\n\n"
        f"Estágio da conversa: {req.stage}. Rapport: {rapport}.\n"
        "Se professional_experience for beginner ou experienced, a experiência "
        "profissional já foi confirmada pelo cliente. Use-a para adaptar a técnica "
        "sem repetir a pergunta sobre experiência. Contato pessoal com a área "
        "não estabelece experiência profissional.\n"
        f"{retry_instruction}"
        "Responda SO com um objeto JSON valido (nada fora dele), com estas chaves:\n"
        '{"response_text": "<fala final curta, natural e em pt-BR>", '
        '"technique": "<VOSS|CHALLENGER|CIALDINI|SPIN>", '
        '"commitment_category": <"preco"|"prazo"|"forma_pagamento"|"desconto"|"frete"|"outro"|null>, '
        '"outcome": "<continue|close|escalate>"}\n'
        "Use null em commitment_category se a fala NAO assume compromisso comercial. "
        "Faca NO MAXIMO um compromisso comercial por fala; se tocar mais de um, "
        "escolha em commitment_category o de MAIOR prioridade de aprovacao: "
        "desconto > preco > forma_pagamento > frete > prazo.\n"
        "O contrato atual não inclui um passo verificado de inscrição ou matrícula. "
        "Se o pedido for só de inscrição ou matrícula, encaminhe naquele turno "
        "com outcome=escalate. Se o pedido também trouxer uma pergunta sobre a oferta, "
        "responda à pergunta com os fatos verificados e mantenha outcome=continue. "
        "Um pedido explícito de atendimento humano continua sendo encaminhado."
    )


def build_messages(req: ReasonRequest) -> list[dict]:
    msgs: list[dict] = [{"role": "system", "content": build_system_prompt(req)}]
    for turn in req.history:
        # Fala passada do agente nunca e memoria reinjetavel: pode conter uma
        # cotacao alucinada. Os fatos autoritativos ja estao no system prompt.
        if turn.role == "user":
            msgs.append({"role": "user", "content": turn.text})
    msgs.append({"role": "user", "content": req.message})
    return msgs


def _extract_json(raw: str) -> Optional[dict]:
    """Primeiro objeto {...} do texto, parseado. None se nao houver/quebrar."""
    start = raw.find("{")
    end = raw.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        obj = json.loads(raw[start : end + 1])
    except json.JSONDecodeError:
        return None
    return obj if isinstance(obj, dict) else None


_RESPONSE_TEXT_RE = re.compile(r'"response_text"\s*:\s*"((?:[^"\\]|\\.)*)"')


def _salvage_response_text(raw: str) -> Optional[str]:
    """Tenta recuperar so o valor de response_text de um JSON quebrado."""
    m = _RESPONSE_TEXT_RE.search(raw)
    if not m:
        return None
    try:
        return json.loads(f'"{m.group(1)}"')  # desescapa via json
    except json.JSONDecodeError:
        return m.group(1)


def _coerce_enum(value: Any, enum_cls: type) -> Any:
    """Enum coagido (tolerante a caixa), None se o LLM mandou null, ou _MISSING
    se invalido/nao-string."""
    if value is None:
        return None
    if isinstance(value, str):
        for candidate in (value, value.strip().upper(), value.strip().lower()):
            try:
                return enum_cls(candidate)
            except ValueError:
                continue
    return _MISSING


def parse_structured(raw: str) -> dict:
    """Extrai os campos do envelope da saida do LLM (pura, sem rede).

    Regras (fail-safe encadeia no reasoning). So JSON limpo com fala usavel segue
    normal; qualquer outra saida escala (:166, passo 4 - modelo confiavel):
    - sem JSON estruturado (prosa, salvada de truncado, vazia, cercada) -> escala
      (outcome=escalate), preservando a fala recuperavel so como contexto.
    - JSON valido mas response_text faltando/null/vazio -> falha fechada
      (response_text="" + outcome=escalate); nunca serializa o objeto como fala.
    - technique/outcome inválidos ou null -> OMITIDOS (reason aplica default).
    - commitment_category: enum valido -> setado; null explicito -> None PRESERVADO
      (vence o classificador deterministico); invalido/ausente -> omitido (fallback).
    - `stage` NAO e extraido de proposito: a engine e stateless e nao e dona da
      FSM de estagios (o LATE e). A engine sempre ecoa o req.stage; o LLM nao
      opina sobre estagio (evita stage invalido - decisao do dono do repo).
    """
    data = _extract_json(raw)
    if data is None:
        # :166 (passo 4): com modelo JSON confiavel, QUALQUER saida sem JSON
        # estruturado limpo (prosa, salvada de truncado, vazia, cercada) e uma
        # FALHA do modelo -> escala (nao da pra estabelecer metadata de seguranca).
        # Preserva a fala recuperavel so como contexto (no escalate o LATE usa o
        # template seguro).
        salvaged = _salvage_response_text(raw)
        if salvaged:
            text = salvaged
        elif raw.strip() and "{" not in raw and "`" not in raw:
            text = raw
        else:
            text = ""
        return {"response_text": text, "outcome": Outcome.ESCALATE}

    out: dict = {}
    rt = data.get("response_text")
    if not (isinstance(rt, str) and rt.strip()):
        # JSON valido mas sem fala usavel (faltando/null/vazio): NAO entregar o
        # objeto serializado como texto ao cliente (achado Codex) - falha fechada,
        # escala. O _extract_json passou, entao o safeguard de JSON-quebrado nao
        # pega este caso; e o mesmo perigo por outro branch.
        return {"response_text": "", "outcome": Outcome.ESCALATE}
    out["response_text"] = rt

    tech = _coerce_enum(data.get("technique"), Technique)
    if tech is not _MISSING and tech is not None:
        out["technique"] = tech

    outcome = _coerce_enum(data.get("outcome"), Outcome)
    if outcome is not _MISSING and outcome is not None:
        out["outcome"] = outcome

    if "commitment_category" in data:
        cat = _coerce_enum(data["commitment_category"], CommitmentCategory)
        if cat is not _MISSING:  # inclui None (null explicito) - preservado de proposito
            out["commitment_category"] = cat

    return out


def llm_settings() -> tuple[str, str, str]:
    key = os.environ.get("LLM_API_KEY")
    if not key:  # fail-closed
        raise RuntimeError("LLM_API_KEY ausente")
    base = os.environ.get("LLM_BASE_URL", _DEFAULT_BASE)
    try:
        url = httpx.URL(base)
    except httpx.InvalidURL:
        raise RuntimeError("LLM_BASE_URL invalida") from None
    if url.scheme != "https" or not url.host:  # nunca mandar o bearer em cleartext
        raise RuntimeError("LLM_BASE_URL deve ser HTTPS")
    return key, base.rstrip("/"), os.environ.get("LLM_MODEL", _DEFAULT_MODEL)


def llm_generate(req: ReasonRequest) -> GeneratedTurn:
    return asyncio.run(_llm_generate(req))


async def _llm_generate(req: ReasonRequest) -> GeneratedTurn:
    now = monotonic()
    if req._provider_deadline is None:
        remaining = LLM_TIMEOUT_SECONDS
        req._provider_deadline = now + remaining
    else:
        remaining = req._provider_deadline - now
        if remaining <= 0:
            return GeneratedTurn(response_text="", outcome=Outcome.ESCALATE)
    key, base, model = llm_settings()
    payload = {
        "model": model,
        "messages": build_messages(req),
        "temperature": 0.4,
        "max_tokens": 500,
        "response_format": {"type": "json_object"},
    }
    headers = {"Authorization": f"Bearer {key}", "Accept": "application/json"}

    # Retry so em falha transitoria (429/5xx/timeout/conexao). Um erro do request
    # NUNCA levanta daqui: em background (o _process roda apos o 202), um raise
    # mata a task sem retry nem callback e trava a run do LATE - entao 4xx nao-
    # transitorio tambem ESCALA. Pre-checks de config (chave/HTTPS) ja levantaram
    # acima, de proposito (erro de deploy).
    try:
        async with asyncio.timeout(remaining), httpx.AsyncClient(timeout=90) as client:
            for attempt in range(len(_BACKOFF_SECONDS) + 1):
                try:
                    resp = await client.post(f"{base}/chat/completions", headers=headers, json=payload)
                    resp.raise_for_status()
                except httpx.HTTPStatusError as exc:
                    if not _is_transient(exc.response.status_code):
                        break  # 4xx -> escala (nao repete, nao levanta)
                except httpx.RequestError:
                    pass  # timeout/conexao -> transitorio
                else:
                    try:
                        text = resp.json()["choices"][0]["message"]["content"]
                    except (ValueError, KeyError, IndexError, TypeError):
                        break
                    if not isinstance(text, str):
                        break
                    return GeneratedTurn(**parse_structured(text.strip()))
                if attempt < len(_BACKOFF_SECONDS):
                    await asyncio.sleep(_BACKOFF_SECONDS[attempt])
    except TimeoutError:
        pass

    return GeneratedTurn(response_text="", outcome=Outcome.ESCALATE)
