# netbox-compare-mcp

Adaptador MCP do netbox-compare. É um servidor MCP (stdio) que traduz as chamadas dos agentes em requisições à API REST do plugin. Ele não acessa o banco do NetBox nem os equipamentos.

Não depende do NetBox nem do `netbox-compare-core`: roda em qualquer máquina que alcance o NetBox.

## O que é exposto

| Ferramenta | Faz |
|---|---|
| `list_comparisons` | Lista comparações (resumo), filtrando por equipamento, status ou execução |
| `get_comparison` | Uma comparação com todas as divergências (valor documentado e observado, severidade) |
| `device_divergences` | Divergências da última comparação concluída de um equipamento, com severidade mínima |
| `list_runs`, `get_run` | Resultados de jobs agendados |
| `list_policies` | Políticas de comparação |
| `request_comparison` | Enfileira uma comparação (política padrão, se nenhuma for informada) |
| `list_command_templates` | Modelos de comando que o administrador marcou como "Available to MCP" |
| `run_command_template` | Enfileira a execução de um modelo de comando em um equipamento (com os argumentos dos parâmetros) |
| `get_command_run` | Estado e saída de uma execução de um modelo de comando |

**Nunca exposto:** criar ou editar modelos de comando e aplicar correções (na documentação ou no equipamento). Isso fica com o administrador, na tela do plugin. O agente só executa modelos de comando já declarados **e** marcados como "Available to MCP" (desmarcado por padrão). Toda execução fica registrada no NetBox ("Command runs"): comando enviado, saída, equipamento, usuário e horário.

A fronteira é aplicada em dois lugares: o adaptador não tem código para essas operações, e o token de API deve ser incapaz de fazê-las (veja abaixo).

## Instalação

```bash
uv sync
```

ou, em qualquer venv: `pip install ./packages/mcp`.

## Token de API no NetBox

Crie um usuário dedicado (ex.: `mcp-agent`) e um token de API dele, com **escrita habilitada** (necessária para `request_comparison`). Dê ao usuário, por permissão de objeto (Admin → Permissions), apenas:

| Objeto | Ações |
|---|---|
| `netbox_compare.comparison` | view, add |
| `netbox_compare.comparisonpolicy` | view |
| `netbox_compare.comparisonrun` | view |
| `netbox_compare.commandtemplate` | view, **com a restrição** `{"mcp_enabled": true}` |
| `netbox_compare.commandrun` | view e add (restrição opcional de `view`: `{"template__mcp_enabled": true}`) |
| `dcim.device` | view |
| `dcim.platform` | view |

A restrição em `commandtemplate` é o que impede o token de executar modelos não habilitados para MCP: a API só encontra o modelo pela permissão de visualização do usuário. Sem ela, o token executaria qualquer modelo (o adaptador filtra, mas não deve ser a única barreira). Quem cria e habilita comandos é o administrador, no plugin; o usuário do agente não recebe `add`/`change` em `commandtemplate`.

Não conceda `change`/`delete` em nenhum objeto, nem `add`/`change` em políticas e agendamentos. A permissão `add` em comparações só enfileira uma comparação (detecta e reporta); o plugin não tem endpoint de API que aplique correções.

## Configuração

Variáveis de ambiente (veja `.env.example`):

| Variável | Obrigatória | Descrição |
|---|---|---|
| `NBC_MCP_NETBOX_URL` | sim | URL do NetBox, ex.: `https://netbox.exemplo.com.br` |
| `NBC_MCP_NETBOX_TOKEN` | sim | Token de API (v1 ou v2) |
| `NBC_MCP_VERIFY` | não | Caminho de um certificado de CA, ou `false` para desativar a verificação TLS. Vazio usa as CAs do sistema |

Exemplo para o Claude Code:

```bash
claude mcp add netbox-compare \
  --env NBC_MCP_NETBOX_URL=https://netbox.exemplo.com.br \
  --env NBC_MCP_NETBOX_TOKEN=... \
  -- uv run --project /caminho/para/netbox_compare netbox-compare-mcp
```

## Testes

```bash
uv run pytest packages/mcp
```
