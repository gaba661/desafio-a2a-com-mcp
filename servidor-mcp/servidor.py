"""Servidor MCP da Central de Salas (Streamable HTTP, stateless, 2026-07-28)."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import uvicorn
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.request_state import RequestStateSecurity
from mcp.shared.exceptions import MCPError
from mcp_types import (
    MISSING_REQUIRED_CLIENT_CAPABILITY,
    ElicitRequest,
    ElicitRequestFormParams,
    ElicitResult,
    InputRequiredResult,
)
from pydantic import BaseModel

from dominio import ERRO_SEM_ALTERNATIVA, Central, ErroDeDominio

DADOS = Path(os.environ.get("DADOS_DIR", Path(__file__).resolve().parent.parent / "dados"))
CHAVE = "__main__:escolha_de_sala"  # mesma chave dos exemplos de wire; o cliente a devolve em inputResponses
TTL_SEGUNDOS = 15 * 60              # validade do requestState (o enunciado pede entre 5 e 30 min)


def segredo() -> str:
    valor = os.environ.get("REQUEST_STATE_SECRET", "")
    if len(valor.encode()) < 32:
        sys.exit("REQUEST_STATE_SECRET ausente ou com menos de 32 bytes. Gere com: "
                 'python3 -c "import secrets; print(secrets.token_hex(32))"')
    return valor


central = Central(DADOS)
# Chave explicita: o padrao do MCPServer (RequestStateSecurity.ephemeral) gera uma chave por processo,
# e um requestState emitido antes de um restart deixaria de valer.
mcp = MCPServer(
    "central-de-salas",
    version="1.0.0",
    request_state_security=RequestStateSecurity(keys=[segredo()], ttl=TTL_SEGUNDOS),
)


class SalaOut(BaseModel):
    id: str
    nome: str
    capacidade: int
    recursos: list[str]


class ListaDeSalas(BaseModel):
    salas: list[SalaOut]


class ConflitoOut(BaseModel):
    id: str
    inicio: str
    fim: str
    responsavel: str


class Disponibilidade(BaseModel):
    sala: str
    livre: bool
    conflitos: list[ConflitoOut]


class ReservaOut(BaseModel):
    reserva: str | None = None
    reservado: bool = True
    sala: str | None = None
    inicio: str | None = None
    fim: str | None = None
    responsavel: str | None = None
    politica: str | None = None
    motivo: str | None = None


@mcp.resource("politica://uso", name="politica-de-uso", mime_type="text/markdown")
def politica() -> str:
    """Politica de uso das salas."""
    return central.politica_texto


@mcp.tool()
def listar_salas() -> ListaDeSalas:
    """Lista todas as salas com capacidade e recursos."""
    return ListaDeSalas(salas=[SalaOut(**s) for s in central.salas])


@mcp.tool()
def consultar_disponibilidade(sala: str, inicio: str, fim: str) -> Disponibilidade:
    """Diz se uma sala esta livre no intervalo, e quais reservas conflitam."""
    try:
        i, f = central.validar(sala, inicio, fim)
    except ErroDeDominio as e:
        raise ToolError(str(e)) from None
    conflitos = central.conflitos(sala, i, f)
    return Disponibilidade(
        sala=sala, livre=not conflitos,
        conflitos=[ConflitoOut(id=r.id, inicio=r.inicio, fim=r.fim, responsavel=r.responsavel) for r in conflitos],
    )


def exigir_elicitation_form(ctx: Context) -> None:
    """-32021 (HTTP 400) se o _meta deste request nao declara elicitation em form mode.
    Mesma regra do SDK: `elicitation: {}` sozinho conta como form; so `url` nao conta."""
    caps = ctx.client_capabilities
    elicitation = caps.elicitation if caps is not None else None
    if elicitation is not None and (elicitation.form is not None or elicitation.url is None):
        return
    raise MCPError(
        code=MISSING_REQUIRED_CLIENT_CAPABILITY,
        message="Client did not declare the form elicitation capability required by reservar_sala",
        data={"requiredCapabilities": {"elicitation": {"form": {}}}},
    )


def perguntar(ctx: Context, pedido: dict, alternativas: list[str]) -> InputRequiredResult:
    """MRTR: a tool termina a resposta pedindo a escolha, em vez de chamar o cliente (nao ha canal de volta).
    O requestState leva o pedido inteiro e as alternativas; o SDK o sela (AES-GCM) na saida e o
    verifica na volta, entao o servidor nao guarda nada entre as rodadas."""
    exigir_elicitation_form(ctx)
    campo: dict = {"type": "string", "title": "Sala", "description": "Sala alternativa escolhida", "enum": alternativas}
    pergunta = ElicitRequest(params=ElicitRequestFormParams(
        message="A sala pedida esta ocupada nesse intervalo. Escolha uma alternativa.",
        requested_schema={"type": "object", "properties": {"sala": campo}, "required": ["sala"]},
    ))
    estado = json.dumps({"v": 1, "pedido": pedido, "alternativas": alternativas}, separators=(",", ":"))
    return InputRequiredResult(input_requests={CHAVE: pergunta}, request_state=estado)


def confirmar(sala: str, pedido: dict) -> ReservaOut:
    r = central.reservar(sala, pedido["inicio"], pedido["fim"], pedido["responsavel"])
    return ReservaOut(reserva=r.id, reservado=True, sala=r.sala, inicio=r.inicio, fim=r.fim,
                      responsavel=r.responsavel, politica=central.politica_versao)


@mcp.tool()
def reservar_sala(sala: str, inicio: str, fim: str, responsavel: str, ctx: Context) -> ReservaOut | InputRequiredResult:
    """Reserva uma sala. Se o intervalo estiver ocupado, pergunta qual alternativa usar."""
    try:
        if ctx.request_state is None:
            pedido = {"sala": sala, "inicio": inicio, "fim": fim, "responsavel": responsavel}
            i, f = central.validar(sala, inicio, fim)
            if not central.conflitos(sala, i, f):
                return confirmar(sala, pedido)
            alternativas = central.alternativas(sala, i, f)
            if not alternativas:
                raise ToolError(ERRO_SEM_ALTERNATIVA)
            return perguntar(ctx, pedido, alternativas)

        # Retry: o estado ja chegou verificado pela RequestStateBoundary; vale o que foi selado.
        estado = json.loads(ctx.request_state)
        pedido, oferecidas = estado["pedido"], estado["alternativas"]
        resposta = (ctx.input_responses or {}).get(CHAVE)
        if not isinstance(resposta, ElicitResult):
            return perguntar(ctx, pedido, oferecidas)
        if resposta.action != "accept":
            return ReservaOut(reservado=False, motivo="recusado" if resposta.action == "decline" else "cancelado")
        escolha = (resposta.content or {}).get("sala")
        if escolha not in oferecidas:
            raise ToolError(f"Escolha invalida: {escolha} nao esta entre as alternativas oferecidas")
        i, f = central.validar(escolha, pedido["inicio"], pedido["fim"])
        if not central.conflitos(escolha, i, f):
            return confirmar(escolha, pedido)
        restantes = central.alternativas(pedido["sala"], i, f)
        if not restantes:
            raise ToolError(ERRO_SEM_ALTERNATIVA)
        return perguntar(ctx, pedido, restantes)
    except ErroDeDominio as e:
        raise ToolError(str(e)) from None


class LogDeRequests:
    """ASGI: registra metodo, id e traceparent de cada POST no stderr, sem consumir o corpo."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] != "POST":
            return await self.app(scope, receive, send)
        mensagens, corpo = [], b""
        while True:
            m = await receive()
            mensagens.append(m)
            if m["type"] != "http.request":
                break
            corpo += m.get("body", b"")
            if not m.get("more_body"):
                break
        try:
            req = json.loads(corpo)
            params = req.get("params") or {}
            meta = params.get("_meta") or {}
            alvo = params.get("name") or params.get("uri") or "-"
            cliente = (meta.get("io.modelcontextprotocol/clientInfo") or {}).get("name", "-")
            # O requestState nunca vai para o log: so a marca de que este request e um retry.
            retry = " retry=sim" if "requestState" in params else ""
            print(f"[mcp] method={req.get('method')} id={req.get('id')!r} alvo={alvo}{retry} "
                  f"cliente={cliente} traceparent={meta.get('traceparent', '-')}", file=sys.stderr, flush=True)
        except Exception:
            print("[mcp] corpo ilegivel", file=sys.stderr, flush=True)
        fila = iter(mensagens)

        async def replay():
            try:
                return next(fila)
            except StopIteration:
                return await receive()

        await self.app(scope, replay, send)


def main() -> None:
    host = os.environ.get("MCP_HOST", "127.0.0.1")
    port = int(os.environ.get("MCP_PORT", "7301"))
    app = mcp.streamable_http_app(streamable_http_path="/mcp", json_response=True, stateless_http=True, host=host)
    uvicorn.run(LogDeRequests(app), host=host, port=port, log_level="warning")


if __name__ == "__main__":
    main()
