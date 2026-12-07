# netbox-compare

Detecta **desvio de configuração** entre o estado *documentado* no NetBox e o estado *observado* nos equipamentos de rede. Gera um relatório de divergências e deixa o administrador decidir, para cada uma, se corrige a documentação ou o equipamento.

## Guia de instalação

Os exemplos usam a instalação padrão do NetBox em `/opt/netbox`.

### Requisitos

- NetBox 4.5 ou superior, com o worker (`rqworker`) rodando
- Python 3.12, 3.13 ou 3.14
- Acesso do servidor do NetBox aos equipamentos (SSH) e aos serviços usados pelos módulos (Vaultwarden, Zabbix)
- Para as notificações pela API do Zabbix: Zabbix 7.0 ou superior

### 1. Obter o código

Os pacotes não estão publicados no PyPI. Eles são instalados a partir deste repositório.

```bash
sudo git clone https://github.com/MatheusWeisheimer/netbox_compare.git /opt/netbox-compare
```

### 2. Instalar os pacotes no venv do NetBox

Instale todos no mesmo comando, para que o pip resolva `netbox-compare-core` a partir do diretório local:

```bash
cd /opt/netbox-compare
sudo /opt/netbox/venv/bin/pip install \
    ./packages/core \
    ./packages/plugin \
    "./packages/connection-napalm[vrp]" \
    ./packages/credentials-vaultwarden \
    ./packages/notification-zabbix
```

`core` e `plugin` são obrigatórios; dos demais, instale só os que for usar. O extra `[vrp]` instala o driver NAPALM para Huawei VRP e mantém o `paramiko` abaixo da versão 5, que removeu algoritmos SSH antigos ainda usados por alguns switches (sem isso, a conexão pode falhar com `no acceptable kex algorithm`).

> **Python 3.13 ou superior:** o driver `napalm-huawei-vrp` usa o módulo `telnetlib`, que saiu da biblioteca padrão do Python 3.13. O extra `[vrp]` já instala o substituto (`standard-telnetlib`), sem passo adicional. Se o driver foi instalado de outra forma e aparecer `No module named 'telnetlib'`, rode `sudo /opt/netbox/venv/bin/pip install standard-telnetlib`.
>
> No Python 3.13 e 3.14, o pip ou o Python podem exibir avisos `SyntaxWarning` vindos de bibliotecas de terceiros. Eles não impedem o funcionamento.

Para que o plugin continue instalado após uma atualização do NetBox (o `upgrade.sh` recria o venv), adicione os mesmos pacotes em `/opt/netbox/local_requirements.txt`:

```text
/opt/netbox-compare/packages/core
/opt/netbox-compare/packages/plugin
/opt/netbox-compare/packages/connection-napalm[vrp]
/opt/netbox-compare/packages/credentials-vaultwarden
/opt/netbox-compare/packages/notification-zabbix
```

### 3. Criar o arquivo de segredos

Endereços, senhas e tokens ficam em um arquivo `.env`, fora do `configuration.py`. Crie-o a partir do [`.env.example`](.env.example), preencha os valores e deixe-o legível só pelo usuário que executa o NetBox (nos exemplos, `netbox`):

```bash
cd /opt/netbox-compare
sudo cp .env.example .env
sudo nano .env
sudo chown netbox .env
sudo chmod 600 .env
```

Escreva uma variável por linha (`NOME=valor`) e coloque entre aspas simples os valores com espaços, `$`, aspas ou outros caracteres especiais.

#### Variáveis usadas pelo NetBox

São lidas pelo `configuration.py` do [passo 4](#4-configurar-o-netbox). Preencha as dos módulos que for usar.

| Variável | Obrigatória | O que é |
|---|---|---|
| `NBC_VW_URL` | sim | Endereço do Vaultwarden, ex.: `https://vault.exemplo.com.br` |
| `NBC_VW_CLIENT_ID` | sim | `client_id` da chave de API da conta do Vaultwarden (começa com `user.`). Veja onde gerar no [passo 6](#6-preparar-os-serviços-externos). |
| `NBC_VW_CLIENT_SECRET` | sim | `client_secret` da mesma chave de API |
| `NBC_VW_EMAIL` | sim | E-mail da conta do Vaultwarden |
| `NBC_VW_MASTER_PASSWORD` | sim | Senha mestra da conta, necessária para descriptografar o cofre |
| `NBC_VW_VERIFY` | não | Caminho do certificado da CA que assinou o certificado TLS do Vaultwarden, se for uma CA própria. O arquivo precisa ser legível pelo usuário do NetBox. Sem a variável, usa as CAs do sistema. |
| `NBC_ZBX_URL` | sim | Endereço do frontend do Zabbix (ou o `.../api_jsonrpc.php` completo) |
| `NBC_ZBX_TOKEN` | sim | Token de API do Zabbix, de um usuário com acesso aos hosts dos equipamentos |

Os nomes das variáveis são os que o `configuration.py` lê: se mudar um nome no `.env`, mude também lá.

#### Variáveis usadas só pelos testes

Servem aos testes contra serviços reais (veja [Desenvolvimento](#desenvolvimento)). Em uma instalação, podem ficar vazias ou comentadas.

| Variável | O que é |
|---|---|
| `NBC_VW_TEST_ITEM` | Nome de um item Login que existe no cofre |
| `NBC_ZBX_TEST_HOST` | Nome de um host do Zabbix vinculado ao template "netbox-compare drift" |
| `NBC_ZBX_VERIFY` | Caminho de um certificado de CA para o Zabbix. Deixe comentada para usar as CAs do sistema. |
| `NBC_ZBX_TRAPPER` | Opcional: `host[:porta]` de um Zabbix server ou proxy, para testar também o transporte *trapper* |

Nos testes, não deixe `NBC_VW_VERIFY` ou `NBC_ZBX_VERIFY` vazias: um valor vazio desativa a verificação TLS. Comente a linha.

### 4. Configurar o NetBox

Edite `/opt/netbox/netbox/netbox/configuration.py`. No início do arquivo, carregue o `.env`:

```python
import os
from pathlib import Path

# Carrega os segredos do netbox-compare em os.environ.
for line in Path("/opt/netbox-compare/.env").read_text().splitlines():
    line = line.strip()
    if line and not line.startswith("#") and "=" in line:
        key, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]  # remove as aspas em volta do valor
        os.environ.setdefault(key.strip(), value)
```

Depois, altere a definição `PLUGINS` que já existe no arquivo e defina `PLUGINS_CONFIG` (que vem comentada na instalação padrão). O exemplo usa Vaultwarden, NAPALM (Huawei VRP) e Zabbix; ajuste o slug da *platform* e remova os módulos que não instalou:

```python
PLUGINS = ["netbox_compare"]

PLUGINS_CONFIG = {
    "netbox_compare": {
        "credentials": [
            {
                "module": "vaultwarden",
                "config": {
                    "url": os.environ.get("NBC_VW_URL", ""),
                    "client_id": os.environ.get("NBC_VW_CLIENT_ID", ""),
                    "client_secret": os.environ.get("NBC_VW_CLIENT_SECRET", ""),
                    "email": os.environ.get("NBC_VW_EMAIL", ""),
                    "master_password": os.environ.get("NBC_VW_MASTER_PASSWORD", ""),
                    # Caminho de uma CA própria; sem a variável, usa as CAs do sistema.
                    "verify": os.environ.get("NBC_VW_VERIFY") or True,
                },
            },
        ],
        "connections": [
            {
                "module": "napalm",
                "config": {
                    "platforms": {
                        "huawei-vrp": {"driver": "huawei_vrp", "timeout": 60},
                    },
                },
            },
        ],
        "notifications": [
            {
                "module": "zabbix",
                "config": {
                    "url": os.environ.get("NBC_ZBX_URL", ""),
                    "token": os.environ.get("NBC_ZBX_TOKEN", ""),
                },
            },
        ],
    },
}
```

| Chave | Padrão | Descrição |
|---|---|---|
| `credentials` | `[]` | Módulos de credenciais, em ordem. Vale o primeiro que resolver o equipamento. |
| `connections` | `[]` | Módulos de conexão, em ordem. O equipamento usa o primeiro que declarar a sua *platform*. |
| `notifications` | `[]` | Módulos de notificação. Cada agendamento escolhe quais usar. |

Todas as opções de cada módulo estão no README do pacote: [Vaultwarden](packages/credentials-vaultwarden), [NAPALM](packages/connection-napalm) e [Zabbix](packages/notification-zabbix).

### 5. Aplicar as migrações e reiniciar

```bash
cd /opt/netbox/netbox
sudo /opt/netbox/venv/bin/python manage.py migrate netbox_compare
sudo systemctl restart netbox netbox-rq
```

A migração cria uma política de comparação padrão. O `.env` é lido sempre que o NetBox carrega a configuração; depois de alterá-lo, reinicie os dois serviços.

### 6. Preparar os serviços externos

**Vaultwarden**

1. Use uma conta dedicada ao netbox-compare, com um item do tipo **Login** para cada equipamento, com o **mesmo nome** do equipamento no NetBox e com usuário e senha preenchidos.
2. Gere a chave de API da conta (cofre web → Configurações da conta → Segurança → Chaves → Ver chave de API) e coloque-a no `.env`.

**Zabbix**

1. Importe [`contrib/zabbix_template.yaml`](contrib/zabbix_template.yaml) (Data collection → Templates → Import).
2. Vincule o template "netbox-compare drift" aos hosts dos equipamentos. O nome do host deve ser igual ao nome do equipamento no NetBox (ou mapeado na opção `hosts` do módulo).
3. Crie um token de API (Users → API tokens) de um usuário com acesso a esses hosts e coloque-o no `.env`.

### 7. Preparar os dados no NetBox

Para que um equipamento possa ser comparado, ele precisa ter:

- uma **platform** cujo *slug* esteja configurado em um módulo de conexão (ex.: `huawei-vrp`);
- um **IP primário**, que é o endereço usado para conectar;
- credenciais resolvíveis por um módulo de credenciais.

O NetBox não tem um campo para a versão do SO. Para compará-la, crie um *custom field* de texto em Device chamado `os_version`. Sem ele, a versão do SO fica "não comparável".

### 8. Verificar

Abra um equipamento no NetBox e clique em "Compare with device running configuration". O job roda em segundo plano e o relatório aparece na aba "Device comparison results" do equipamento. A página `/plugins/compare/modules/` (somente superusuários) mostra os módulos instalados e se cada um foi carregado.

### Atualizar o netbox-compare

```bash
cd /opt/netbox-compare
sudo git pull
sudo /opt/netbox/venv/bin/pip install -r /opt/netbox/local_requirements.txt
cd /opt/netbox/netbox
sudo /opt/netbox/venv/bin/python manage.py migrate netbox_compare
sudo systemctl restart netbox netbox-rq
```

### Adaptador MCP (opcional)

Permite que agentes consultem comparações, peçam novas comparações e executem os comandos liberados para eles. Roda separado do NetBox; a instalação e as permissões do token estão no [README do pacote](packages/mcp).

O adaptador não lê o `.env` acima. Defina estas variáveis na configuração do cliente MCP:

| Variável | Obrigatória | O que é |
|---|---|---|
| `NBC_MCP_NETBOX_URL` | sim | Endereço do NetBox, ex.: `https://netbox.exemplo.com.br` |
| `NBC_MCP_NETBOX_TOKEN` | sim | Token de API do NetBox, de um usuário dedicado ao agente |
| `NBC_MCP_VERIFY` | não | Caminho de um certificado de CA, ou `false` para desativar a verificação TLS. Vazia, usa as CAs do sistema. |

## Uso

- **Comparação manual**: botão na página do equipamento, com a política padrão ou outra escolhida.
- **Relatórios**: `/plugins/compare/comparisons/`. Para cada divergência o administrador escolhe corrigir a documentação, o equipamento ou nada. A correção no equipamento só é possível se o módulo de conexão suportar escrita, o que o módulo NAPALM não faz.
- **Políticas**: definem quais campos são comparados e a severidade de cada um.
- **Agendamentos**: equipamentos e tags, política, horário, recorrência e módulos de notificação. Jobs agendados nunca aplicam correções.
- **Modelos de comando**: comandos com parâmetros, executados em um equipamento. Toda execução fica registrada em "Command runs".
- **Módulos**: `/plugins/compare/modules/` (somente superusuários) mostra os módulos e permite mudar a prioridade dos módulos de conexão e de credenciais.
- **API REST**: `/api/plugins/compare/` (`policies`, `schedules`, `runs`, `comparisons`, `commands`, `command-runs`).

## Pacotes

| Pacote | Diretório | Função |
|---|---|---|
| `netbox-compare` | [`packages/plugin`](packages/plugin) | Plugin do NetBox: modelos, telas, jobs, comparação e API REST |
| `netbox-compare-core` | [`packages/core`](packages/core) | Modelo canônico e contratos dos módulos (sem Django) |
| `netbox-compare-napalm` | [`packages/connection-napalm`](packages/connection-napalm) | Módulo de conexão: lê os equipamentos via NAPALM |
| `netbox-compare-vaultwarden` | [`packages/credentials-vaultwarden`](packages/credentials-vaultwarden) | Módulo de credenciais: busca usuário e senha no Vaultwarden |
| `netbox-compare-zabbix` | [`packages/notification-zabbix`](packages/notification-zabbix) | Módulo de notificação: envia o resultado dos jobs agendados ao Zabbix |
| `netbox-compare-mcp` | [`packages/mcp`](packages/mcp) | Adaptador MCP sobre a API REST do plugin |

Os módulos são descobertos por *entry points*: basta instalar o pacote no mesmo ambiente do NetBox e configurá-lo em `PLUGINS_CONFIG`.

## Desenvolvimento

Requer [uv](https://docs.astral.sh/uv/).

```bash
uv sync                                            # ambiente com core e módulos
uv run pytest                                      # testes unitários
set -a; . ./.env; set +a; uv run pytest -m live    # testes contra Vaultwarden e Zabbix reais
uv run ruff check . && uv run ruff format --check .
```

O plugin não faz parte do workspace do uv, pois depende do NetBox. Para desenvolvê-lo, siga a seção [Instalação](#guia-de-instalação) usando `pip install -e` (modo editável) no venv de um NetBox local. O `contrib/netbox_configuration_snippet.py` é um exemplo de `PLUGINS_CONFIG` que lê os segredos do `.env` da raiz: copie `.env.example` e preencha. Os pacotes que usam variáveis de ambiente também têm um `.env.example` com a sua parte.
