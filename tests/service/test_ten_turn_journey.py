"""Jornada sintética de dez turnos (7 sem duração, 3 com a fonte 9001), sem LLM real.

O provedor é roteirizado pela fixture `tests/fixtures/journey-ten-turns.json`; geração, revisão,
guarda, citação, estado e pendência são os do CR. Texto, estado, citação e pendência são
verificados por funções separadas, cada uma com o seu teste de que sabe reprovar.
"""
import json
import re
import unicodedata
from pathlib import Path
from uuid import uuid4


from commercial_reasoner.service import llm
from commercial_reasoner.service.contract import ReasonRequest
from commercial_reasoner.service.reasoning import reason

FIXTURE = json.loads((Path(__file__).parent.parent / "fixtures" / "journey-ten-turns.json").read_text("utf-8"))
TURNS = FIXTURE["turns"]
TODAY = "2026-12-18"


def flat(value):
    return unicodedata.normalize("NFD", str(value).casefold()).encode("ascii", "ignore").decode()


def check_text(text, expect):
    """Só o texto entregue: o que precisa e o que não pode aparecer, mais os vícios gerais."""
    t = flat(text)
    issues = [f"falta {w!r}" for w in expect["text_all"] if w not in t]
    issues += [f"não deveria ter {w!r}" for w in expect["text_none"] if w in t]
    if re.search(r"r\$|\b(precos?|valores?|pagamento|parcelas?)\b", t):
        issues.append("preço sem pedido")
    if "preciso confirmar" in t or "nao consigo responder com seguranca" in t:
        issues.append("aviso genérico")
    if re.search(r"\b(vou|vamos|irei|iremos) (?:\w+ )?(confirmar|verificar|encaminhar)\b", t):
        issues.append("promessa sem responsável")
    return issues


def check_state(state_after, expect):
    """Só o estado comercial: a preferência esperada fica, e nenhuma escolha de turma é inventada."""
    values = " ".join(flat(f["value"]) for f in state_after if f["kind"] == "schedule_preference")
    issues = [f"preferência {w!r} ausente" for w in expect["state_has"] if w not in values]
    if any(f["kind"] == "class_choice" for f in state_after):
        issues.append("escolha de turma sem aceite")
    return issues


def check_citation(citations, expect):
    """Só a citação: os ids esperados, todos como suporte, e nada além."""
    got = [(c["id"], c["use"]) for c in citations or []]
    return [] if got == [(i, "support") for i in expect["citations"]] else [f"citações {got}"]


def check_pending(pending, expect):
    """Só a pendência: nenhuma quando há fonte ou quando a pergunta não é sobre dado faltante."""
    return [] if bool(pending) is expect["pending"] else [f"pendência {pending}"]


def _knowledge():
    return [FIXTURE["knowledge"]]


def _run_journey(monkeypatch):
    facts, history, results = [], [], []
    turn = {}

    async def provider(req, messages, **kwargs):
        last = messages[-1]["content"]
        if last == turn["message"]:
            result = {"response_text": turn["draft"], "outcome": "continue"}
            if turn.get("cite"):
                result["cited_item_ids"] = turn["cite"]
            return json.dumps(result)
        data = json.loads(last)
        if "items" in data and "draft" not in data:
            return json.dumps({"items": [{"id": i["id"], "on_topic": True} for i in data["items"]]})
        if "draft" in data and "customer_message" in data:
            return json.dumps({"supported": True, "asks_goal": False})
        if "draft" in data and "knowledge" in data:
            return json.dumps({"conflict": False, "item_ids": []})
        raise AssertionError(("requisição não prevista", list(data)))

    monkeypatch.setattr(llm, "_provider_request", provider)
    for entry in TURNS:
        turn.clear()
        turn.update(entry)
        req = ReasonRequest(
            correlation_token=str(uuid4()), message=entry["message"], playbook=FIXTURE["playbook"],
            stage="qualificacao", history=list(history), knowledge=_knowledge() if entry.get("with_source") else [],
            commercial_state={"interest": {"course": FIXTURE["course"]}, "facts": list(facts)})
        out = reason(req, llm.llm_generate, llm.llm_verify, lambda _r, e=entry: e.get("extract", []))
        update = out.state_update
        facts = [f for f in facts if f["kind"] not in update["clear"]]
        for fact in update["set"]:
            facts = [f for f in facts if f["kind"] != fact["kind"] or f["kind"] not in ("schedule_preference",)] + [fact]
        history += [{"role": "user", "text": entry["message"]}, {"role": "bot", "text": out.response_text}]
        results.append((entry, out, facts))
    return results


def test_fixture_has_ten_turns_seven_without_the_duration_source_and_three_with_it():
    assert len(TURNS) == 10
    assert sum(bool(t.get("with_source")) for t in TURNS) == 3
    assert [t["expect"]["citations"] for t in TURNS if t.get("with_source")] == [["9001"]] * 3


def test_ten_turn_journey_text_state_citation_and_pending_are_checked_apart(monkeypatch):
    results = _run_journey(monkeypatch)
    assert len(results) == 10
    for number, (entry, out, facts) in enumerate(results, 1):
        expect = entry["expect"]
        assert check_text(out.response_text, expect) == [], (number, "texto")
        assert check_state(facts, expect) == [], (number, "estado")
        assert check_citation(out.knowledge_citations, expect) == [], (number, "citação")
        assert check_pending(out.pending, expect) == [], (number, "pendência")


def test_each_check_fails_alone_when_only_its_own_part_is_wrong():
    expect = {"text_all": ["16 semanas"], "text_none": ["quarta"], "state_has": ["noite"], "citations": ["9001"], "pending": False}
    good = {"text": "O curso dura 16 semanas.", "state": [{"kind": "schedule_preference", "value": "prefere estudar à noite"}],
            "citations": [{"id": "9001", "use": "support"}], "pending": None}

    def run(**changes):
        d = {**good, **changes}
        return (check_text(d["text"], expect), check_state(d["state"], expect),
                check_citation(d["citations"], expect), check_pending(d["pending"], expect))

    assert run() == ([], [], [], [])
    assert [bool(x) for x in run(text="Dura 12 semanas, na quarta.")] == [True, False, False, False]
    assert [bool(x) for x in run(text="Temos preço promocional. 16 semanas.")] == [True, False, False, False]
    assert [bool(x) for x in run(state=[{"kind": "class_choice", "value": "sábado"}])] == [False, True, False, False]
    assert [bool(x) for x in run(citations=[])] == [False, False, True, False]
    assert [bool(x) for x in run(citations=[{"id": "9001", "use": "conflict"}])] == [False, False, True, False]
    assert [bool(x) for x in run(pending={"reason": "missing_source", "topic": "a duração"})] == [False, False, False, True]
