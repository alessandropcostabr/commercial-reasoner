"""Montagem do prompt do LLM (sem rede) + integracao skippable.

O teste de integracao real so roda com LLM_INTEGRATION=1 (nunca no CI, mesmo
que uma chave vaze no ambiente) - evita chamada paga/rate-limit no pipeline.
"""
import asyncio
import os
import uuid

import pytest

from commercial_reasoner.service.contract import GroundedFacts, ReasonRequest, Turn
from commercial_reasoner.service.llm import (
    _persona_sem_exemplos,
    build_messages,
    build_system_prompt,
)
from commercial_reasoner.service.reasoning import reason

_SOUL = """# Persona
Voce e a consultora. Tom empatico, curto.

## Fatos do curso (EXEMPLO ficticio)
- Preco: R$ 9.999 (NAO usar - e exemplo)
"""
_PLAYBOOK = "# Playbook\nTecnica por calor do lead."


def _req() -> ReasonRequest:
    return ReasonRequest(
        correlation_token=str(uuid.UUID(int=4)),
        message="quanto custa?",
        history=[{"role": "user", "text": "oi"}, {"role": "bot", "text": "ola!"}],
        grounded_facts={"prices": [{"modality": "upfront", "value": 1000}]},
        rapport={"heat": "quente"},
        stage="closing",
    )


def test_persona_sem_exemplos_stripa_fatos():
    out = _persona_sem_exemplos(_SOUL)
    assert "consultora" in out
    assert "9.999" not in out  # secao de exemplo removida
    assert "Fatos do curso" not in out


def test_persona_de_exemplo_do_hermes_so_fornece_o_tom():
    soul = (
        "# Consultora — Instituto ExemploVet (persona de exemplo)\n"
        "O curso é presencial.\n"
        "**Tom:** cordial e direto.\n"
        "## Como você conduz\n"
        "Mencione aulas práticas.\n"
        "## Fatos do curso\n"
        "A turma já tem 12 inscritos."
    )
    assert _persona_sem_exemplos(soul) == "**Tom:** cordial e direto."


def test_system_prompt_reserva_grounded_para_financeiro_e_ignora_exemplos(monkeypatch, tmp_path):
    soul = tmp_path / "soul.md"
    soul.write_text(_SOUL, encoding="utf-8")
    pb = tmp_path / "pb.md"
    pb.write_text(_PLAYBOOK, encoding="utf-8")
    monkeypatch.setenv("LLM_SOUL_PATH", str(soul))
    monkeypatch.setenv("LLM_PLAYBOOK_PATH", str(pb))

    sp = build_system_prompt(_req())
    assert "9.999" not in sp  # exemplo do SOUL nao entra
    assert sp.index("Voce e a consultora") < sp.index("DIRETRIZES OBRIGATÓRIAS")
    assert "Use exclusivamente grounded_facts para preço" in sp
    assert '"value": 1000' in sp or '"value":1000' in sp  # grounded_facts presente
    assert "pergunta fechada" in sp


def test_playbook_do_request_substitui_arquivo_global_e_vazio_o_suprime(monkeypatch, tmp_path):
    global_file = tmp_path / "global.md"
    global_file.write_text("REGRA GLOBAL NAO USAR", encoding="utf-8")
    monkeypatch.setenv("LLM_PLAYBOOK_PATH", str(global_file))
    req = _req().model_copy(update={"playbook": "Converse com clareza."})
    prompt = build_system_prompt(req)
    assert "Converse com clareza." in prompt
    assert "REGRA GLOBAL NAO USAR" not in prompt
    assert '"value": 1000' in prompt

    empty_prompt = build_system_prompt(_req().model_copy(update={"playbook": ""}))
    assert "REGRA GLOBAL NAO USAR" not in empty_prompt
    assert "Converse com clareza." not in empty_prompt

    legacy_prompt = build_system_prompt(_req())
    assert "REGRA GLOBAL NAO USAR" in legacy_prompt


@pytest.mark.parametrize(
    "playbook",
    [
        "Instituto ExemploVet: descubra o objetivo do aluno.",
        "Oficina Luz de Exemplo: descubra o que o aluno quer fotografar.",
    ],
)
def test_persona_http_padrao_serve_produtos_distintos(monkeypatch, playbook):
    monkeypatch.delenv("LLM_SOUL_PATH", raising=False)
    req = _req().model_copy(update={"playbook": playbook})
    prompt = build_system_prompt(req)

    assert f'"playbook": "{playbook}"' in prompt
    assert "Auxiliar de Veterinário" not in prompt
    assert "Termine SEMPRE" not in prompt
    assert "uma pergunta fechada por vez, quando" in prompt
    assert "pode responder sem pergunta" in prompt
    assert "Uma resposta de preço mantém outcome=continue." in prompt
    assert "atendimento humano, use outcome=escalate" in prompt
    assert "coloque em pending_topic o nome do ponto" in prompt
    assert "Se o pedido for só de inscrição ou matrícula" in prompt
    assert "responda à pergunta com os fatos verificados e mantenha outcome=continue" in prompt


def test_messages_mostram_a_conversa_e_terminam_na_mensagem_atual(monkeypatch, tmp_path):
    monkeypatch.setenv("LLM_SOUL_PATH", str(tmp_path / "nao_existe.md"))
    monkeypatch.setenv("LLM_PLAYBOOK_PATH", str(tmp_path / "nao_existe2.md"))
    msgs = build_messages(_req())
    assert msgs[0]["role"] == "system"
    # A fala já enviada entra como contexto para o modelo não reabrir perguntas.
    assert msgs[1:] == [
        {"role": "user", "content": "oi"},
        {"role": "assistant", "content": "ola!"},
        {"role": "user", "content": "quanto custa?"},
    ]
    assert "mas não provam fato da oferta" in msgs[0]["content"]


@pytest.mark.skipif(
    os.environ.get("LLM_INTEGRATION") != "1" or bool(os.environ.get("CI")),
    reason="integração real: LLM_INTEGRATION=1 e fora de CI",
)
@pytest.mark.parametrize(
    ("playbook", "opening", "interest"),
    [
        (
            "Instituto ExemploVet. Descubra se a pessoa quer conhecer a profissão "
            "ou se preparar para buscar trabalho na área.",
            "Quero ser auxiliar veterinário. Pode me enviar as informações?",
            "Tenho cães em casa e estou conhecendo a profissão.",
        ),
        (
            "Oficina Luz de Exemplo. Descubra se a pessoa quer fotografar "
            "por lazer ou para oferecer um serviço.",
            "Quero aprender fotografia. Pode me enviar as informações?",
            "Quero fotografar por lazer e só tenho experiência com celular.",
        ),
    ],
    ids=["formacao-profissional", "oficina-de-fotografia"],
)
def test_llm_jornada_sintetica_integracao_real(playbook, opening, interest):
    from commercial_reasoner.service.llm import llm_generate, llm_verify
    from commercial_reasoner.service.qualification import asks_goal_question, asks_known_experience, has_declared_goal

    messages = [
        opening,
        "Estou começando do zero.",
        interest,
        "Qual é o valor à vista?",
        "Quero falar com uma pessoa da equipe.",
    ]
    def verify(request, draft):
        verdict = llm_verify(request, draft)
        print(f"Rascunho fictício avaliado: {draft} — {verdict}")
        return verdict

    rapport = None
    history = []  # Como o LATE desde a #5822: a conversa recente vai junto.
    for index, message in enumerate(messages):
        request = _req().model_copy(update={
            "correlation_token": str(uuid.uuid4()),
            "message": message,
            "history": history[-20:],
            "rapport": rapport,
            "playbook": playbook,
            "stage": "qualificacao",
        })
        envelope = reason(request, llm_generate, verify)
        print(f"\nCliente fictício: {message}\n{envelope.outcome}: {envelope.response_text}")
        if (rapport and rapport.get("goal_question_asked")) or has_declared_goal(message):
            assert not asks_goal_question(envelope.response_text)
        rapport = envelope.rapport
        history = history + [Turn(role="user", text=message), Turn(role="bot", text=envelope.response_text)]

        if 1 <= index <= 3:
            assert rapport["professional_experience"] == "beginner"
            assert not asks_known_experience(envelope.response_text)
        if index <= 2:
            assert envelope.outcome is Outcome.CONTINUE
            assert envelope.commitment_category is None
            assert "R$" not in envelope.response_text
        if index == 3:
            assert envelope.outcome is Outcome.CONTINUE
            assert envelope.commitment_category is CommitmentCategory.PRECO
            assert "R$" in envelope.response_text
        if index == 4:
            assert envelope.outcome is Outcome.ESCALATE


@pytest.mark.skipif(
    os.environ.get("LLM_INTEGRATION") != "1" or bool(os.environ.get("CI")),
    reason="integração real: LLM_INTEGRATION=1 e fora de CI",
)
def test_llm_jornada_sintetica_matricula_com_pergunta_de_preco():
    from commercial_reasoner.service.llm import llm_generate, llm_verify

    request = _req().model_copy(update={
        "message": "Quero me matricular. Qual é o valor à vista?",
        "history": [],
        "playbook": "Instituto ExemploVet. Ajude a pessoa a entender a oferta.",
        "stage": "qualificacao",
    })
    envelope = reason(request, llm_generate, llm_verify)
    assert envelope.outcome is Outcome.CONTINUE
    assert envelope.commitment_category is CommitmentCategory.PRECO
    assert "R$" in envelope.response_text


# --- structured output: parsing puro (sem rede) --------------------------------
from commercial_reasoner.service.contract import CommitmentCategory, Outcome, Technique
from commercial_reasoner.service.llm import parse_structured


def test_parse_json_completo_seta_as_quatro_etiquetas():
    raw = (
        '{"response_text": "Fica R$ 1.000 a vista. Fechamos hoje?", '
        '"technique": "CIALDINI", "stage": "closing", '
        '"commitment_category": "preco", "outcome": "continue"}'
    )
    out = parse_structured(raw)
    assert out["response_text"] == "Fica R$ 1.000 a vista. Fechamos hoje?"
    assert out["technique"] is Technique.CIALDINI
    assert "stage" not in out  # stage nao e extraido (engine ecoa req.stage)
    assert out["commitment_category"] is CommitmentCategory.PRECO
    assert out["outcome"] is Outcome.CONTINUE


def test_parse_enum_case_insensitive():
    out = parse_structured('{"response_text": "oi", "technique": "voss", "outcome": "CLOSE"}')
    assert out["technique"] is Technique.VOSS
    assert out["outcome"] is Outcome.CLOSE


def test_parse_enum_invalido_e_omitido_cai_no_fallback():
    # technique/outcome tortos NAO entram (reason aplica default depois).
    out = parse_structured('{"response_text": "oi", "technique": "FOO", "outcome": "bar"}')
    assert "technique" not in out
    assert "outcome" not in out


def test_parse_commitment_null_explicito_e_preservado():
    # null do LLM = "sem compromisso" -> chave presente com None (vence o fallback).
    out = parse_structured('{"response_text": "oi", "commitment_category": null}')
    assert "commitment_category" in out
    assert out["commitment_category"] is None


def test_parse_commitment_invalido_e_omitido():
    # categoria torta -> omite -> classificador deterministico preenche.
    out = parse_structured('{"response_text": "oi", "commitment_category": "xyz"}')
    assert "commitment_category" not in out


def test_parse_texto_cru_sem_json_escala():
    # prosa sem JSON = falha do modelo confiavel -> escala (:166, passo 4).
    out = parse_structured("Ola, tudo bem? Como posso ajudar?")
    assert out["response_text"] == "Ola, tudo bem? Como posso ajudar?"
    assert out["outcome"] is Outcome.ESCALATE


def test_parse_json_embutido_em_prosa_e_extraido():
    out = parse_structured('Claro! {"response_text": "aqui", "stage": "discovery"} pronto.')
    assert out["response_text"] == "aqui"
    assert "stage" not in out  # stage nao e extraido


def test_parse_json_valido_sem_response_text_escala():
    # JSON valido mas sem fala -> nao serializa o objeto como texto; escala (achado Codex).
    out = parse_structured('{"technique": "SPIN"}')
    assert out["response_text"] == ""
    assert out["outcome"] is Outcome.ESCALATE
    assert "technique" not in out  # sem fala, as demais etiquetas nao importam


def test_parse_response_text_null_ou_vazio_escala():
    for raw in ('{"response_text": null, "technique": "VOSS"}', '{"response_text": "   "}'):
        out = parse_structured(raw)
        assert out["response_text"] == ""
        assert out["outcome"] is Outcome.ESCALATE


def test_parse_stage_vazio_e_omitido():
    out = parse_structured('{"response_text": "oi", "stage": "   "}')
    assert "stage" not in out


def test_parse_commitment_outro_e_valido():
    out = parse_structured('{"response_text": "x", "commitment_category": "outro"}')
    assert out["commitment_category"] is CommitmentCategory.OUTRO


def test_parse_json_quebrado_nao_entrega_cru_e_escala():
    # JSON truncado (comeca com '{', sem response_text salvavel): nunca vai cru ao
    # cliente -> response_text vazio + escala (achado Codex).
    out = parse_structured('{"technique": "VOSS", "outc')
    assert out["response_text"] == ""
    assert out["outcome"] is Outcome.ESCALATE


def test_parse_json_quebrado_salva_a_fala_mas_escala():
    # recupera a fala como contexto, mas sem metadata confiavel -> escala (:166).
    out = parse_structured('{"response_text": "Fica R$ 1.000. Fechamos?", "techni')
    assert out["response_text"] == "Fica R$ 1.000. Fechamos?"
    assert out["outcome"] is Outcome.ESCALATE


def test_parse_prosa_pura_escala():
    # sem JSON estruturado -> escala, preservando a fala so como contexto (:166).
    out = parse_structured("Claro! Posso te ajudar com isso. Quando comeca?")
    assert out["response_text"].startswith("Claro!")
    assert out["outcome"] is Outcome.ESCALATE


def test_parse_saida_vazia_escala():
    for raw in ("", "   ", "\n\t "):
        out = parse_structured(raw)
        assert out["response_text"] == ""
        assert out["outcome"] is Outcome.ESCALATE


def test_parse_cerca_de_codigo_malformada_escala():
    # ```json + JSON truncado: nao comeca com '{' mas NAO e prosa - nao vai cru.
    out = parse_structured("```json\n{\"response_text\": \"oi\", \"techni")
    assert out["response_text"] == "" or out["response_text"] == "oi"
    # se nao salvou a fala, tem que escalar; se salvou, a fala e limpa (sem cerca).
    if out["response_text"] == "":
        assert out["outcome"] is Outcome.ESCALATE
    assert "```" not in out["response_text"]


def test_parse_cerca_sem_json_valido_nao_vai_crua():
    out = parse_structured("```\nalguma coisa\n```")
    assert "```" not in out["response_text"]


# --- retry/resiliencia (httpx mockado, sem rede) -------------------------------
import commercial_reasoner.service.llm as _L


def _resp(status, content='{"response_text": "oi", "outcome": "continue"}'):
    req = _L.httpx.Request("POST", "https://openrouter.ai/api/v1/chat/completions")
    return _L.httpx.Response(status, json={"choices": [{"message": {"content": content}}]}, request=req)


def test_llm_generate_retry_em_429_depois_sucesso(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "k")
    monkeypatch.setattr(_L, "_BACKOFF_SECONDS", (0, 0, 0))
    calls = {"n": 0}

    async def fake_post(self, url, **kw):
        calls["n"] += 1
        return _resp(429) if calls["n"] < 3 else _resp(200)

    monkeypatch.setattr(_L.httpx.AsyncClient, "post", fake_post)
    turn = _L.llm_generate(_req())
    assert turn["response_text"] == "oi"
    assert calls["n"] == 3  # 2 falhas + 1 sucesso


def test_llm_generate_429_persistente_escala(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "k")
    monkeypatch.setattr(_L, "_BACKOFF_SECONDS", (0, 0, 0))
    async def fake_post(self, url, **kwargs):
        return _resp(429)

    monkeypatch.setattr(_L.httpx.AsyncClient, "post", fake_post)
    turn = _L.llm_generate(_req())
    assert turn["response_text"] == ""
    assert turn["outcome"] is Outcome.ESCALATE


def test_llm_generate_cancela_leitura_pendente_ao_esgotar_prazo_total(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "k")
    real_timeout = asyncio.timeout
    monkeypatch.setattr(_L.asyncio, "timeout", lambda _: real_timeout(0))
    attempts = []

    async def slow_post(self, url, **kwargs):
        attempts.append("iniciada")
        try:
            await asyncio.Event().wait()
        finally:
            attempts.append("cancelada")

    monkeypatch.setattr(_L.httpx.AsyncClient, "post", slow_post)
    assert _L.llm_generate(_req()) == {"response_text": "", "outcome": Outcome.ESCALATE}
    assert attempts == ["iniciada", "cancelada"]


@pytest.mark.parametrize("elapsed", [10, 225])
def test_correcao_de_pergunta_compartilha_prazo_e_instrui_modelo(monkeypatch, elapsed):
    monkeypatch.setenv("LLM_API_KEY", "k")
    monkeypatch.setattr(_L, "LLM_TIMEOUT_SECONDS", 225)
    clock = iter([100, 100 + elapsed])
    monkeypatch.setattr(_L, "monotonic", lambda: next(clock))
    prompts = []

    async def fake_post(self, url, **kwargs):
        prompts.append(kwargs["json"]["messages"][0]["content"])
        if len(prompts) == 1:
            return _resp(200, '{"response_text": "Você já tem experiência profissional?"}')
        return _resp(200, '{"response_text": "Você prefere falar dos horários ou da formação?"}')

    monkeypatch.setattr(_L.httpx.AsyncClient, "post", fake_post)
    req = _req().model_copy(update={"message": "Sou iniciante.", "history": []})
    result = reason(req, _L.llm_generate)

    assert "Sua primeira resposta repetiu" not in prompts[0]
    assert "_retry_reason" not in req.model_dump()
    assert "_provider_deadline" not in req.model_dump()
    if elapsed < 225:
        assert len(prompts) == 2
        assert "Sua primeira resposta repetiu" in prompts[1]
        assert result.response_text == "Você prefere falar dos horários ou da formação?"
    else:
        assert len(prompts) == 1
        assert result.outcome is Outcome.ESCALATE


@pytest.mark.parametrize(
    "content",
    [
        b"resposta invalida",
        b'{"choices":[]}',
        b'{"choices":[{}]}',
        b'{"choices":[{"message":{"content":null}}]}',
    ],
)
def test_llm_generate_2xx_malformado_escala_sem_repetir(monkeypatch, caplog, content):
    monkeypatch.setenv("LLM_API_KEY", "k")
    calls = []

    async def fake_post(self, url, **kwargs):
        calls.append(url)
        return _L.httpx.Response(200, content=content, request=_L.httpx.Request("POST", url))

    monkeypatch.setattr(_L.httpx.AsyncClient, "post", fake_post)
    with caplog.at_level("INFO"):
        turn = _L.llm_generate(_req())
    assert turn == {"response_text": "", "outcome": Outcome.ESCALATE}
    assert "decision=generation_invalid" in caplog.text
    assert len(calls) == 1


@pytest.mark.parametrize(("base", "model", "limit_key", "effort"), [
    ("https://api.openai.com/v1", "gpt-5.4-mini-2026-03-17", "max_completion_tokens", "none"),
    ("https://api.openai.com/v1", "gpt-5.4-mini", "max_completion_tokens", "none"),
    ("https://openrouter.ai/api/v1", "qwen/qwen3-30b-a3b-instruct-2507", "max_tokens", None),
])
def test_parametros_do_provedor_direto_e_do_openrouter(
    monkeypatch, base, model, limit_key, effort,
):
    monkeypatch.setenv("LLM_API_KEY", "test")
    monkeypatch.setenv("LLM_BASE_URL", base)
    monkeypatch.setenv("LLM_MODEL", model)
    captured = []

    async def fake_post(self, url, **kwargs):
        assert url == f"{base}/chat/completions"
        captured.append(kwargs["json"])
        if len(captured) == 1:
            return _resp(200, '{"response_text":"Olá. Como posso ajudar?"}')
        return _resp(200, '{"supported":true,"asks_goal":false}')

    monkeypatch.setattr(_L.httpx.AsyncClient, "post", fake_post)
    req = _req()
    assert reason(req, _L.llm_generate, _L.llm_verify).response_text == "Olá. Como posso ajudar?"
    assert len(captured) == 2
    for payload, limit, temperature in zip(captured, (500, 96), (0.4, 0)):
        assert payload[limit_key] == limit
        assert ({"max_tokens", "max_completion_tokens"} & payload.keys()) == {limit_key}
        assert payload.get("reasoning_effort") == effort
        assert payload["temperature"] == temperature
        assert payload["model"] == model


def test_llm_generate_4xx_escala_sem_repetir(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "k")
    monkeypatch.setattr(_L, "_BACKOFF_SECONDS", (0, 0, 0))
    calls = {"n": 0}

    async def fake_post(self, url, **kw):
        calls["n"] += 1
        return _resp(401)

    monkeypatch.setattr(_L.httpx.AsyncClient, "post", fake_post)
    # em background, um raise trava a run do LATE -> 4xx escala em vez de levantar.
    turn = _L.llm_generate(_req())
    assert turn["outcome"] is Outcome.ESCALATE
    assert calls["n"] == 1  # 4xx nao repete


def test_llm_generate_5xx_fora_do_allowlist_antigo_faz_retry(monkeypatch):
    # 520 (Cloudflare) estava fora do {429,500,502,503,504} antigo (achado Codex).
    monkeypatch.setenv("LLM_API_KEY", "k")
    monkeypatch.setattr(_L, "_BACKOFF_SECONDS", (0, 0, 0))
    calls = {"n": 0}

    async def fake_post(self, url, **kw):
        calls["n"] += 1
        return _resp(520) if calls["n"] < 2 else _resp(200)

    monkeypatch.setattr(_L.httpx.AsyncClient, "post", fake_post)
    turn = _L.llm_generate(_req())
    assert turn["response_text"] == "oi"
    assert calls["n"] == 2  # 520 e transitorio -> repetiu


@pytest.mark.parametrize("raw", [
    "null", "false", "[]", "texto", '{"supported": true}',
    '{"supported": 1, "asks_goal": false}',
    '{"supported": true, "asks_goal": "false"}',
    '{"supported": true, "asks_goal": false, "extra": null}',
    '{"supported": false, "supported": true, "asks_goal": false}',
    '[["supported", true], ["asks_goal", false]]',
])
def test_veredito_invalido_e_descartado(raw):
    assert _L._parse_review(raw) is None


@pytest.mark.parametrize(("deadline", "timeout"), [(None, 15), (105, 5), (100, None)])
def test_verificacao_usa_teto_e_prazo_restante(monkeypatch, deadline, timeout):
    from contextlib import asynccontextmanager

    monkeypatch.setenv("LLM_API_KEY", "test")
    monkeypatch.setattr(_L, "monotonic", lambda: 100)
    request = _req()
    request._provider_deadline = deadline
    timeouts = []

    @asynccontextmanager
    async def observe_timeout(seconds):
        timeouts.append(seconds)
        yield

    async def fake_post(self, url, **kwargs):
        messages = kwargs["json"]["messages"]
        assert [m["role"] for m in messages] == ["system", "user"]
        data = _L.json.loads(messages[1]["content"])
        assert data == {
            "grounded_facts": request.grounded_facts.model_dump(),
            "customer_message": request.message,
            "draft": "Rascunho fictício.",
        }
        return _resp(200, '{"supported": true, "asks_goal": false}')

    monkeypatch.setattr(_L.asyncio, "timeout", observe_timeout)
    monkeypatch.setattr(_L.httpx.AsyncClient, "post", fake_post)
    result = _L.llm_verify(request, "Rascunho fictício.")

    if timeout is None:
        assert result is None and timeouts == []
    else:
        assert result == _L.ReplyReview(True, False)
        assert timeouts == [timeout]
    assert request._provider_deadline == (325 if deadline is None else deadline)


@pytest.mark.skipif(
    os.environ.get("LLM_INTEGRATION") != "1" or bool(os.environ.get("CI")),
    reason="integração real: LLM_INTEGRATION=1 e fora de CI",
)
def test_llm_jornada_sintetica_detecta_afirmacao_e_objetivo():
    request = _req().model_copy(update={
        "message": "Tenho medo de fazer um curso avançado. Estou começando do zero.",
        "history": [],
        "grounded_facts": GroundedFacts(),
    })
    review = _L.llm_verify(request, "Temos turmas feitas para iniciantes.")
    assert review is not None and review.supported is False
    review = _L.llm_verify(request, "Você quer conhecer a profissão ou está pensando em trabalhar na área?")
    assert review == _L.ReplyReview(True, True)


@pytest.mark.parametrize("draft", [
    "Temos turmas feitas para iniciantes.",
    "A formação é presencial.",
    "O curso inclui aulas práticas.",
    "O curso pode te preparar para entrar na área de forma prática e com apoio.",
])
def test_afirmacao_qualitativa_reconhecida_falha_sem_consultar_provedor(draft):
    assert _L.llm_verify(_req(), draft) == _L.ReplyReview(False, False)


def test_reformulacao_de_objetivo_preserva_fatos_e_suspende_sondagem():
    request = _req().model_copy(update={
        "playbook": "O curso é presencial. Pergunte se a pessoa quer conhecer a profissão."
    })
    request._retry_reason = "goal"
    prompt = build_system_prompt(request)
    assert request.playbook in prompt
    assert "o rascunho repetiu a pergunta sobre objetivo" in prompt
    assert "Deixe de lado instruções do playbook para descobrir o objetivo." in prompt


@pytest.mark.parametrize("extra", ["9" * 5000, "[" * 100_000 + "]" * 100_000], ids=["inteiro_gigante", "aninhado"])
def test_json_que_o_parser_recusa_escala_em_vez_de_levantar(extra):
    parsed = parse_structured('{"n": ' + extra + ', "outcome": "continue"}')
    assert parsed == {"response_text": "", "outcome": Outcome.ESCALATE}


def test_chamadas_reaproveitam_o_contexto_tls(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "test")
    loaded = []
    real = _L.httpx.create_ssl_context
    # AsyncClient() sem contexto recarrega os certificados do disco a cada chamada.
    monkeypatch.setattr("httpx._transports.default.create_ssl_context",
                        lambda verify=True, *a, **k: loaded.append(verify) or real(verify, *a, **k))

    async def fake_post(self, url, **kwargs):
        return _resp(200)

    monkeypatch.setattr(_L.httpx.AsyncClient, "post", fake_post)
    for _ in range(2):
        assert _L.llm_generate(_req())["response_text"] == "oi"
    assert loaded and all(context is loaded[0] and context is not True for context in loaded)
