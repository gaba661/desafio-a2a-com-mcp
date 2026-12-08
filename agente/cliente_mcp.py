"""Cliente MCP minimo (Streamable HTTP, 2026-07-28): um POST por request, sem sessao."""
from __future__ import annotations

import itertools
from dataclasses import dataclass

import httpx

PROTOCOLO = "2026-07-28"
CAPACIDADES = {"elicitation": {"form": {}}}
INFO = {"name": "agente-central-de-salas", "version": "1.0.0"}
COM_NOME = {"tools/call": "name", "resources/read": "uri"}


@dataclass
class ErroMcp(Exception):
    code: int
    message: str

    def __str__(self) -> str:
        return f"Erro MCP {self.code}: {self.message}"


class ClienteMcp:
    def __init__(self, url: str, http: httpx.AsyncClient) -> None:
        self.url, self.http = url, http
        self._ids = itertools.count(1)

    async def chamar(self, metodo: str, params: dict, traceparent: str) -> dict:
        """Devolve o `result` cru (complete ou input_required); `error` vira ErroMcp."""
        meta = {
            "io.modelcontextprotocol/protocolVersion": PROTOCOLO,
            "io.modelcontextprotocol/clientInfo": INFO,
            "io.modelcontextprotocol/clientCapabilities": CAPACIDADES,
            "traceparent": traceparent,
        }
        headers = {"Accept": "application/json, text/event-stream",
                   "MCP-Protocol-Version": PROTOCOLO, "Mcp-Method": metodo}
        if metodo in COM_NOME:
            headers["Mcp-Name"] = params[COM_NOME[metodo]]
        corpo = {"jsonrpc": "2.0", "id": next(self._ids), "method": metodo, "params": {**params, "_meta": meta}}
        resposta = (await self.http.post(self.url, json=corpo, headers=headers)).json()
        if "error" in resposta:
            raise ErroMcp(resposta["error"].get("code", 0), resposta["error"].get("message", ""))
        return resposta["result"]
