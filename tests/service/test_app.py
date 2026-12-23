"""Smoke do endpoint /reason (camada HTTP stateless, stub Fase 0)."""
import asyncio
import base64
import hashlib
import hmac
import json
import uuid

import httpx
import pytest
from fastapi.testclient import TestClient

from commercial_reasoner.service.app import MAX_REASON_BYTES, app


def _client(monkeypatch, secret="s3cr3t"):
    monkeypatch.setenv("LATE_WEBHOOK_SECRET", secret)
    monkeypatch.setenv("LATE_ENGINE_INGRESS_SECRET", "ingress-secret")
    monkeypatch.delenv("LATE_WEBHOOK_URL", raising=False)  # sem receiver LATE ainda
    return TestClient(app), secret


def _payload(token=None):
    return {
        "correlation_token": token or str(uuid.uuid4()),
        "message": "tem desconto a vista?",
        "history": [{"role": "user", "text": "tem desconto a vista?"}],
        "grounded_facts": {"prices": [{"modality": "a vista", "value": 1200}]},
        "rapport": {"heat": "quente"},
        "stage": "closing",
    }


def _post(client, payload):
    raw = json.dumps(payload, separators=(",", ":")).encode()
    signature = base64.b64encode(hmac.new(b"ingress-secret", raw, hashlib.sha256).digest()).decode()
    return client.post("/reason", content=raw, headers={"Webhook-Signature": signature})


def test_reason_aceita_e_devolve_202_com_event_id(monkeypatch, caplog):
    client, _ = _client(monkeypatch)
    r = _post(client, _payload())
    assert r.status_code == 202
    assert "legacy_playbook_absent count=1" in caplog.text
    body = r.json()
    assert body["accepted"] is True
    assert body["correlation_token"]
    assert body["event_id"].startswith("commercial-reasoner:")


def test_reason_falha_fechado_sem_segredo(monkeypatch):
    client, _ = _client(monkeypatch)
    monkeypatch.delenv("LATE_WEBHOOK_SECRET")
    r = _post(client, _payload())
    assert r.status_code == 503  # fail-closed: sem segredo, nao assina
    assert r.json()["detail"] == "LATE_WEBHOOK_SECRET ausente"


def test_reason_falha_fechado_sem_segredo_de_ingresso(monkeypatch):
    client, _ = _client(monkeypatch)
    monkeypatch.delenv("LATE_ENGINE_INGRESS_SECRET")
    r = _post(client, _payload())
    assert r.status_code == 503


def test_reason_modo_llm_sem_credencial_falha_antes_de_aceitar(monkeypatch):
    client, _ = _client(monkeypatch)
    monkeypatch.setenv("COMMERCIAL_REASONER_LLM", "llm")
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    assert _post(client, _payload()).status_code == 503


def test_ingresso_tem_prazo_total_mesmo_com_corpo_fragmentado_e_ativo(monkeypatch):
    import commercial_reasoner.service.app as appmod

    monkeypatch.setattr(appmod, "BODY_TIMEOUT_SECONDS", 0.03)

    def unexpected(*args):
        pytest.fail("corpo incompleto chegou ao verificador de assinatura")

    monkeypatch.setattr(appmod, "_verify_ingress_signature", unexpected)
    sent = []

    async def fragments():
        for _ in range(100):
            sent.append(1)
            yield b"x"
            await asyncio.sleep(0.005)

    async def send():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            return await client.post("/reason", content=fragments())

    response = asyncio.run(send())
    assert response.status_code == 408
    assert 1 <= len(sent) < 100


def test_reason_rejeita_payload_malformado(monkeypatch):
    client, _ = _client(monkeypatch)
    r = _post(client, {"message": "faltou o token e o stage"})
    assert r.status_code == 422  # validacao estrita do schema


def test_webhook_entregue_com_assinatura_valida(monkeypatch):
    """Com LATE_WEBHOOK_URL setado, o webhook sai assinado sobre o rawBody."""
    captured = {}

    class _FakeAsyncClient:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, content=None, headers=None):
            captured["url"] = url
            captured["raw"] = content
            captured["sig"] = headers["x-webhook-signature"]
            return httpx.Response(200)

    import commercial_reasoner.service.app as appmod

    monkeypatch.setenv("LATE_WEBHOOK_SECRET", "s3cr3t")
    monkeypatch.setenv("LATE_ENGINE_INGRESS_SECRET", "ingress-secret")
    monkeypatch.setenv("LATE_WEBHOOK_URL", "https://late.local/webhook")
    monkeypatch.setattr(appmod.httpx, "AsyncClient", _FakeAsyncClient)

    client = TestClient(app)
    r = _post(client, _payload())
    assert r.status_code == 202
    # background task rodou e entregou
    assert captured["url"] == "https://late.local/webhook"
    expected = base64.b64encode(
        hmac.new(b"s3cr3t", captured["raw"], hashlib.sha256).digest()
    ).decode()
    assert captured["sig"] == expected  # HMAC sobre os bytes crus enviados (L58)


def test_reason_rejeita_assinatura_invalida_sem_task(monkeypatch):
    client, _ = _client(monkeypatch)
    r = client.post("/reason", json=_payload(), headers={"Webhook-Signature": "invalida"})
    assert r.status_code == 401


def test_reason_rejeita_corpo_acima_do_limite_antes_da_assinatura(monkeypatch):
    client, _ = _client(monkeypatch)
    r = client.post("/reason", content=b"x" * (MAX_REASON_BYTES + 1))
    assert r.status_code == 413


def test_reason_aceita_chave_anterior_na_janela_de_rotacao(monkeypatch):
    client, _ = _client(monkeypatch)
    monkeypatch.setenv("LATE_ENGINE_INGRESS_SECRETS", "nova, anterior")
    raw = json.dumps(_payload(), separators=(",", ":")).encode()
    signature = base64.b64encode(hmac.new(b"anterior", raw, hashlib.sha256).digest()).decode()
    assert client.post("/reason", content=raw, headers={"Webhook-Signature": signature}).status_code == 202


def test_reason_rejeita_schema_estrito_sem_task(monkeypatch):
    client, _ = _client(monkeypatch)
    payload = _payload()
    payload["grounded_facts"]["prices"][0]["injected"] = True
    assert _post(client, payload).status_code == 422


def test_reason_rejeita_token_e_rapport_fora_do_contrato(monkeypatch):
    client, _ = _client(monkeypatch)
    payload = _payload(token="nao-e-uuid")
    assert _post(client, payload).status_code == 422
    payload = _payload()
    payload["rapport"] = {"a": {"b": {"c": {"d": 1}}}}
    assert _post(client, payload).status_code == 422


def test_playbook_assinado_chega_ao_prompt_sem_arquivo_global(monkeypatch, tmp_path, caplog):
    import commercial_reasoner.service.app as appmod
    from commercial_reasoner.service.contract import Outcome, Technique, build_envelope
    from commercial_reasoner.service.llm import build_system_prompt

    global_file = tmp_path / "global.md"
    global_file.write_text("REGRA GLOBAL NAO USAR", encoding="utf-8")
    monkeypatch.setenv("LLM_PLAYBOOK_PATH", str(global_file))
    client, _ = _client(monkeypatch)
    captured = {}

    def fake_reason(req, _generate, _verify, _extract=None):
        captured["prompt"] = build_system_prompt(req)
        return build_envelope(req, response_text="Olá.", technique=Technique.VOSS, outcome=Outcome.CONTINUE)

    monkeypatch.setattr(appmod.reasoning, "reason", fake_reason)
    payload = _payload()
    payload["playbook"] = "Use perguntas curtas para o Instituto ExemploVet."
    assert _post(client, payload).status_code == 202
    assert "legacy_playbook_absent count=1" not in caplog.text
    assert payload["playbook"] in captured["prompt"]
    assert "REGRA GLOBAL NAO USAR" not in captured["prompt"]
    assert '"value": 1200' in captured["prompt"]


def test_playbook_invalido_retorna_422_antes_da_task(monkeypatch):
    client, _ = _client(monkeypatch)
    for value in (None, 7, "é" * 1025):
        payload = _payload()
        payload["playbook"] = value
        assert _post(client, payload).status_code == 422


def test_corpo_assinado_valido_acima_de_48_kib_retorna_413(monkeypatch):
    client, _ = _client(monkeypatch)
    payload = _payload()
    payload["playbook"] = "é" * 1024
    payload["message"] = "á" * 4096
    payload["history"] = [{"role": "user", "text": "ç" * 1000}] * 20
    assert len(json.dumps(payload, separators=(",", ":")).encode()) > 48 * 1024
    assert _post(client, payload).status_code == 413


def _contact_context():
    # Fixture ficticia da SPEC LATE 2026-12-12 (#5826).
    return {
        "crm": {
            "status": "ok",
            "opportunities": [{
                "pipeline": "Cursos", "stage": "Proposta enviada", "closed": False,
                "course": "Auxiliar Veterinário", "payment": "pending",
                "created_on": "2026-11-30", "updated_on": "2026-12-10",
            }],
        },
        "other_conversations": [{
            "channel": "WABA - Clínica", "sector": None, "last_activity_on": "2026-10-02",
            "turns": [{"role": "user", "text": "meu gato precisa de vacina"}],
        }],
    }


def test_contact_context_valido_e_corpo_entre_16_e_48_kib_sao_aceitos(monkeypatch):
    client, _ = _client(monkeypatch)
    payload = _payload()
    payload["playbook"] = ""
    payload["contact_context"] = _contact_context()
    payload["history"] = [{"role": "user", "text": "ç" * 1000}] * 5
    assert len(json.dumps(payload, separators=(",", ":")).encode()) > 16 * 1024
    assert _post(client, payload).status_code == 202
    payload["contact_context"]["crm"] = {"status": "unavailable", "opportunities": []}
    payload["contact_context"]["other_conversations"] = []
    assert _post(client, payload).status_code == 202


@pytest.mark.parametrize("mutate", [
    lambda c: c.update(extra=1),
    lambda c: c["crm"]["opportunities"][0].update(amount=1200),
    lambda c: c["crm"]["opportunities"][0].update(payment="refunded"),
    lambda c: c["crm"]["opportunities"][0].update(created_on="2026-13-01"),
    lambda c: c["crm"]["opportunities"][0].update(updated_on="2026-12-10T00:00:00"),
    lambda c: c["crm"]["opportunities"][0].update(closed="false"),
    lambda c: c["crm"]["opportunities"][0].update(stage="x" * 81),
    lambda c: c["crm"]["opportunities"][0].update(course=""),
    lambda c: c["crm"]["opportunities"][0].pop("course"),
    lambda c: c["crm"].update(opportunities=c["crm"]["opportunities"] * 11),
    lambda c: c["crm"].update(status="unavailable"),
    lambda c: c["other_conversations"][0].update(turns=[]),
    lambda c: c["other_conversations"][0].update(turns=[{"role": "bot", "text": "oi"}] * 9),
    lambda c: c["other_conversations"][0].update(channel=""),
    lambda c: c.update(other_conversations=c["other_conversations"] * 6),
    lambda c: c.pop("crm"),
])
def test_contact_context_fora_do_contrato_retorna_422(monkeypatch, mutate):
    client, _ = _client(monkeypatch)
    payload = _payload()
    payload["contact_context"] = _contact_context()
    mutate(payload["contact_context"])
    assert _post(client, payload).status_code == 422


def test_contact_context_null_equivale_a_ausente(monkeypatch):
    client, _ = _client(monkeypatch)
    payload = _payload()
    payload["contact_context"] = None
    assert _post(client, payload).status_code == 202


def test_ingresso_interrompe_stream_acima_do_limite_sem_criar_callback(monkeypatch):
    import commercial_reasoner.service.app as appmod

    monkeypatch.setenv("LATE_ENGINE_INGRESS_SECRETS", "test-ingress")
    monkeypatch.setenv("LATE_WEBHOOK_SECRET", "test-callback")
    monkeypatch.setenv("COMMERCIAL_REASONER_LLM", "stub")
    deliveries = []

    async def capture(raw, signature):
        deliveries.append(raw)

    monkeypatch.setattr(appmod, "_deliver", capture)
    payload = _payload()
    payload["playbook"] = ""
    raw = json.dumps(payload).encode().ljust(MAX_REASON_BYTES)
    signature = base64.b64encode(hmac.digest(b"test-ingress", raw, "sha256")).decode()

    async def at_limit():
        yield raw[:256]
        yield raw[256:]

    async def over_limit():
        yield raw
        yield b" "
        raise AssertionError("o corpo restante foi consumido depois do limite")

    async def request_bodies():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            headers = {"Webhook-Signature": signature}
            accepted = await client.post("/reason", content=at_limit(), headers=headers)
            rejected = await client.post("/reason", content=over_limit(), headers=headers)
        return accepted, rejected

    accepted, rejected = asyncio.run(request_bodies())
    assert accepted.status_code == 202
    assert rejected.status_code == 413
    assert len(deliveries) == 1


@pytest.mark.parametrize(
    ("generated", "outcome", "expected_text"),
    [
        ({"response_text": "Consigo por R$ 789."}, "escalate", "Vou encaminhar para a equipe."),
        ({"response_text": "", "outcome": "escalate"}, "escalate", "Vou encaminhar para a equipe."),
        ({"response_text": "Texto do modelo.", "outcome": "escalate"}, "escalate", "Vou encaminhar para a equipe."),
        ({"response_text": "Qual curso você procura?"}, "continue", "Qual curso você procura?"),
        ({"response_text": "Obrigada!", "outcome": "close"}, "close", "Obrigada!"),
    ],
)
def test_webhook_preserva_somente_texto_despachavel(monkeypatch, generated, outcome, expected_text):
    import commercial_reasoner.service.app as appmod
    from commercial_reasoner.service.contract import sign

    client, callback_secret = _client(monkeypatch)
    captured = []

    async def capture(raw, signature):
        captured.append((raw, signature))

    monkeypatch.setattr(appmod, "_deliver", capture)
    monkeypatch.setattr(appmod, "_providers", lambda: (lambda _req: generated, None, None))
    response = _post(client, _payload())
    assert response.status_code == 202
    [(raw, signature)] = captured
    body = json.loads(raw)
    assert signature == sign(raw, callback_secret)
    assert body["response_text"] == expected_text
    assert body["outcome"] == outcome
    assert body["event_id"] == response.json()["event_id"]


def test_modo_llm_reprova_rascunho_e_entrega_somente_fallback(monkeypatch):
    import commercial_reasoner.service.app as appmod
    from commercial_reasoner.service import llm

    client, _ = _client(monkeypatch)
    monkeypatch.setenv("COMMERCIAL_REASONER_LLM", "llm")
    monkeypatch.setenv("LLM_API_KEY", "test")
    callback = []
    alternation = []

    async def fake_provider(_req, messages, *, temperature, max_tokens, time_limit=None, role="basic"):
        is_review = time_limit is not None
        alternation.append(is_review)
        if is_review:
            payload = json.loads(messages[1]["content"])
            assert payload["draft"] == "Você terá atendimento individual todos os dias."
            return '{"supported": false, "asks_goal": false}'
        return '{"response_text": "Você terá atendimento individual todos os dias.", "outcome": "continue"}'

    async def capture(raw, _signature):
        callback.append(json.loads(raw))

    monkeypatch.setattr(llm, "_provider_request", fake_provider)
    monkeypatch.setattr(appmod, "_deliver", capture)
    payload = _payload()
    payload["grounded_facts"] = {}
    payload["message"] = "Tenho medo de começar do zero."
    assert _post(client, payload).status_code == 202
    assert alternation == [False, True, False, True]
    envelope, = callback
    assert envelope["response_text"] == "Preciso confirmar esse detalhe com a equipe."
    assert envelope["outcome"] == "continue"
    assert envelope["commitment_category"] == "outro"


@pytest.mark.parametrize("extension", [
    {},
    {"commercial_state": {"interest": {"course": "Auxiliar Veterinário"}, "facts": []}, "knowledge": []},
])
def test_falha_tecnica_no_turno_legado_ainda_entrega_o_encaminhamento(monkeypatch, caplog, extension):
    import commercial_reasoner.service.app as appmod
    from commercial_reasoner.service.llm import parse_structured

    client, _ = _client(monkeypatch)
    callback = []

    async def capture(raw, _signature):
        callback.append(json.loads(raw))

    def broken_emoji(_req):
        # O modelo cortou um emoji ao meio: a metade do par UTF-16 nao pode ser serializada.
        return parse_structured('{"response_text": "Oi, tudo bem? \\ud83d", "outcome": "continue"}')

    monkeypatch.setattr(appmod, "_deliver", capture)
    monkeypatch.setattr(appmod, "_providers", lambda: (broken_emoji, None, None))
    payload = _payload() | extension
    assert _post(client, payload).status_code == 202
    envelope, = callback
    assert envelope["outcome"] == "escalate"
    assert envelope["response_text"] == "Vou encaminhar para a equipe."
    assert envelope["rapport"] == payload["rapport"]
    assert envelope.get("state_update") == ({"set": [], "clear": []} if extension else None)
    assert ("pending" in envelope) == ("knowledge_citations" in envelope) == bool(extension)
    # O log aponta o turno e a causa, nunca a fala.
    assert payload["correlation_token"] in caplog.text
    assert "UnicodeEncodeError" in caplog.text
    assert "tudo bem" not in caplog.text


def test_prazo_do_provedor_conta_a_espera_por_uma_thread(monkeypatch):
    import time
    from concurrent.futures import ThreadPoolExecutor

    import commercial_reasoner.service.app as appmod
    from commercial_reasoner.service.contract import ReasonRequest
    from commercial_reasoner.service.llm import LLM_TIMEOUT_SECONDS

    remaining = []

    async def ignore(_raw, _signature):
        pass

    def slow(req):
        remaining.append(req._provider_deadline - time.monotonic())
        time.sleep(0.3)
        return {"response_text": "Oi."}

    async def two_turns_one_thread():
        req = ReasonRequest.model_validate(_payload())
        await asyncio.gather(*(appmod._process(req.model_copy(), "s", slow, None) for _ in range(2)))

    monkeypatch.setattr(appmod, "_deliver", ignore)
    monkeypatch.setattr(appmod, "_TURN_THREADS", ThreadPoolExecutor(1))
    asyncio.run(two_turns_one_thread())
    first, second = remaining
    assert first <= LLM_TIMEOUT_SECONDS
    assert first - second >= 0.1  # o tempo na fila saiu do orcamento do segundo turno


def test_turnos_em_andamento_nao_seguram_o_dns_do_callback(monkeypatch):
    """A resolucao de nomes do asyncio usa o executor padrao: se os turnos o ocupam, a
    entrega de uma resposta ja pronta expira na fila e o callback se perde."""
    import threading
    from concurrent.futures import ThreadPoolExecutor

    import commercial_reasoner.service.app as appmod
    from commercial_reasoner.service.contract import ReasonRequest

    release = threading.Event()

    async def ignore(_raw, _signature):
        pass

    def busy(_req):
        release.wait(5)
        return {"response_text": "Oi."}

    async def resolve_during_a_turn():
        loop = asyncio.get_running_loop()
        loop.set_default_executor(ThreadPoolExecutor(1))
        turn = asyncio.create_task(appmod._process(ReasonRequest.model_validate(_payload()), "s", busy, None))
        await asyncio.sleep(0.05)
        try:
            return await asyncio.wait_for(loop.getaddrinfo("localhost", 80), 1)
        finally:
            release.set()
            await turn

    monkeypatch.setattr(appmod, "_deliver", ignore)
    assert asyncio.run(resolve_during_a_turn())


@pytest.mark.parametrize("failure", ["status=401", "indisponivel"])
def test_callback_perdido_e_registrado_com_o_turno(monkeypatch, caplog, failure):
    client, _ = _client(monkeypatch)
    monkeypatch.setenv("LATE_WEBHOOK_URL", "https://late.local/webhook")

    async def post(self, url, **kwargs):
        if failure == "indisponivel":
            raise httpx.ConnectError("sem rota")
        return httpx.Response(401)

    monkeypatch.setattr("commercial_reasoner.service.app.CALLBACK_WAITS", (0,))
    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    payload = _payload()
    assert _post(client, payload).status_code == 202
    line, = [r.getMessage() for r in caplog.records if "callback" in r.getMessage()]
    assert failure in line and payload["correlation_token"] in line


@pytest.mark.parametrize(("answers", "sent"), [
    ([503, 200], 2),  # o LATE responde 503 + Retry-After quando a run esta ocupada
    ([httpx.ConnectError("reiniciando"), 429, 200], 3),
    ([401], 1),  # recusa definitiva nao se repete
    ([503] * 4, 4),
])
def test_callback_repete_falha_transitoria_dentro_do_prazo(monkeypatch, answers, sent):
    import commercial_reasoner.service.app as appmod

    posts = []

    async def post(self, url, **kwargs):
        answer = answers[len(posts)]
        posts.append((kwargs["content"], kwargs["headers"]["x-webhook-signature"]))
        if isinstance(answer, Exception):
            raise answer
        return httpx.Response(answer)

    monkeypatch.setenv("LATE_WEBHOOK_URL", "https://late.local/webhook")
    monkeypatch.setattr(appmod, "CALLBACK_WAITS", (0, 0, 0, 0))
    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    failure = asyncio.run(appmod._deliver(b"{}", "assinatura"))
    assert failure == (None if answers[-1] == 200 else f"callback recusado status={answers[-1]}")
    assert posts == [(b"{}", "assinatura")] * sent  # mesmos bytes: o LATE deduplica pelo event_id


def test_esperas_do_callback_cabem_no_prazo_do_contrato():
    import commercial_reasoner.service.app as appmod

    assert sum(appmod.CALLBACK_WAITS) < appmod.CALLBACK_TIMEOUT_SECONDS


@pytest.mark.parametrize("url", ["", "http://[::1"])
def test_url_de_callback_ausente_ou_invalida_aparece_no_log(monkeypatch, caplog, url):
    client, _ = _client(monkeypatch)
    monkeypatch.setenv("LATE_WEBHOOK_URL", url)
    payload = _payload()
    assert _post(client, payload).status_code == 202
    line, = [r.getMessage() for r in caplog.records if "callback" in r.getMessage()]
    assert payload["correlation_token"] in line


@pytest.mark.parametrize("token", ["\n" + "a" * 31, "a" * 31 + " ", "a_" * 15 + "aa"])
def test_token_que_forjaria_linha_de_log_nao_e_uuid(monkeypatch, token):
    client, _ = _client(monkeypatch)
    assert _post(client, _payload(token=token)).status_code == 422
