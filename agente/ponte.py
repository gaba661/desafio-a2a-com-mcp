"""A ponte: o input_required do MCP vira TASK_STATE_INPUT_REQUIRED, e a resposta do cliente
A2A vira o retry do mesmo tools/call com id novo, inputResponses e o requestState ecoado."""
from __future__ import annotations

import json
import re
import secrets
from dataclasses import dataclass

import httpx

from cliente_mcp import ClienteMcp, ErroMcp
from tarefas import CANCELED, COMPLETED, FAILED, INPUT_REQUIRED, WORKING, anexar_reserva, transitar

TOOL = "reservar_sala"
PEDIDO = re.compile(r"reservar\s+sala=(\S+)\s+inicio=(\S+)\s+fim=(\S+)\s+responsavel=(.+)")
ESCOLHA = re.compile(r"escolha=(\S+)")
TRACEPARENT = re.compile(r"00-([0-9a-f]{32})-[0-9a-f]{16}-([0-9a-f]{2})")
FORMATO = "Pedido invalido: use reservar sala=<id> inicio=<iso8601> fim=<iso8601> responsavel=<nome>"


@dataclass
class Pausa:
    """O que o agente guarda de uma Task interrompida. Nunca sai em resposta A2A."""
    argumentos: dict
    chave: str
    request_state: str  # opaco: guardado e ecoado, nunca aberto
    alternativas: list[str]
    politica: str


class Ponte:
    def __init__(self, mcp: ClienteMcp) -> None:
        self.mcp = mcp
        self.pausas: dict[str, Pausa] = {}
        self.traces: dict[str, tuple[str, str]] = {}

    def _traceparent(self, tarefa: dict, recebido: str | None) -> str:
        m = TRACEPARENT.fullmatch((recebido or "").strip().lower())
        if m:
            self.traces[tarefa["id"]] = (m.group(1), m.group(2))
        trace_id, flags = self.traces.setdefault(tarefa["id"], (secrets.token_hex(16), "01"))
        return f"00-{trace_id}-{secrets.token_hex(8)}-{flags}"

    async def iniciar(self, tarefa: dict, texto: str, traceparent: str | None) -> None:
        transitar(tarefa, WORKING)
        m = PEDIDO.fullmatch(texto.strip())
        if not m:
            return transitar(tarefa, FAILED, FORMATO)
        argumentos = dict(zip(("sala", "inicio", "fim", "responsavel"), (g.strip() for g in m.groups())))
        try:
            tools = (await self.mcp.chamar("tools/list", {}, self._traceparent(tarefa, traceparent)))["tools"]
            tool = next((t for t in tools if t["name"] == TOOL), None)
            if tool is None or not set(tool["inputSchema"].get("required", [])) <= set(argumentos):
                return transitar(tarefa, FAILED, f"O servidor MCP nao oferece a tool {TOOL} com os parametros esperados")
            recurso = await self.mcp.chamar("resources/read", {"uri": "politica://uso"}, self._traceparent(tarefa, traceparent))
            versao = re.match(r"versao:\s*(\S+)", recurso["contents"][0]["text"])
            politica = versao.group(1) if versao else ""
            resultado = await self.mcp.chamar("tools/call", {"name": TOOL, "arguments": argumentos},
                                              self._traceparent(tarefa, traceparent))
        except (ErroMcp, httpx.HTTPError, ValueError, KeyError) as e:
            return transitar(tarefa, FAILED, f"Falha ao falar com o servidor MCP: {e}")
        self._traduzir(tarefa, resultado, argumentos, politica)

    async def continuar(self, tarefa: dict, texto: str, traceparent: str | None) -> None:
        pausa = self.pausas[tarefa["id"]]
        m = ESCOLHA.fullmatch(texto.strip())
        escolha = m.group(1) if m else None
        if escolha != "recusar" and escolha not in pausa.alternativas:
            return transitar(tarefa, INPUT_REQUIRED, "alternativas: " + ", ".join(pausa.alternativas))
        transitar(tarefa, WORKING)
        del self.pausas[tarefa["id"]]
        resposta = {"action": "decline"} if escolha == "recusar" else {"action": "accept", "content": {"sala": escolha}}
        try:
            # O retry: mesmo tools/call, id novo (o cliente numera cada request), mesma chave, mesmo requestState.
            resultado = await self.mcp.chamar(
                "tools/call",
                {"name": TOOL, "arguments": pausa.argumentos,
                 "inputResponses": {pausa.chave: resposta}, "requestState": pausa.request_state},
                self._traceparent(tarefa, traceparent),
            )
        except (ErroMcp, httpx.HTTPError, ValueError, KeyError) as e:
            return transitar(tarefa, FAILED, f"Falha ao falar com o servidor MCP: {e}")
        self._traduzir(tarefa, resultado, pausa.argumentos, pausa.politica)

    def _traduzir(self, tarefa: dict, resultado: dict, argumentos: dict, politica: str) -> None:
        try:
            self._traduzir_resultado(tarefa, resultado, argumentos, politica)
        except (KeyError, TypeError, AttributeError, StopIteration):
            transitar(tarefa, FAILED, "Resposta inesperada do servidor MCP")

    def _traduzir_resultado(self, tarefa: dict, resultado: dict, argumentos: dict, politica: str) -> None:
        if resultado.get("resultType") == "input_required":
            # A ponte: input_required do MCP -> TASK_STATE_INPUT_REQUIRED, com o requestState guardado por Task.
            chave, pedido = next(iter(resultado["inputRequests"].items()))
            campo = pedido["params"]["requestedSchema"]["properties"]["sala"]
            alternativas = campo.get("enum") or [campo["const"]]  # com uma alternativa so, alguns SDKs emitem const
            self.pausas[tarefa["id"]] = Pausa(argumentos, chave, resultado["requestState"], alternativas, politica)
            return transitar(tarefa, INPUT_REQUIRED, "alternativas: " + ", ".join(alternativas))
        texto = " ".join(b.get("text", "") for b in resultado.get("content", []))
        if resultado.get("isError"):
            return transitar(tarefa, FAILED, texto)
        dados = resultado.get("structuredContent") or {}
        if not dados.get("reservado"):
            return transitar(tarefa, CANCELED, "Reserva recusada: nenhuma sala foi reservada.")
        reserva = {c: dados.get(c) for c in ("reserva", "sala", "inicio", "fim", "responsavel")} | {"politica": politica}
        anexar_reserva(tarefa, json.dumps(reserva, ensure_ascii=False))
        transitar(tarefa, COMPLETED, f"Reserva {reserva['reserva']} confirmada na {reserva['sala']}.")
