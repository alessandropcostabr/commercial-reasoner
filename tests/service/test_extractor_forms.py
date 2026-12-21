"""Formas reais de resposta do extrator v1 (sintéticas, de falas fictícias), com o resultado esperado.

Cada item é validado sozinho: o item inválido sai e o resto da fala segue. O provedor é roteirizado
(extração, conferência aprovando tudo, geração e revisão); o resto do CR roda de verdade.
`tests/fixtures/extractor-forms.json` guarda as formas: uma forma nova entra ali, com o esperado.
"""
import json
from pathlib import Path

import pytest
from test_product_qualification import NIGHT, _opening, age_data, full, known_self, payload

from commercial_reasoner.service import llm
from commercial_reasoner.service.contract import ReasonRequest, serialize
from commercial_reasoner.service.reasoning import reason

FORMS = json.loads((Path(__file__).parent.parent / "fixtures" / "extractor-forms.json").read_text("utf-8"))
CONTEXTS = {
    "schedule": lambda m: known_self(m, [NIGHT]),
    "full": lambda m: full(m, intent=None),
    "mother": payload,
    "opening": _opening,
    "known": known_self,
    # Policy that collects age_eligible and not student_age, beneficiary not yet known.
    "age_eligible": lambda m: age_data("age_eligible", age=None, fit="unknown", schedule=None,
                                       beneficiary=False, message=m),
}


def _turn(monkeypatch, form):
    async def provider(_req, messages, **_kwargs):
        head = messages[0]["content"]
        if head.startswith("Extraia"):
            return json.dumps(form["raw"])
        if head.startswith("Revise a extração"):
            return '{"rejected":[],"kind_ok":true}'
        if head.startswith("Você verifica"):
            return '{"supported":true,"asks_goal":false}'
        return '{"response_text":"Entendi.","technique":"SPIN","outcome":"continue","commitment_category":null}'

    monkeypatch.setattr(llm, "_provider_request", provider)
    request = ReasonRequest.model_validate(CONTEXTS[form["context"]](form["message"]))
    out = json.loads(serialize(reason(request, llm.llm_generate, llm.llm_verify, llm.llm_extract)))
    update = out["qualification_update"]
    return {
        "changes": [c["id"] for c in update["changes"]],
        "state": [f["kind"] for f in out["state_update"]["set"]],
        "clear": out["state_update"]["clear"],
        "action": update["action"],
    }


@pytest.mark.parametrize("form", FORMS, ids=[f["name"] for f in FORMS])
def test_real_extractor_forms_keep_what_is_valid_and_drop_only_the_invalid_item(monkeypatch, form):
    assert _turn(monkeypatch, form) == form["expected"]
