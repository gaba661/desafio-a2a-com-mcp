#!/usr/bin/env bash
# Roteiro manual do avaliador (passos 3 e 7 a 13). Requer curl e python3. Rode com os dois processos recem-iniciados.
set -u
AGENTE="${AGENTE:-http://localhost:7300}"; MCP="${MCP:-http://localhost:7301}"; WIRE="${WIRE:-exemplos/wire}"
REINICIAR_MCP="${REINICIAR_MCP:-}"   # comando que reinicia o servidor MCP (passo 12); vazio = pausa e pede para reiniciar a mao
TP="00-$(python3 -c 'import secrets;print(secrets.token_hex(16))')-$(python3 -c 'import secrets;print(secrets.token_hex(8))')-01"
campo() { python3 -c "import json,sys; d=json.load(sys.stdin)
for k in sys.argv[1].split('.'): d=d[int(k)] if k.isdigit() else d[k]
print(d if isinstance(d,str) else json.dumps(d))" "$1"; }
corpo() { python3 -c "import json,sys; print(json.dumps(json.load(open(sys.argv[1]))['request']['body']))" "$WIRE/$1"; }
a2a() { curl -s "$AGENTE/a2a" -H "Content-Type: application/json" -H "traceparent: $TP" -d "$1"; }
msg() { python3 -c "import json,sys; m={'messageId':'msg-'+sys.argv[1],'role':'ROLE_USER','parts':[{'text':sys.argv[2]}]}
if len(sys.argv)>3: m['taskId']=sys.argv[3]
print(json.dumps({'jsonrpc':'2.0','id':sys.argv[1],'method':'SendMessage','params':{'message':m}}))" "$@"; }
mcp() { curl -s -w '\nHTTP %{http_code}\n' "$MCP/mcp" -H "Content-Type: application/json" -H "Accept: application/json, text/event-stream" \
  -H "MCP-Protocol-Version: 2026-07-28" -H "Mcp-Method: tools/call" -H "Mcp-Name: reservar_sala" -d "$1"; }
retry() { python3 -c "import json,sys; b=json.load(open(sys.argv[1]))['request']['body']; r=json.loads(sys.argv[2])['result']
b['params']['requestState']=r['requestState'] if len(sys.argv)<4 else r['requestState'][:-6]+'AAAAAA'
b['params']['inputResponses']={next(iter(r['inputRequests'])): {'action':'accept','content':{'sala':'sala-fusca'}}}
print(json.dumps(b))" "$WIRE/04-tools-call-retry.json" "$@"; }

echo "== passo 3: agent card"; curl -s "$AGENTE/.well-known/agent-card.json" | campo supportedInterfaces
echo "== passo 7: sala ocupada (corpo do exemplo 08)"; R=$(a2a "$(corpo 08-a2a-send-message.json)"); T=$(echo "$R" | campo result.task.id)
echo "$R" | campo result.task.status.state; echo "$R" | campo result.task.status.message.parts.0.text
echo "== passo 8: escolha=sala-mirante + GetTask"; a2a "$(msg p8 escolha=sala-mirante "$T")" > /dev/null
G=$(a2a "{\"jsonrpc\":\"2.0\",\"id\":\"g8\",\"method\":\"GetTask\",\"params\":{\"id\":\"$T\"}}"); echo "$G" | campo result.task.status.state; echo "$G" | campo result.task.artifacts.0
echo "== passo 9: de novo, e recusar"; R=$(a2a "$(corpo 08-a2a-send-message.json)"); T=$(echo "$R" | campo result.task.id)
echo "$R" | campo result.task.status.message.parts.0.text; a2a "$(msg p9 escolha=recusar "$T")" | campo result.task.status.state
echo "== passo 10: sala inexistente"; R=$(a2a "$(msg p10 "reservar sala=sala-inexistente inicio=2026-11-03T09:00:00-03:00 fim=2026-11-03T10:00:00-03:00 responsavel=Doc")")
echo "$R" | campo result.task.status.state; echo "$R" | campo result.task.history
echo "== passo 11: requestState adulterado"; C=$(curl -s "$MCP/mcp" -H "Content-Type: application/json" -H "Accept: application/json, text/event-stream" -H "MCP-Protocol-Version: 2026-07-28" -H "Mcp-Method: tools/call" -H "Mcp-Name: reservar_sala" -d "$(corpo 03-tools-call-conflito-input-required.json)")
echo "$C" | campo result.resultType; mcp "$(retry "$C" adulterar)"
echo "== passo 12: reiniciar o servidor MCP e reenviar o requestState intacto"
if [ -n "$REINICIAR_MCP" ]; then eval "$REINICIAR_MCP"; else read -r -p "Reinicie o servidor MCP (mesmo REQUEST_STATE_SECRET) e tecle Enter " _; fi
mcp "$(retry "$C")"
echo "== passo 13: mesmo conflito sem a capability elicitation"; mcp "$(corpo 06-erro-32021-sem-elicitation.json)"
