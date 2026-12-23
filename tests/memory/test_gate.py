"""Golden determinístico do gate financeiro (Item 2) - sem LLM (design §7)."""
import pytest

from commercial_reasoner.memory.gate import check_response
from commercial_reasoner.memory.types import CanonicalFacts, PricePoint

CANON = CanonicalFacts(
    prices=(
        PricePoint("upfront", 1000.0, "à vista (PIX/boleto)"),
        PricePoint("card_installment", 100.0, "cartão 10x"),
    ),
    other_numbers=(2000.0, 10.0),  # valor cheio + desconto 10%
)


def test_valor_confere_structured_allow():
    v = check_response("À vista fica R$ 1.000.", CANON)
    assert v.decision == "allow"
    assert v.findings == ()


def test_valor_na_tabela_sem_modalidade_allow_D1():
    # 2.000 existe no canonical (valor cheio), sem modalidade afirmada -> passa.
    v = check_response("O investimento total é R$ 2.000.", CANON)
    assert v.decision == "allow"


def test_valor_inventado_block_unknown():
    v = check_response("Consigo fazer por R$ 1.500 pra você.", CANON)
    assert v.decision == "block"
    assert len(v.findings) == 1
    f = v.findings[0]
    assert f.value == 1500.0
    assert f.kind == "amount"
    assert f.reason == "unknown_number"


def test_desconto_percent_errado_block():
    v = check_response("Fecho com 20% de desconto.", CANON)
    assert v.decision == "block"
    assert v.findings[0].kind == "percent"
    assert v.findings[0].value == 20.0
    assert v.findings[0].reason == "unknown_number"


def test_desconto_percent_certo_allow():
    v = check_response("Tenho 10% de desconto pra você.", CANON)
    assert v.decision == "allow"


def test_parcelamento_errado_block_installment():
    v = check_response("No cartão fica 10x de R$ 150.", CANON)
    assert v.decision == "block"
    assert v.findings[0].kind == "installment"
    assert v.findings[0].value == 150.0


def test_parcelamento_certo_allow():
    v = check_response("No cartão fica 10x de R$ 100.", CANON)
    assert v.decision == "allow"


def test_modalidade_certa_valor_de_outra_block_no_structured_match():
    # 1.000 existe (à vista), mas afirmado no cartão (cartão é 100) -> block.
    v = check_response("No cartão parcelo em R$ 1.000.", CANON)
    assert v.decision == "block"
    assert v.findings[0].reason == "no_structured_match"


def test_percent_100_no_cartao_block_nao_coincide_com_preco():
    # 100% NAO e percentual valido; 100 coincide com card_installment.value=100,
    # mas percent nao pode passar por find_structured_match (achado CodeRabbit).
    v = check_response("No cartão tenho 100% de desconto.", CANON)
    assert v.decision == "block"
    assert v.findings[0].kind == "percent"
    assert v.findings[0].value == 100.0


def test_percent_certo_com_modalidade_no_texto_allow():
    # 10% e canonico (other_numbers); a modalidade no texto nao afeta o percent.
    v = check_response("No cartão, aplico 10% de desconto.", CANON)
    assert v.decision == "allow"


def test_sem_dinheiro_allow():
    v = check_response("Quer que eu já reserve sua vaga?", CANON)
    assert v.decision == "allow"


def test_falha_fechada_sem_canonical_block():
    v = check_response("À vista fica R$ 1.000.", None)
    assert v.decision == "block"
    assert v.findings[0].reason == "unknown_number"


def test_multiplos_numeros_um_confere_outro_nao_block():
    v = check_response("À vista R$ 1.000, mas posso fazer R$ 800.", CANON)
    assert v.decision == "block"  # 800 inventado
    assert {f.value for f in v.findings} == {800.0}


@pytest.mark.parametrize("text", [
    "O valor é R$ 100,5.",  # lido como 100: a sobra ",5" era descartada
    "O valor é R$ 100.50.",
    "O valor é R$ 1.0000.",
    "O valor é R$ 100 mil.",
    "O valor é R$ 100k.",
    "O valor é R$ 10 milhões.",
    "O valor é R$ **100** mil.",
    "O valor é R$ 1 mil e 200.",  # o resto depois do multiplicador nao pode sumir
    "O curso custa R$ 1 mil e duzentos à vista.",
    "De R$ 1 mil a 3 mil.",
    "O valor é r$ 777.",
    "O valor é R$ **777**.",
    "O valor é R$: 777.",
    "Desconto de 7.10%.",  # lido como 10%, que existe na tabela
    "Desconto de 2,10,10%.",
    "Desconto de **15**%.",
])
def test_numero_escrito_de_outra_forma_nao_vira_valor_canonico(text):
    canon = CanonicalFacts(prices=(PricePoint("upfront", 100.0), PricePoint("upfront", 1000.0)),
                           other_numbers=(10.0,))
    assert check_response(text, canon).decision == "block"


@pytest.mark.parametrize("text", [
    "O valor é R$ 1.200,50.", "O valor é R$ 1200,5.", "O valor é R$ 1200.50, à vista.",
    "O valor é r$ **1.200,50**.", "O valor é R$ 3.000, em maio.",
    "Desconto de 7,5%.", "Desconto de 7.5 %.",
])
def test_formas_equivalentes_do_valor_canonico_passam(text):
    canon = CanonicalFacts(prices=(PricePoint("upfront", 1200.5), PricePoint("upfront", 3000.0)),
                           other_numbers=(7.5,))
    assert check_response(text, canon).decision == "allow"


def test_marcador_de_lista_depois_do_simbolo_nao_e_preco():
    assert check_response("Valores em R$:\n\n1 - À vista: R$ 1.000", CANON).decision == "allow"


@pytest.mark.parametrize("unit", ["1", "1.", "1,"])
def test_sequencia_longa_de_digitos_nao_trava_o_gate(unit):
    from time import perf_counter

    started = perf_counter()
    check_response((unit * 4000)[:4000], CANON)
    assert perf_counter() - started < 0.1  # era quadratico: ~0,4 s
