"""Task do A2A: identidade, estado e produto. Guardadas em memoria, por id."""
from __future__ import annotations

import secrets
import sys

SUBMITTED, WORKING = "TASK_STATE_SUBMITTED", "TASK_STATE_WORKING"
INPUT_REQUIRED = "TASK_STATE_INPUT_REQUIRED"
COMPLETED, CANCELED, FAILED = "TASK_STATE_COMPLETED", "TASK_STATE_CANCELED", "TASK_STATE_FAILED"
TERMINAIS = {COMPLETED, CANCELED, FAILED}


def novo_id(prefixo: str) -> str:
    return f"{prefixo}-{secrets.token_hex(6)}"


class Tarefas:
    def __init__(self) -> None:
        self._tarefas: dict[str, dict] = {}

    def abrir(self, mensagem: dict) -> dict:
        tarefa = {"id": novo_id("task"), "contextId": mensagem.get("contextId") or novo_id("ctx"),
                  "status": {"state": SUBMITTED}, "history": [mensagem], "artifacts": []}
        self._tarefas[tarefa["id"]] = tarefa
        return tarefa

    def buscar(self, id_: str) -> dict | None:
        return self._tarefas.get(id_)


def transitar(tarefa: dict, estado: str, texto: str | None = None) -> None:
    assert tarefa["status"]["state"] not in TERMINAIS, "estado terminal e definitivo"
    print(f"[a2a] {tarefa['id']} {tarefa['status']['state']} -> {estado}", file=sys.stderr, flush=True)
    status: dict = {"state": estado}
    if texto is not None:
        status["message"] = {"messageId": novo_id("msg"), "role": "ROLE_AGENT", "parts": [{"text": texto}],
                             "taskId": tarefa["id"], "contextId": tarefa["contextId"]}
        tarefa["history"].append(status["message"])  # a mensagem do status tambem fica no historico
    tarefa["status"] = status


def anexar_reserva(tarefa: dict, texto: str) -> None:
    tarefa["artifacts"].append({"artifactId": novo_id("art"), "name": "reserva", "parts": [{"text": texto}]})
