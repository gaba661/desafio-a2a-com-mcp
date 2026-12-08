"""Regras de sala, offline. Rode: uv run --project servidor-mcp pytest servidor-mcp/tests"""
from pathlib import Path

import pytest

from dominio import ERRO_DURACAO, ERRO_INTERVALO, ERRO_JANELA, Central, ErroDeDominio

DADOS = Path(__file__).resolve().parents[2] / "dados"


def h(hora: str) -> str:
    return f"2026-11-03T{hora}:00-03:00"


@pytest.fixture
def central() -> Central:
    return Central(DADOS)


@pytest.mark.parametrize(
    ("sala", "inicio", "fim", "erro"),
    [
        ("sala-delorean", h("09:00"), h("10:00"), "Sala inexistente: sala-delorean"),
        ("sala-aquario", h("07:00"), h("08:00"), ERRO_JANELA),
        ("sala-aquario", h("07:59"), h("09:00"), ERRO_JANELA),
        ("sala-aquario", h("19:00"), h("20:01"), ERRO_JANELA),
        ("sala-aquario", h("09:00"), h("12:00"), ERRO_DURACAO),
        ("sala-aquario", h("08:00"), h("10:01"), ERRO_DURACAO),
        ("sala-aquario", h("10:00"), h("09:00"), ERRO_INTERVALO),
        ("sala-aquario", h("09:00"), h("09:00"), ERRO_INTERVALO),
        # precedencia: intervalo antes da janela, janela antes da duracao
        ("sala-aquario", h("21:00"), h("07:00"), ERRO_INTERVALO),
        ("sala-aquario", h("07:00"), h("12:00"), ERRO_JANELA),
        # sala inexistente vem antes de qualquer regra de horario
        ("sala-delorean", h("10:00"), h("09:00"), "Sala inexistente: sala-delorean"),
        ("sala-aquario", "2026-11-03T09:00:00", h("10:00"), "Data invalida: 2026-11-03T09:00:00"),
    ],
)
def test_erros_com_mensagem_exata(central: Central, sala: str, inicio: str, fim: str, erro: str) -> None:
    with pytest.raises(ErroDeDominio) as exc:
        central.validar(sala, inicio, fim)
    assert str(exc.value) == erro


@pytest.mark.parametrize(
    ("inicio", "fim"),
    [
        (h("08:00"), h("10:00")),  # abertura e duracao de exatamente 2 h
        (h("18:00"), h("20:00")),  # fim no fechamento
        ("2026-11-03T11:00:00Z", "2026-11-03T12:00:00Z"),  # mesmo instante que 08:00-09:00 em -03:00
    ],
)
def test_limites_validos(central: Central, inicio: str, fim: str) -> None:
    central.validar("sala-aquario", inicio, fim)


def test_dias_diferentes_fora_da_janela(central: Central) -> None:
    with pytest.raises(ErroDeDominio, match="Fora da janela"):
        central.validar("sala-aquario", "2026-11-03T19:00:00-03:00", "2026-11-04T08:30:00-03:00")


def test_conflito_e_intervalo_semiaberto(central: Central) -> None:
    i, f = central.validar("sala-garagem", h("14:30"), h("15:30"))
    assert [r.id for r in central.conflitos("sala-garagem", i, f)] == ["res-0001"]
    i, f = central.validar("sala-garagem", h("15:00"), h("16:00"))
    assert central.conflitos("sala-garagem", i, f) == []


def test_alternativas_ordem_capacidade_e_exclusao(central: Central) -> None:
    i, f = central.validar("sala-garagem", h("14:00"), h("15:00"))
    assert central.alternativas("sala-garagem", i, f) == ["sala-fusca", "sala-mirante"]
    i, f = central.validar("sala-fusca", h("16:00"), h("17:00"))
    assert central.alternativas("sala-fusca", i, f) == ["sala-garagem", "sala-mirante"]


def test_alternativas_no_maximo_tres(central: Central) -> None:
    i, f = central.validar("sala-aquario", h("09:00"), h("10:00"))
    assert central.alternativas("sala-aquario", i, f) == ["sala-porao", "sala-fusca", "sala-garagem"]


def test_alternativas_somem_quando_ocupadas(central: Central) -> None:
    central.reservar("sala-mirante", h("11:00"), h("12:00"), "Doc")
    i, f = central.validar("sala-mirante", h("11:00"), h("12:00"))
    assert central.alternativas("sala-mirante", i, f) == []


def test_ids_continuam_depois_dos_dados(central: Central) -> None:
    assert central.reservar("sala-aquario", h("09:00"), h("10:00"), "Doc").id == "res-0003"
    assert central.reservar("sala-aquario", h("10:00"), h("11:00"), "Doc").id == "res-0004"


def test_politica_versao(central: Central) -> None:
    assert central.politica_versao == "2026-11-01"
