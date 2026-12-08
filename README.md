# A Ponte: um agente A2A com MCP por dentro

Entrega do desafio. São dois processos separados:

- `servidor-mcp/` (porta 7301, endpoint `/mcp`): servidor MCP em Streamable HTTP, stateless, na revisão `2026-07-28`, feito com o SDK oficial `mcp` 2.3.0. Expõe três tools (`listar_salas`, `consultar_disponibilidade` e `reservar_sala`) e o resource `politica://uso`.
- `agente/` (porta 7300, card em `/.well-known/agent-card.json` e JSON-RPC em `/a2a`): é host MCP por dentro, falando com o servidor por HTTP, e servidor A2A v1.0 por fora. Não usa LLM: interpreta o pedido em formato fixo e decide por regra.

O agente não tem regra de sala. Conflito, política e alternativas são decididos pelo servidor MCP; o agente só traduz um protocolo no outro.

## Como rodar

Pré-requisitos: [uv](https://docs.astral.sh/uv/getting-started/installation/) e `python3` 3.10 ou superior no PATH. Funciona em Linux e macOS. Os dois processos pedem Python 3.11 ou superior; se a máquina não tiver, o uv baixa. As versões estão travadas em `servidor-mcp/pyproject.toml` e `agente/pyproject.toml`, e os `uv.lock` estão no repositório.

1. **Terminal 1, servidor MCP.** Gere a chave que protege o `requestState`, exporte-a e suba o servidor. O comando de geração não mostra o valor, e o stderr deste terminal é o log de requests:

   ```bash
   export REQUEST_STATE_SECRET="$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
   uv run --project servidor-mcp python servidor-mcp/servidor.py
   ```

   Sem `REQUEST_STATE_SECRET`, ou com menos de 32 bytes, o servidor se recusa a subir. Para guardar a chave num arquivo, use um `.env` (ele já está no `.gitignore`) e carregue com `set -a; . ./.env; set +a`. Nunca commite o valor.

2. **Terminal 2, agente:**

   ```bash
   uv run --project agente python agente/agente.py
   ```

3. **Terminal 3, validador** (com os dois processos recém-iniciados):

   ```bash
   python3 validador/validar.py --agente http://localhost:7300 --mcp http://localhost:7301
   ```

4. **Roteiro manual do avaliador** (passos 3 e 7 a 13). **Reinicie os dois processos antes**: as reservas que o validador cria mudam as alternativas, e depois dele o passo 7 não tem mais sala livre às 14h.

   ```bash
   ./roteiro-avaliador.sh
   ```

   No passo 12 o script para e pede que você reinicie o servidor MCP: Ctrl+C no terminal 1 e o mesmo `uv run` de novo, no mesmo terminal, para a chave continuar exportada. Depois tecle Enter. Para automatizar, passe o comando de restart em `REINICIAR_MCP`.

Testes das regras de sala (offline): `uv run --project servidor-mcp pytest servidor-mcp/tests`.

Variáveis opcionais, com estes padrões: `MCP_HOST=127.0.0.1`, `MCP_PORT=7301`, `AGENTE_HOST=127.0.0.1`, `AGENTE_PORT=7300`, `AGENTE_URL=http://127.0.0.1:7300` (a URL publicada no card) e `MCP_URL=http://127.0.0.1:7301/mcp`.

## Onde a ponte acontece

Tudo fica em [`agente/ponte.py`](agente/ponte.py), o único arquivo que conhece os dois protocolos.

- **Ida.** Em `Ponte._traduzir_resultado` (linhas 92 a 99), o ramo `resultType == "input_required"` lê a chave e o `enum` da elicitation. Guarda em `self.pausas[task_id]` uma `Pausa` com os argumentos originais, a chave, o `requestState` como veio, as alternativas e a versão da política. Depois leva a Task a `TASK_STATE_INPUT_REQUIRED`, com a mensagem `alternativas: <ids>` na ordem do `enum`.
- **Volta.** Em `Ponte.continuar` (linhas 65 a 84), a resposta `escolha=<id>` (ou `escolha=recusar`, que vira `action: decline`) consome a pausa. O mesmo `tools/call` é repetido com os argumentos originais, `inputResponses` na mesma chave e o `requestState` ecoado sem modificação. O id JSON-RPC novo sai do contador de [`agente/cliente_mcp.py`](agente/cliente_mcp.py) (linha 41), que numera cada request.

A pausa fica fora da Task serializada, então o `requestState` nunca aparece no card, no artifact nem em mensagem A2A. O agente guarda e ecoa o `requestState`, mas nunca o abre.

```
cliente A2A                agente (7300)                          servidor MCP (7301)
   | SendMessage "reservar ..." |                                         |
   |--------------------------->| SUBMITTED -> WORKING                    |
   |                            | tools/list, resources/read, tools/call  |
   |                            |---------------------------------------->|
   |                            |<-- input_required (elicitation + state) |
   |<-- INPUT_REQUIRED          | Pausa guardada por task_id              |
   |    "alternativas: a, b"    |                                         |
   | SendMessage taskId,        |                                         |
   |   "escolha=a"              |                                         |
   |--------------------------->| WORKING; tools/call com id novo,        |
   |                            | inputResponses + requestState           |
   |                            |---------------------------------------->|
   |                            |<-- complete (reserva)                   |
   |<-- COMPLETED + artifact    |                                         |
```

O `traceparent` recebido no header A2A vai no `_meta` de todo request MCP da Task, com o mesmo trace-id e um span-id novo a cada request. O stderr do servidor registra método, id, alvo, cliente e `traceparent` de cada request, inclusive dos recusados com HTTP 400. Os retries saem marcados com `retry=sim`.

## Decisões técnicas

- **Proteção do `requestState`.** Uso o utilitário do SDK: `RequestStateSecurity(keys=[REQUEST_STATE_SECRET], ttl=900)` em [`servidor-mcp/servidor.py`](servidor-mcp/servidor.py).
  - O token é cifrado e autenticado com AES-256-GCM, com a chave derivada do segredo por HKDF-SHA256.
  - Ele fica preso à tool, ao digest dos argumentos e à audiência (o nome do servidor).
  - Um token adulterado, expirado, emitido com outra chave ou reapresentado com argumentos diferentes é recusado com `-32602` antes de a tool rodar.
  - A chave vem só do ambiente. Passo a chave explicitamente porque o padrão do `MCPServer`, `RequestStateSecurity.ephemeral()`, gera uma chave por processo e invalidaria o estado depois de um restart.
- **Validade.** O `requestState` vale 15 minutos.
- **O que viaja no estado.** Vão o pedido inteiro e as alternativas oferecidas. O servidor não guarda nada entre o `input_required` e o retry: lê o pedido de dentro do estado verificado, confere se a escolha está entre as alternativas seladas e reserva com os valores selados. Por isso o retry funciona depois de reiniciar o processo.
- **A tool devolve o `InputRequiredResult` em vez de usar `Resolve`/`Elicit`.**
  - Com o resolver do SDK, a pergunta é recalculada no retry. Se as alternativas mudam entre as rodadas (por exemplo, depois de um restart, quando as reservas em memória somem), o SDK descarta a resposta e pergunta de novo, com o log `the question changed since it was asked`.
  - Devolver o resultado pela tool é a outra forma documentada (`handlers/multi-round-trip.md`), e a `RequestStateBoundary` do SDK sela o estado do mesmo jeito.
  - A tool continua respondendo `-32021`, com `data.requiredCapabilities` e HTTP 400, quando o `_meta` do request não declara elicitation em form mode.
- **Estado das Tasks.** Fica num dicionário em memória no agente, por `task_id` ([`agente/tarefas.py`](agente/tarefas.py)). As pausas ficam em outro dicionário, também por `task_id`, então duas Tasks pausadas ao mesmo tempo não trocam de `requestState`. Estado terminal é definitivo: um `SendMessage` numa Task terminal recebe `error` `-32004`.
- **A2A com JSON-RPC próprio, sem o `a2a-sdk`.** O enunciado obriga o SDK do MCP, não o do A2A. Com o `a2a-sdk` 1.4.0, um `SendMessage` sem o header `A2A-Version` é tratado como versão 0.3 e recusado com `-32009` (`a2a/utils/version_validator.py`). Além disso, a mensagem do status corrente só entra no histórico na transição seguinte (`a2a/server/tasks/task_manager.py`), e o critério de aceite pede a mensagem de erro da tool visível no histórico da Task em `FAILED`. O endpoint próprio segue a forma de `exemplos/wire/07` a `10`. `GetTask` devolve `{"task": ...}`, como o exemplo 09.
- **Cliente MCP próprio no agente.** São cerca de 50 linhas com `httpx`, um POST por request, sem sessão nem handshake. O cliente do SDK só anuncia elicitation quando recebe um callback, e aí anuncia form e url juntos (`mcp/client/session.py`). O enunciado pede a forma `{"elicitation": {"form": {}}}` e que o agente veja o `input_required` cru. Todo request leva no `_meta` `protocolVersion`, `clientInfo`, `clientCapabilities` e `traceparent`, e nos headers `MCP-Protocol-Version`, `Mcp-Method` e `Mcp-Name`.
- **Regras de sala.**
  - Precedência dos erros: sala inexistente, data inválida, intervalo invertido ou vazio, janela, duração e, por fim, conflito.
  - Os horários são comparados como instantes, então `Z` e `-03:00` valem igualmente.
  - 08:00 e 20:00 pertencem à janela, e duas horas exatas são permitidas.
  - Reservas encostadas, como 14h–15h e 15h–16h, não conflitam.
  - Data sem offset recebe `Data invalida: <texto>`.
  - Uma escolha fora das alternativas seladas recebe `isError`. Se a sala escolhida foi ocupada entre as rodadas, o servidor pergunta de novo com as alternativas restantes ou, se não houver nenhuma, devolve `Sem alternativas disponiveis no intervalo`.
- **Limites.** Reservas e Tasks ficam em memória e somem no restart; só o `requestState` sobrevive, porque o estado viaja nele. Streaming, push notification e autenticação estão fora do escopo do desafio.

## Saída do validador

Última execução, num clone limpo, com os dois processos recém-iniciados:

```
trace-id desta execucao: 12e9fdb2fac23c9512d12092d6a031d5
procure esse valor no stderr do servidor MCP para conferir a propagacao do traceparent.

PASS 01 tools/list traz as tres tools
PASS 02 toda tool tem inputSchema de objeto
PASS 03 listar_salas devolve structuredContent e o mesmo JSON em texto
PASS 04 _meta sem protocolVersion devolve -32602 e HTTP 400
PASS 05 _meta sem clientCapabilities devolve -32602 e HTTP 400
PASS 06 tool inexistente e recusada, por -32602 ou por isError
PASS 07 resources/read de politica://uso devolve a politica
PASS 08 resources/read de URI inexistente devolve -32602
PASS 09 sala inexistente devolve isError com a mensagem exata
PASS 10 fora da janela devolve isError com a mensagem exata
PASS 11 duracao acima de 2h devolve isError com a mensagem exata
PASS 12 intervalo invertido devolve isError com a mensagem exata
PASS 13 conflito devolve input_required com inputRequests e requestState
PASS 14 a elicitation e form mode e oferece as alternativas na ordem certa
PASS 15 conflito sem a capability elicitation devolve -32021 e HTTP 400
PASS 16 retry com inputResponses e requestState conclui a reserva
PASS 17 requestState adulterado e rejeitado com -32602
PASS 18 argumentos adulterados no retry nao tomam efeito
PASS 19 recusa conclui sem reservar e sem isError
PASS 20 conflito sem alternativa possivel devolve isError com a mensagem exata

PASS 21 agent card responde 200 no well-known com JSON
PASS 22 o card declara a interface JSON-RPC com url e versao 1.0
PASS 23 o card declara a skill reservar-sala
PASS 24 SendMessage com sala livre conclui a Task
PASS 25 o artifact chama reserva e traz a versao da politica
PASS 26 GetTask devolve id, contextId e estado corrente
PASS 27 SendMessage com sala ocupada pausa a Task
PASS 28 a Task pausada lista as alternativas na ordem certa
PASS 29 escolha fora do enum mantem a Task pausada
PASS 30 a continuacao conclui a Task na sala escolhida
PASS 31 SendMessage em Task terminal e recusado
PASS 32 a recusa termina a Task em CANCELED
PASS 33 duas Tasks pausadas ao mesmo tempo concluem cada uma com a sua reserva
PASS 34 nenhuma resposta A2A carrega o requestState
PASS 35 sala inexistente termina a Task em FAILED com a mensagem da tool
PASS 36 o agente e deterministico: o mesmo pedido produz a mesma pausa

resumo: 36 passaram, 0 falharam, de 36 verificacoes
```
