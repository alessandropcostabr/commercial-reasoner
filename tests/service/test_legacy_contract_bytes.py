"""Without the v1 key the callback keeps the previous contract byte for byte.

The digests were captured from master 70ed761 (before v1) with the same inputs,
fixed clock and fake provider. There is no service switch: v1 is opt-in per
request, so the absence of the key is the default and must not change a byte.
"""
import hashlib
import json
from datetime import datetime, timezone

import pytest

from commercial_reasoner.service import contract
from commercial_reasoner.service.contract import ReasonRequest, serialize, sign
from commercial_reasoner.service.reasoning import GeneratedTurn, ReplyReview, reason


class _Fixed(datetime):
    @classmethod
    def now(cls, tz=None):
        return datetime(2026, 12, 19, 12, 0, 0, tzinfo=timezone.utc)


STATE = {"interest": {"course": "Curso fictício"}, "facts": [
    {"kind": "schedule_preference", "value": "à noite", "source": "customer",
     "evidence": {"where": "current_conversation", "quote": "Prefiro à noite.", "on": "2026-12-01"}}]}
KNOWLEDGE = [{"id": "9001", "revision": "2026-12-01T12:00:00.000000Z",
              "question": "Quanto tempo dura o curso?", "answer": "Dura 16 semanas."}]
CASES = {
    "stub": ({"message": "Olá, quero informações.", "stage": "abertura"}, None),
    "state_knowledge": ({"message": "Quanto tempo dura o curso?", "stage": "qualificacao",
                         "commercial_state": STATE, "knowledge": KNOWLEDGE}, ("Dura 16 semanas.", True)),
    "missing_duration": ({"message": "Quanto tempo dura o curso?", "stage": "qualificacao",
                          "commercial_state": STATE, "knowledge": [], "playbook": ""}, ("Dura 10 semanas.", False)),
    "choice_status": ({"message": "Eu já escolhi alguma turma?", "stage": "qualificacao",
                       "commercial_state": STATE}, ("x", True)),
    "enrollment": ({"message": "Quero me matricular.", "stage": "fechamento"}, ("x", True)),
}
MASTER_70ED761 = {
    "stub": "d38a7884e98324acaf0c4c33da9012cb29ef7785ff2df481381dbc2bee765371",
    "state_knowledge": "f6025a8ebc505679a2a37c8de1dba1c408843d726805c0072cc331cece830163",
    "missing_duration": "84d0c45d8434b77831a7b086d2a49540471676f65bab8f6be4a521d8ed97a2f3",
    "choice_status": "bef5152f4814b3980612d9743d973fcfdc268dc0a424f9d653eacf69f311545b",
    "enrollment": "49301e9a431b6b364f93015d92daac9971bbf13566935dd965635ada55dc20da",
    "http": "e3740b316de40051c505940c0541e0db4108e724ff26b9dd07b4d135bc1e8f7a",
}


def _digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def legacy_bytes(name):
    body, fake = CASES[name]
    req = ReasonRequest.model_validate(
        {"correlation_token": "00000000-0000-0000-0000-%012d" % list(CASES).index(name), **body})
    if fake is None:
        return serialize(reason(req))
    draft, ok = fake
    return serialize(reason(req, lambda _r: GeneratedTurn(response_text=draft),
                            lambda *_: ReplyReview(ok, False), lambda _r: []))


def http_bytes(monkeypatch):
    import importlib
    from fastapi.testclient import TestClient

    module = importlib.import_module("commercial_reasoner.service.app")
    for name in ("COMMERCIAL_REASONER_LLM", "LLM_API_KEY", "LATE_ENGINE_INGRESS_SECRETS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("LATE_WEBHOOK_SECRET", "callback-secret")
    monkeypatch.setenv("LATE_ENGINE_INGRESS_SECRET", "ingress-secret")
    delivered = []

    async def deliver(raw, signature):
        delivered.append(raw + b"|" + signature.encode())

    monkeypatch.setattr(module, "_deliver", deliver)
    raw = json.dumps({"correlation_token": "00000000-0000-0000-0001-000000000001", "message": "Oi",
                      "stage": "abertura", "commercial_state": STATE, "knowledge": []},
                     ensure_ascii=False, separators=(",", ":")).encode()
    response = TestClient(module.app).post("/reason", content=raw,
                                           headers={"Webhook-Signature": sign(raw, "ingress-secret")})
    assert response.status_code == 202
    return delivered[0]


@pytest.fixture(autouse=True)
def fixed_clock(monkeypatch):
    monkeypatch.setattr(contract, "datetime", _Fixed)


@pytest.mark.parametrize("name", list(CASES))
def test_without_extension_callback_bytes_match_master(name):
    raw = legacy_bytes(name)
    assert b"qualification" not in raw
    assert _digest(raw) == MASTER_70ED761[name]


def test_without_extension_signed_http_callback_matches_master(monkeypatch):
    raw = http_bytes(monkeypatch)
    assert b"qualification" not in raw
    assert _digest(raw) == MASTER_70ED761["http"]
