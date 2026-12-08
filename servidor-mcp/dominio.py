"""Regras de sala: politica, conflito e alternativas. Sem nada de protocolo."""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from pathlib import Path

FUSO = timezone(timedelta(hours=-3))
ABERTURA, FECHAMENTO = time(8, 0), time(20, 0)
DURACAO_MAXIMA = timedelta(hours=2)

ERRO_JANELA = "Fora da janela de uso: a politica permite reservas entre 08:00 e 20:00"
ERRO_DURACAO = "Duracao acima do limite: a politica permite no maximo 2 horas"
ERRO_INTERVALO = "Intervalo invalido: fim deve ser posterior a inicio"
ERRO_SEM_ALTERNATIVA = "Sem alternativas disponiveis no intervalo"


class ErroDeDominio(Exception):
    pass


def instante(texto: str) -> datetime:
    try:
        valor = datetime.fromisoformat(texto[:-1] + "+00:00" if texto.endswith(("Z", "z")) else texto)
    except ValueError:
        raise ErroDeDominio(f"Data invalida: {texto}") from None
    if valor.tzinfo is None:
        raise ErroDeDominio(f"Data invalida: {texto}")
    return valor


@dataclass(frozen=True)
class Reserva:
    id: str
    sala: str
    inicio: str
    fim: str
    responsavel: str

    def sobrepoe(self, inicio: datetime, fim: datetime) -> bool:
        return instante(self.inicio) < fim and inicio < instante(self.fim)


class Central:
    def __init__(self, pasta: Path) -> None:
        self.salas: list[dict] = json.loads((pasta / "salas.json").read_text())
        self.reservas = [Reserva(**r) for r in json.loads((pasta / "reservas.json").read_text())]
        self.politica_texto = (pasta / "politica-de-uso.md").read_text()
        self.politica_versao = self.politica_texto.splitlines()[0].split(":", 1)[1].strip()
        self._proximo = max((int(r.id.rsplit("-", 1)[1]) for r in self.reservas), default=0) + 1

    def validar(self, sala: str, inicio: str, fim: str) -> tuple[datetime, datetime]:
        if not any(s["id"] == sala for s in self.salas):
            raise ErroDeDominio(f"Sala inexistente: {sala}")
        i, f = instante(inicio), instante(fim)
        if f <= i:
            raise ErroDeDominio(ERRO_INTERVALO)
        li, lf = i.astimezone(FUSO), f.astimezone(FUSO)
        if li.date() != lf.date() or li.time() < ABERTURA or lf.time() > FECHAMENTO:
            raise ErroDeDominio(ERRO_JANELA)
        if f - i > DURACAO_MAXIMA:
            raise ErroDeDominio(ERRO_DURACAO)
        return i, f

    def conflitos(self, sala: str, i: datetime, f: datetime) -> list[Reserva]:
        return [r for r in self.reservas if r.sala == sala and r.sobrepoe(i, f)]

    def alternativas(self, sala: str, i: datetime, f: datetime) -> list[str]:
        minimo = next(s["capacidade"] for s in self.salas if s["id"] == sala)
        livres = [s for s in self.salas
                  if s["id"] != sala and s["capacidade"] >= minimo and not self.conflitos(s["id"], i, f)]
        return [s["id"] for s in sorted(livres, key=lambda s: (s["capacidade"], s["id"]))][:3]

    def reservar(self, sala: str, inicio: str, fim: str, responsavel: str) -> Reserva:
        reserva = Reserva(f"res-{self._proximo:04d}", sala, inicio, fim, responsavel)
        self._proximo += 1
        self.reservas.append(reserva)
        return reserva
