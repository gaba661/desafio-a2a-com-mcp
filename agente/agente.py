"""Agente A2A v1.0 (JSON-RPC em /a2a) que e host MCP por dentro."""
from __future__ import annotations

import contextlib
import json
import os

import httpx
import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from cliente_mcp import ClienteMcp
from ponte import Ponte
from tarefas import INPUT_REQUIRED, TERMINAIS, Tarefas

PORTA = int(os.environ.get("AGENTE_PORT", "7300"))
HOST = os.environ.get("AGENTE_HOST", "127.0.0.1")
URL_PUBLICA = os.environ.get("AGENTE_URL", f"http://127.0.0.1:{PORTA}")
MCP_URL = os.environ.get("MCP_URL", "http://127.0.0.1:7301/mcp")
EXEMPLO = "reservar sala=sala-garagem inicio=2026-11-03T14:00:00-03:00 fim=2026-11-03T15:00:00-03:00 responsavel=Marty"

CARD = {
    "name": "Central de Salas",
    "description": "Reserva salas de reuniao da Hill Valley Tech.",
    "provider": {"organization": "Hill Valley Tech", "url": "https://hillvalley.example"},
    "version": "1.0.0",
    "supportedInterfaces": [{"url": f"{URL_PUBLICA}/a2a", "protocolBinding": "JSONRPC", "protocolVersion": "1.0"}],
    "capabilities": {"streaming": False, "pushNotifications": False, "extendedAgentCard": False},
    "defaultInputModes": ["text/plain"],
    "defaultOutputModes": ["text/plain"],
    "skills": [{
        "id": "reservar-sala", "name": "Reservar sala",
        "description": "Reserva uma sala em um intervalo. Se houver conflito, pergunta qual alternativa usar.",
        "tags": ["salas", "agenda"], "inputModes": ["text/plain"], "outputModes": ["text/plain"],
        "examples": [EXEMPLO],
    }],
}

tarefas = Tarefas()


class ErroA2A(Exception):
    def __init__(self, code: int, message: str) -> None:
        self.code, self.message = code, message


async def send_message(params: dict, request: Request) -> dict:
    mensagem = params.get("message")
    if not isinstance(mensagem, dict) or not isinstance(mensagem.get("parts"), list):
        raise ErroA2A(-32602, "params.message com parts e obrigatorio")
    texto = " ".join(p.get("text", "") for p in mensagem["parts"] if isinstance(p, dict))
    traceparent = request.headers.get("traceparent")
    ponte: Ponte = request.app.state.ponte
    if mensagem.get("taskId"):
        tarefa = tarefas.buscar(mensagem["taskId"])
        if tarefa is None:
            raise ErroA2A(-32001, f"Task {mensagem['taskId']} nao encontrada")
        estado = tarefa["status"]["state"]
        if estado in TERMINAIS:
            raise ErroA2A(-32004, f"Task {tarefa['id']} esta em estado terminal: {estado}")
        if estado != INPUT_REQUIRED:
            raise ErroA2A(-32004, f"Task {tarefa['id']} esta em processamento: {estado}")
        tarefa["history"].append(mensagem)
        await ponte.continuar(tarefa, texto, traceparent)
    else:
        tarefa = tarefas.abrir(mensagem)
        await ponte.iniciar(tarefa, texto, traceparent)
    return {"task": tarefa}


async def get_task(params: dict, request: Request) -> dict:
    tarefa = tarefas.buscar(str(params.get("id")))
    if tarefa is None:
        raise ErroA2A(-32001, f"Task {params.get('id')} nao encontrada")
    return {"task": tarefa}


METODOS = {"SendMessage": send_message, "GetTask": get_task}


async def a2a(request: Request) -> JSONResponse:
    try:
        corpo = json.loads(await request.body())
    except ValueError:
        return JSONResponse({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}})
    id_ = corpo.get("id") if isinstance(corpo, dict) else None
    try:
        if not isinstance(corpo, dict) or corpo.get("jsonrpc") != "2.0" or not isinstance(corpo.get("method"), str):
            raise ErroA2A(-32600, "Invalid Request")
        metodo = METODOS.get(corpo["method"])
        if metodo is None:
            raise ErroA2A(-32601, f"Method not found: {corpo['method']}")
        params = corpo.get("params")
        if not isinstance(params, dict):
            raise ErroA2A(-32602, "params deve ser um objeto")
        return JSONResponse({"jsonrpc": "2.0", "id": id_, "result": await metodo(params, request)})
    except ErroA2A as e:
        return JSONResponse({"jsonrpc": "2.0", "id": id_, "error": {"code": e.code, "message": e.message}})


async def card(request: Request) -> JSONResponse:
    return JSONResponse(CARD)


@contextlib.asynccontextmanager
async def lifespan(app: Starlette):
    async with httpx.AsyncClient(timeout=20) as http:
        app.state.ponte = Ponte(ClienteMcp(MCP_URL, http))
        yield


app = Starlette(routes=[Route("/.well-known/agent-card.json", card, methods=["GET"]),
                        Route("/a2a", a2a, methods=["POST"])], lifespan=lifespan)

if __name__ == "__main__":
    uvicorn.run(app, host=HOST, port=PORTA, log_level="warning")
