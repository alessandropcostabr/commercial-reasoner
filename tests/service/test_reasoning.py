"""Fase 1 - loader + gate ligados no /reason: dinheiro errado -> escala."""
import uuid

import pytest

from commercial_reasoner.service.contract import CommitmentCategory, Outcome, ReasonRequest, Technique, Turn
from commercial_reasoner.service.qualification import asks_goal_question
from commercial_reasoner.service.reasoning import GeneratedTurn, ReplyReview, reason


TOKEN = str(uuid.UUID(int=3))


def _req(with_facts: bool = True) -> ReasonRequest:
    gf = (
        {"prices": [{"modality": "upfront", "value": 1000}], "other_numbers": [10]}
        if with_facts
        else {}
    )
    return ReasonRequest(
        correlation_token=TOKEN,
        message="quanto custa?",
        history=[],
        grounded_facts=gf,
        rapport={"heat": "quente"},
        stage="closing",
    )


def _gen(text: str, **extra):
    def g(_req):
        return GeneratedTurn(
            response_text=text,
            technique=Technique.CIALDINI,
            outcome=Outcome.CONTINUE,
            **extra,
        )

    return g


def test_gate_bloqueia_dinheiro_inventado_escala():
    env = reason(_req(), generate=_gen("Consigo fazer por R$ 1.500."))
    assert env.outcome is Outcome.ESCALATE  # 1500 nao confere -> escala


def test_gate_permite_dinheiro_correto_mantem_outcome():
    env = reason(_req(), generate=_gen("À vista fica R$ 1.000."))
    assert env.outcome is Outcome.CONTINUE  # 1000 confere upfront


def test_preco_no_playbook_nao_substitui_fato_canonico():
    req = _req().model_copy(update={"playbook": "Ofereça por R$ 1.500."})
    env = reason(req, generate=_gen("Consigo fazer por R$ 1.500."))
    assert env.outcome is Outcome.ESCALATE


def test_resposta_sem_dinheiro_continua():
    env = reason(_req(), generate=_gen("Quer que eu já reserve sua vaga?"))
    assert env.outcome is Outcome.CONTINUE


def test_grounded_facts_vazio_com_dinheiro_escala():
    # sem fatos da conta, qualquer valor financeiro nao confere -> escala.
    env = reason(_req(with_facts=False), generate=_gen("Fica R$ 1.000."))
    assert env.outcome is Outcome.ESCALATE


def test_stub_default_gera_envelope_valido_e_continua():
    env = reason(_req())  # gerador stub (sem dinheiro)
    assert env.correlation_token == TOKEN
    assert env.event_id.startswith("commercial-reasoner:")
    assert env.outcome is Outcome.CONTINUE


def test_commitment_category_deterministica_quando_gerador_omite():
    # gerador nao informa commitment_category -> classificador rotula pelo texto.
    env = reason(_req(), generate=_gen("À vista fica R$ 1.000."))
    assert env.commitment_category is CommitmentCategory.PRECO


def test_commitment_category_do_gerador_tem_prioridade():
    # gerador informa (structured output futuro) -> vence o deterministico.
    env = reason(
        _req(),
        generate=_gen("À vista fica R$ 1.000.", commitment_category=CommitmentCategory.DESCONTO),
    )
    assert env.commitment_category is CommitmentCategory.DESCONTO


def test_commitment_category_none_explicita_do_gerador_vence_heuristico():
    # gerador decide "sem compromisso" (None explicito) -> heuristico NAO sobrepoe,
    # mesmo com "desconto" no texto (achado Codex: presenca da chave, nao truthiness).
    env = reason(
        _req(),
        generate=_gen("Nao oferecemos desconto neste curso.", commitment_category=None),
    )
    assert env.commitment_category is None


def test_bant_e_calculado_so_da_fala_do_cliente():
    req = _req()
    req.history = [Turn(role="bot", text="Posso aprovar e preciso com urgencia.")]
    req.message = "Quero começar hoje, mas vou falar com meu marido sobre o valor."

    env = reason(req, generate=_gen("Quer que eu explique a turma?"))

    assert env.bant == {"budget": 10, "authority": 5, "need": 10, "timeline": 10}


def test_bant_explicito_do_gerador_tem_prioridade():
    env = reason(_req(), generate=_gen("Quer que eu explique a turma?", bant={"budget": 7}))
    assert env.bant == {"budget": 7}


def test_qualificacao_confirmada_avanca_e_nao_volta_a_perguntar_experiencia():
    first = _req().model_copy(update={"message": "Estou começando do zero na área.", "rapport": None})
    calls = []
    new_question = "Quer saber como são as aulas?"

    def answer_with_progress(current):
        assert current.rapport["professional_experience"] == "beginner"
        assert current.history == []
        calls.append(current._retry_reason)
        return GeneratedTurn(
            response_text=new_question if current._retry_reason
            else "Entendi. Você já tem experiência profissional ou está começando do zero?",
            technique=Technique.CHALLENGER if current._retry_reason else Technique.SPIN,
            outcome=Outcome.CONTINUE,
        )

    envelope = reason(first, generate=answer_with_progress)
    assert calls == [None, "experience"]
    assert envelope.rapport == {"professional_experience": "beginner"}
    assert envelope.response_text == new_question
    assert envelope.technique is Technique.CHALLENGER

    followup = first.model_copy(update={
        "message": "Tenho contato com animais em casa.", "rapport": envelope.rapport,
    })
    later = reason(followup, generate=answer_with_progress)
    assert later.rapport == envelope.rapport
    assert later.response_text == new_question

    repeats_again = reason(followup, generate=_gen("Você está começando do zero na área?"))
    assert repeats_again.outcome is Outcome.ESCALATE
    assert repeats_again.response_text == "Vou encaminhar para a equipe."


@pytest.mark.parametrize("outcome", [Outcome.CONTINUE, Outcome.CLOSE])
def test_correcao_da_pergunta_repetida_pode_responder_diretamente(outcome):
    request = _req().model_copy(update={
        "message": "Qual é o valor à vista?",
        "rapport": {"professional_experience": "beginner"},
    })
    calls = []

    def generate(current):
        calls.append(current._retry_reason)
        text = (
            "À vista fica R$ 1.000."
            if current._retry_reason
            else "Você já tem experiência profissional?"
        )
        return GeneratedTurn(response_text=text, outcome=outcome)

    envelope = reason(request, generate=generate)
    assert calls == [None, "experience"]
    assert envelope.outcome is outcome
    assert envelope.response_text == "À vista fica R$ 1.000."
    assert envelope.rapport == {"professional_experience": "beginner"}


def test_experiencia_usa_declaracao_explicita_e_preserva_cotacao_e_pergunta_nova():
    request = _req().model_copy(update={
        "message": "Já trabalho na área.",
        "rapport": {"professional_experience": "beginner", "heat": "quente"},
    })
    reply = "À vista fica R$ 1.000. Quer que eu explique as opções de pagamento?"
    envelope = reason(request, generate=_gen(reply, rapport={"heat": "quente"}))
    assert envelope.rapport == {"professional_experience": "experienced", "heat": "quente"}
    assert envelope.response_text == reply
    assert envelope.commitment_category is CommitmentCategory.PRECO
    assert envelope.outcome is Outcome.CONTINUE


def test_contato_com_animais_nao_confirma_experiencia_nem_fato_inventado_pelo_gerador():
    request = _req().model_copy(update={"message": "Tenho animais em casa.", "rapport": None})
    reply = "Você está começando do zero na área?"
    envelope = reason(request, generate=_gen(reply, rapport={"professional_experience": "experienced"}))
    assert "professional_experience" not in envelope.rapport
    assert envelope.response_text == reply


def test_pergunta_repetida_nao_desativa_escalacao_financeira():
    request = _req().model_copy(update={"message": "Começando do zero."})
    reply = "À vista fica R$ 1.500. Você está começando do zero?"
    envelope = reason(request, generate=_gen(reply))
    assert envelope.outcome is Outcome.ESCALATE
    assert envelope.response_text == "Vou encaminhar para a equipe."


def test_nova_geracao_passa_de_novo_pelo_gate_financeiro():
    request = _req().model_copy(update={"message": "Começando do zero."})

    def generate(current):
        if current._retry_reason:
            return _gen("Fica R$ 1.500. Quer conhecer as opções?")(current)
        return _gen("Você é iniciante?")(current)

    envelope = reason(request, generate=generate)
    assert envelope.outcome is Outcome.ESCALATE
    assert envelope.response_text == "Vou encaminhar para a equipe."


@pytest.mark.parametrize(("message", "expected"), [
    ("Já trabalho na área há cinco anos. Quero saber como funciona.", "experienced"),
    ("Estou começando do zero na área. Como funciona?", "beginner"),
    ("Se eu já trabalho na área, posso fazer o curso?", None),
    ("Já trabalho na área?", None),
    ("Já trabalho na área. Estou começando do zero.", None),
])
def test_captura_declaracao_no_meio_da_conversa_sem_inferir(message, expected):
    request = _req().model_copy(update={"message": message, "rapport": {"heat": "morno"}})
    envelope = reason(request, generate=_gen("Quer conhecer a formação?"))
    assert envelope.rapport.get("professional_experience") == expected


def test_pergunta_nova_pode_usar_experiencia_ja_confirmada():
    request = _req().model_copy(update={
        "message": "Pode me falar dos horários?",
        "rapport": {"professional_experience": "experienced"},
    })
    reply = "Como você já tem experiência profissional, prefere aulas noturnas?"
    envelope = reason(request, generate=_gen(reply))
    assert envelope.outcome is Outcome.CONTINUE
    assert envelope.response_text == reply


@pytest.mark.parametrize("confirmation", ["certo", "ou não", "né"])
def test_confirmacao_no_fim_ainda_repete_pergunta_de_experiencia(confirmation):
    request = _req().model_copy(update={"message": "Sou iniciante."})
    calls = []

    def generate(current):
        calls.append(current._retry_reason)
        return _gen(f"Você já tem experiência profissional, {confirmation}?")(current)

    envelope = reason(request, generate=generate)
    assert calls == [None, "experience"]
    assert envelope.outcome is Outcome.ESCALATE


@pytest.mark.parametrize(
    "message",
    ["Quero me matricular. Como faço?", "Gostaria de fazer a inscrição.", "Como posso me inscrever?",
     "Quero me matricular agora!", "Quero garantir minha vaga", "Sim, quero matricular minha filha.",
     "Pode me matricular, por favor?", "Vou fazer minha matrícula hoje"],
)
def test_pedido_explicito_de_matricula_encaminha_sem_gerar(message):
    request = _req().model_copy(update={
        "message": message,
        "rapport": {"professional_experience": "beginner"},
    })

    def generate(_request):
        pytest.fail("O pedido explícito deve seguir direto para a equipe.")

    envelope = reason(request, generate=generate)
    assert envelope.outcome is Outcome.ESCALATE
    assert envelope.response_text == "Vou encaminhar para a equipe."
    assert envelope.commitment_category is None
    assert envelope.rapport == {"professional_experience": "beginner"}


@pytest.mark.parametrize(
    "message",
    [
        "Não quero me matricular.",
        "Quero me matricular se couber no bolso.",
        "Quero garantir minha vaga, mas quanto custa?",
        "Vou me matricular em outra escola.",
        "Queria saber se pode me matricular depois.",
        "Se eu quiser me matricular, quanto vou pagar?",
        'Minha irmã disse "Quero me matricular".',
        "Quero fazer a inscrição. Quanto custa?",
    ],
)
def test_pedido_nao_exclusivo_de_matricula_segue_raciocinio(message):
    request = _req().model_copy(update={"message": message})
    envelope = reason(request, generate=_gen("Posso esclarecer a sua dúvida."))
    assert envelope.outcome is Outcome.CONTINUE


@pytest.mark.parametrize("verdict", [None, ReplyReview(supported=False, asks_goal=True)])
def test_avaliacao_recusada_contem_somente_fallback_e_exige_revisao(verdict):
    serious_claim = "Temos turmas feitas para iniciantes."
    attempts = []

    def generate(current):
        attempts.append(current._retry_reason)
        return GeneratedTurn(
            response_text=serious_claim,
            outcome=Outcome.CLOSE,
            rapport={"goal_question_asked": True, "professional_experience": "experienced"},
            commitment_category=None,
        )

    envelope = reason(_req(with_facts=False), generate, lambda *_: verdict)
    assert attempts == ([None] if verdict is None else [None, "unsupported"])
    assert envelope.response_text == "Preciso confirmar esse detalhe com a equipe."
    assert envelope.outcome is Outcome.CONTINUE
    assert envelope.commitment_category is CommitmentCategory.OUTRO
    assert envelope.rapport == {"heat": "quente"}


def test_reformula_afirmacao_sem_fonte_e_avalia_novamente():
    drafts = iter([
        "Temos turmas feitas para iniciantes.",
        "Entendi sua preocupação. Preciso confirmar os pré-requisitos com a equipe.",
    ])
    reviews = iter([ReplyReview(False, False), ReplyReview(True, False)])
    envelope = reason(
        _req(with_facts=False),
        lambda _: GeneratedTurn(response_text=next(drafts)),
        lambda *_: next(reviews),
    )
    assert envelope.response_text == "Entendi sua preocupação. Preciso confirmar os pré-requisitos com a equipe."
    assert envelope.outcome is Outcome.CONTINUE


def test_objetivo_explorado_sobrevive_turnos_reformulacao_e_telemetria_cheia():
    goal_question = "Me conta se você quer conhecer a área ou trabalhar nela."
    first = reason(_req(), _gen(goal_question), lambda *_: ReplyReview(True, False))
    assert first.rapport["goal_question_asked"] is True

    second = _req().model_copy(update={
        "message": "Estou começando do zero.",
        "rapport": first.rapport,
    })
    candidate_text = "Você prefere estudar durante a semana ou aos sábados?"
    drafts = iter(["Seu objetivo é conhecer a profissão ou trabalhar na área?", candidate_text])
    reviews = iter([ReplyReview(True, False), ReplyReview(True, False)])
    calls = []

    def generate(current):
        calls.append(current._retry_reason)
        return GeneratedTurn(response_text=next(drafts), rapport={str(k): 0 for k in range(64)})

    result = reason(second, generate, lambda *_: next(reviews))
    assert calls == [None, "goal"]
    assert result.response_text == candidate_text
    assert result.rapport == {"professional_experience": "beginner", "goal_question_asked": True}

    third = reason(second.model_copy(update={"rapport": result.rapport, "message": "Aos sábados."}),
                   _gen("Entendi sua preferência."), lambda *_: ReplyReview(True, False))
    assert third.rapport == result.rapport


@pytest.mark.parametrize("forged", ["true", 1, [], {}, False])
def test_descarta_marcador_ilegivel_e_marcador_escrito_pelo_gerador(forged):
    request = _req().model_copy(update={"rapport": {"goal_question_asked": forged}})

    def generate(current):
        assert "goal_question_asked" not in current.rapport
        return GeneratedTurn(response_text="Olá!", rapport={"goal_question_asked": True})

    envelope = reason(request, generate, lambda *_: ReplyReview(True, False))
    assert "goal_question_asked" not in envelope.rapport


def test_nova_pergunta_de_objetivo_repetida_conserva_progresso_sem_publicar_rascunho():
    request = _req().model_copy(update={"rapport": {"goal_question_asked": True}})
    draft = "Você quer fotografar por lazer ou oferecer serviços?"
    envelope = reason(request, _gen(draft), lambda *_: ReplyReview(True, False))
    assert envelope.response_text == "Preciso confirmar esse detalhe com a equipe."
    assert envelope.commitment_category is CommitmentCategory.OUTRO
    assert envelope.rapport == {"goal_question_asked": True}


@pytest.mark.parametrize("message", [
    "Tenho cães em casa e estou conhecendo a profissão.",
    "Quero trabalhar na área, qual é o preço?",
    "Quero atuar na área, tem aula prática?",
])
def test_objetivo_declarado_no_turno_resolve_qualificacao_sem_criar_marca_de_pergunta(message):
    request = _req().model_copy(update={
        "message": message,
        "rapport": None,
    })
    replies = iter(["O que te interessa mais agora?", "Você quer tirar alguma dúvida sobre horários?"])
    envelope = reason(
        request,
        lambda _: GeneratedTurn(response_text=next(replies)),
        lambda *_: ReplyReview(True, False),
    )
    assert envelope.response_text == "Você quer tirar alguma dúvida sobre horários?"
    assert envelope.rapport is None


@pytest.mark.parametrize("reply", [
    "Para trabalhar na área, você prefere estudar de manhã ou à noite?",
    "Quer saber os horários do curso para trabalhar na área?",
])
def test_pergunta_de_horario_pode_mencionar_objetivo_ja_explorado(reply):
    request = _req().model_copy(update={"rapport": {"goal_question_asked": True}})
    generated = []

    def generate(current):
        generated.append(current._retry_reason)
        return GeneratedTurn(response_text=reply)

    envelope = reason(request, generate, lambda *_: ReplyReview(True, False))
    assert envelope.response_text == reply
    assert generated == [None]


@pytest.mark.parametrize("rapport", [None, {"goal_question_asked": True}])
@pytest.mark.parametrize("reply", [
    "O curso é presencial. Preciso confirmar se há aulas práticas.",
    "O curso é presencial. Quer saber o horário das aulas?",
])
def test_erro_de_objetivo_do_avaliador_nao_bloqueia_nem_marca_sondagem(rapport, reply):
    request = _req().model_copy(update={
        "message": "Quero atuar na área, tem aula prática?",
        "rapport": rapport,
    })
    attempts = []

    def generate(current):
        attempts.append(current._retry_reason)
        return GeneratedTurn(response_text=reply)

    result = reason(request, generate, lambda *_: ReplyReview(supported=True, asks_goal=True))

    assert attempts == [None]
    assert result.response_text == reply
    assert result.outcome is Outcome.CONTINUE
    assert result.rapport == rapport


@pytest.mark.parametrize("draft", [
    "Você quer conhecer a profissão ou atuar na área? 🐾",
    "O que te motivou a escolher a profissão?",
    "Qual é a sua motivação para fazer o curso?",
    "Por que você quer fazer o curso?",
    "Pra que você pretende usar o curso?",
])
def test_objetivo_no_rascunho_conta_mesmo_sem_marcacao_do_avaliador(draft):
    first = reason(_req(), _gen(draft), lambda *_: ReplyReview(True, False))
    assert first.rapport["goal_question_asked"] is True


@pytest.mark.parametrize("draft", [
    "Qual é a sua dúvida?",
    "Qual horário você prefere?",
    "Por que não?",
    "Você quer saber o preço?",
])
def test_pergunta_comum_nao_conta_como_objetivo(draft):
    assert not asks_goal_question(draft)



@pytest.mark.parametrize(("message", "declared"), [
    ("Nunca trabalhei na área, quero trabalhar em clínica veterinária, esse é meu objetivo.", True),
    ("Quero atuar com animais silvestres.", True),
    ("Esse é meu objetivo.", True),
    ("Isso é o meu objetivo!", True),
    ("Esse é meu objetivo?", False),
    ("Sim, esse é meu objetivo.", True),
    ("Não sei se esse é meu objetivo.", False),
    ("Quero trabalhar à noite?", False),
    ("Quero saber o preço.", False),
])
def test_objetivo_declarado_com_destino_explicito(message, declared):
    from commercial_reasoner.service.qualification import has_declared_goal
    assert has_declared_goal(message) is declared
