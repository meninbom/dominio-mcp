# dominio-mcp

Servidor **MCP (Model Context Protocol)** somente leitura que conecta LLMs — Claude Desktop,
Claude Code, Cursor e outros clientes MCP — ao banco de dados do sistema **Domínio
(Thomson Reuters)** via **ODBC**, para fazer consultas em linguagem natural e, a partir
delas, montar dashboards, planilhas, relatórios e apresentações.

```
 Você: "Qual foi o faturamento mensal da empresa 12 em 2025? Faça um gráfico."
   │
   ▼
 Cliente de LLM (Claude Desktop / Claude Code / Cursor)
   │  chama ferramentas MCP (stdio)
   ▼
 dominio-mcp  ── guia, busca de tabelas, descrição de colunas, SELECT seguro, exportar CSV
   │  ODBC (pyodbc + driver SQL Anywhere 17)
   ▼
 Banco da Domínio (SQL Anywhere 17, dono "bethadba")
```

> Guia visual em PDF (7 páginas): [`docs/guia/guia-dominio-mcp.pdf`](docs/guia/guia-dominio-mcp.pdf)
> (fonte editável em [`docs/guia/guia-dominio-mcp.html`](docs/guia/guia-dominio-mcp.html)).

---

## Sumário

1. [O que ele faz (e o que não faz)](#1-o-que-ele-faz-e-o-que-não-faz)
2. [Ferramentas expostas](#2-ferramentas-expostas)
3. [Pré-requisitos](#3-pré-requisitos)
4. [Instalação](#4-instalação)
5. [Configuração (.env)](#5-configuração-env)
6. [Descobrindo os dados de conexão da sua máquina](#6-descobrindo-os-dados-de-conexão-da-sua-máquina)
7. [Testando a conexão](#7-testando-a-conexão)
8. [Registrando no cliente de LLM](#8-registrando-no-cliente-de-llm)
9. [Como o LLM encontra as tabelas certas](#9-como-o-llm-encontra-as-tabelas-certas)
10. [Segurança e LGPD](#10-segurança-e-lgpd)
11. [Exemplos de perguntas](#11-exemplos-de-perguntas)
12. [Solução de problemas](#12-solução-de-problemas)
13. [Estrutura do projeto](#13-estrutura-do-projeto)
14. [Limitações conhecidas e próximos passos](#14-limitações-conhecidas-e-próximos-passos)

---

## 1. O que ele faz (e o que não faz)

| Objetivo | Situação |
|---|---|
| Acesso ao banco da Domínio fora do sistema | ✅ Via ODBC, na máquina onde o banco roda (ou pela rede, se o servidor aceitar TCP/IP) |
| LLM consultando em linguagem natural | ✅ O LLM gera o SQL; o MCP dá o mapa do banco e executa com segurança |
| Achar tabelas pelo assunto | ✅ Busca em ~5 mil tabelas e ~60 mil colunas pelas descrições do próprio banco |
| Dados para dashboards / apresentações | ✅ Resultado em JSON (até 500 linhas) ou CSV (até 50 mil linhas) |
| Desenhar o dashboard / gerar o PowerPoint | ➖ Feito pelo cliente de LLM (artifacts, skills de pptx/xlsx, Excel, Power BI) |
| Dashboards que atualizam sozinhos | ❌ Cada resposta é um retrato do momento — use Power BI/Excel via ODBC para isso |
| Uso pela web (claude.ai, ChatGPT web) | ❌ Transporte é `stdio` (local). Exigiria um MCP HTTP remoto com autenticação |
| Escrita no banco | ❌ Por projeto: somente leitura |

## 2. Ferramentas expostas

| Ferramenta | Para quê |
|---|---|
| `guia_dominio` | Regras do dialeto SQL Anywhere, fluxo recomendado, vocabulário da Domínio e colunas já confirmadas das tabelas principais |
| `testar_conexao` | Versão do SQL Anywhere, nome do banco e usuário conectado |
| `listar_empresas` | Empresas cadastradas (`bethadba.geempre`), com filtro por nome ou CNPJ |
| `mapa_assunto` | **Ponto de partida** para assuntos conhecidos: tabelas principais, junções, armadilhas e consultas de exemplo do mapa curado |
| `buscar_tabelas` | Acha tabelas pelo assunto (nome + descrição de tabelas e colunas, ignora acentos) |
| `buscar_colunas` | Acha um campo específico (ex.: chave da NF-e, CFOP, data de admissão) em ~60 mil colunas |
| `listar_tabelas` | Lista tabelas por prefixo de nome (`LIKE`), com descrição e nº aproximado de linhas |
| `descrever_tabela` | Colunas, tipos, nulos, chave primária e **descrição de cada coluna** |
| `amostra` | Primeiras linhas de uma tabela (opcionalmente filtrando por `codi_emp`) |
| `consultar` | Executa **um** `SELECT`/`WITH` e devolve colunas + linhas (`truncated=true` se havia mais) |
| `exportar_csv` | Salva o resultado de um `SELECT` em CSV (`;`, UTF-8 com BOM — abre direto no Excel) |
| `listar_conexoes` | Conexões cadastradas (sem senha) e qual está ativa |
| `nova_conexao` | Cria uma conexão nova pelo chat: o agente pede nome, usuário externo e host; a senha é digitada numa janela local |
| `usar_conexao` | Troca a conexão ativa (`env` volta ao `.env`) |
| `remover_conexao` | Remove uma conexão e apaga a senha dela do Cofre |

Também há o recurso `dominio://guia` (mesmo conteúdo de `guia_dominio`) para clientes que usam *resources*.

## 3. Pré-requisitos

- **Windows** com a Domínio instalada (ou acesso de rede ao servidor da Domínio).
- **Driver ODBC "SQL Anywhere 17" de 64 bits.** Ele vem com a instalação da Domínio
  (`C:\Program Files\SQL Anywhere 17\Bin64`). Confira com:
  ```powershell
  Get-OdbcDriver | Where-Object Name -like 'SQL Anywhere*'
  ```
- **[uv](https://docs.astral.sh/uv/)** (gerencia Python e dependências). Instalação:
  ```powershell
  powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
  ```
- **Um usuário de banco para acesso externo** (ex.: `EXTERNO`), de preferência só com permissão de leitura.
  Se você não tem, solicite ao suporte da Domínio / responsável pelo banco.

> Por que 64 bits? O Python instalado pelo `uv` é 64 bits e só enxerga drivers ODBC de 64 bits.
> Os DSNs que a Domínio cria (ex.: `Contabil`) são de 32 bits — por isso o servidor **não usa DSN**:
> ele monta a string de conexão direto com o driver de 64 bits.

## 4. Instalação

```powershell
git clone https://github.com/meninbom/dominio-mcp.git
cd dominio-mcp
$env:UV_PROJECT_ENVIRONMENT="$env:LOCALAPPDATA\dominio-mcp-venv"
uv sync
```

O ambiente virtual fica em `%LOCALAPPDATA%\dominio-mcp-venv` (fora da pasta do projeto) para evitar
o limite de 260 caracteres de caminho do Windows, que quebra a instalação em pastas profundas.

> Se mover a pasta do projeto, rode `uv sync` de novo (o pacote é instalado em modo editável e aponta
> para o caminho da pasta).

## 5. Configuração (.env)

Copie o exemplo e edite:

```powershell
Copy-Item .env.example .env
notepad .env
```

| Variável | Padrão | Descrição |
|---|---|---|
| `DOMINIO_UID` | — | Usuário do banco (ex.: `EXTERNO`) |
| `DOMINIO_PWD` | — | Senha. **Só no `.env`**, nunca em chat ou no Git |
| `DOMINIO_SERVER` | `Contabil` | Nome do **servidor/motor** SQL Anywhere (veja a seção 6) |
| `DOMINIO_DATABASE` | `Contabil` | Nome do banco dentro do servidor |
| `DOMINIO_DRIVER` | `SQL Anywhere 17` | Nome do driver ODBC de 64 bits |
| `DOMINIO_HOST` | — | `IP:porta` para acesso pela rede (normalmente porta `2638`) |
| `DOMINIO_AUTOSTART` | `0` | `1` = sobe o banco local sozinho se a Domínio estiver fechada |
| `DOMINIO_DBFILE` | `C:\Contabil\Dados\Contabil.db` | Arquivo do banco usado no autostart |
| `DOMINIO_CHARSET` | `windows-1252` | Codificação dos textos |
| `DOMINIO_CONN_STR` | — | String ODBC completa (substitui todos os campos acima) |
| `DOMINIO_MAX_ROWS` | `500` | Máximo de linhas devolvidas ao LLM por consulta |
| `DOMINIO_QUERY_TIMEOUT` | `60` | Tempo máximo de cada consulta (segundos) |
| `DOMINIO_EXPORT_DIR` | `Documentos\dominio-exports` | Pasta dos CSVs gerados por `exportar_csv` |
| `DOMINIO_CATALOG_TTL` | `3600` | Segundos que o catálogo de tabelas fica em cache para `buscar_tabelas` |
| `DOMINIO_CATALOG_OWNER` | `bethadba` | Dono das tabelas indexadas na busca |
| `DOMINIO_ENV_FILE` | `<projeto>\.env` | Caminho alternativo do `.env` (útil na config do cliente) |

### Nova conexão pelo chat

Não é preciso editar o `.env` para conectar em outro banco. Peça ao agente, por exemplo:
*"Quero conectar no banco do cliente Norte."* O fluxo é:

1. O agente pergunta **nome da conexão**, **usuário externo** (ex.: `EXTERNO`) e, se o banco estiver em
   outra máquina, o **host:porta** (ex.: `192.168.0.10:2638`). Servidor e banco têm padrão `Contabil`.
2. O agente chama `nova_conexao`. O servidor MCP abre **uma janela no seu computador** com campo
   mascarado para a **senha**. A senha não passa pelo chat nem pelo modelo.
3. A conexão é **testada antes de ser salva**. Se falhar, nada é gravado e o agente mostra o erro
   (com a senha ocultada).
4. Se der certo, o perfil vai para `%APPDATA%\dominio-mcp\settings.json` (sem senha), a senha vai para o
   **Cofre do Windows** (`dominio-mcp` / `db_pwd:<id>`) e a conexão passa a ser a ativa, inclusive nas
   próximas sessões.

`listar_conexoes`, `usar_conexao` e `remover_conexao` completam o ciclo. Sem interface gráfica (ex.: servidor
remoto), o perfil é salvo sem senha e o agente orienta rodar `dominio-mcp conexao-senha <id>` no terminal.
Quando um app (Mirante ou BuscAI) abre o servidor, os perfis vão para a pasta e o Cofre do app.

## 6. Descobrindo os dados de conexão da sua máquina

**Nome do servidor ≠ nome do DSN.** O ponto que mais confunde: o `ServerName` é o nome com que o motor
`dbsrv17` foi iniciado. Quando a Domínio inicia o motor sem `-n <nome>`, o nome vira o **nome do
arquivo do banco** (ex.: `Contabil.db` → servidor `Contabil`), mesmo que o DSN se chame `BRA`.

Veja o motor que está rodando e o arquivo aberto:

```powershell
Get-CimInstance Win32_Process -Filter "Name like 'dbsrv%'" | Select-Object ProcessId, CommandLine
```

Veja a configuração dos DSNs da Domínio (32 bits), sem exibir senhas:

```powershell
Get-OdbcDsn -Platform 32-bit | Select-Object Name, DriverName
Get-ItemProperty 'HKLM:\SOFTWARE\WOW6432Node\ODBC\ODBC.INI\Contabil'
```

Pontos de atenção:

- **`-x none` na linha de comando** = o motor não aceita rede, só conexões da própria máquina.
  Para acessar de outro computador, o servidor da Domínio precisa rodar com `-x tcpip` e você usa
  `DOMINIO_HOST=IP:2638`.
- Se a Domínio estiver fechada, não há motor rodando: abra a Domínio ou use `DOMINIO_AUTOSTART=1`.

## 7. Testando a conexão

```powershell
& "$env:LOCALAPPDATA\dominio-mcp-venv\Scripts\python.exe" -c "import dominio_mcp as m; print(m.testar_conexao()); print(m.buscar_tabelas('notas de saida', 3)['resultados'])"
```

Saída esperada (exemplo): `{'versao': '17.0.11.7312', 'banco': 'Contabil', 'usuario': 'EXTERNO'}`
seguida das tabelas `efsaidas`, `efimpsai`, …

Para inspecionar as ferramentas interativamente, use o MCP Inspector (requer Node.js):

```powershell
npx @modelcontextprotocol/inspector "$env:LOCALAPPDATA\dominio-mcp-venv\Scripts\python.exe" -m dominio_mcp
```

## 8. Registrando no cliente de LLM

O servidor é iniciado pelo cliente com `dominio-mcp.exe` (ou `python.exe -m dominio_mcp`), ambos no
venv, usando o transporte **stdio**.

### Claude Code

Use `add-json` (no PowerShell, `claude mcp add ... -e X=Y -- comando` falha: o `-e` consome os
argumentos seguintes e o wrapper `claude.ps1` engole o `--`). O `uv sync` cria o executável
`dominio-mcp.exe` no venv, que dispensa o `-m`:

```powershell
$cfg = @{ type = 'stdio'; command = "$env:LOCALAPPDATA\dominio-mcp-venv\Scripts\dominio-mcp.exe"; args = @(); env = @{ DOMINIO_ENV_FILE = "C:\caminho\dominio-mcp\.env" } } | ConvertTo-Json -Compress
claude mcp add-json dominio $cfg --scope user
```

Confira com `claude mcp get dominio` (deve mostrar `Status: ✔ Connected`). Para remover:
`claude mcp remove dominio -s user`.

### Claude Desktop

Edite `%APPDATA%\Claude\claude_desktop_config.json` (barras invertidas duplicadas no JSON):

```json
{
  "mcpServers": {
    "dominio": {
      "command": "C:\\Users\\<voce>\\AppData\\Local\\dominio-mcp-venv\\Scripts\\python.exe",
      "args": ["-m", "dominio_mcp"],
      "env": { "DOMINIO_ENV_FILE": "C:\\caminho\\dominio-mcp\\.env" }
    }
  }
}
```

Reinicie o Claude Desktop; as ferramentas aparecem no ícone de ferramentas do chat.

### Cursor / outros clientes MCP

Mesma configuração: comando = `python.exe` do venv, argumentos = `-m dominio_mcp`,
variável `DOMINIO_ENV_FILE` apontando para o `.env`.

## 9. Como o LLM encontra as tabelas certas

O banco da Domínio tem **~5.100 tabelas** com nomes curtos (`efmvspro`, `fobasesserv`…). O servidor
resolve isso em camadas:

1. **Instruções do servidor** orientam o LLM a ler o guia e começar pela busca.
2. **`guia_dominio`** traz o dialeto SQL Anywhere (`TOP` em vez de `LIMIT`, funções de data),
   os prefixos de módulo, o vocabulário da Domínio e as colunas confirmadas das tabelas principais.
3. **`buscar_tabelas`** pesquisa no **nome e na descrição** de tabelas e colunas — o próprio banco
   traz descrição para ~97% das tabelas (`SYS.SYSREMARK`) e ~93% das colunas. O catálogo é lido uma
   vez (~1,5 s) e as buscas levam ~10 ms. A pontuação prioriza:
   - termo no nome/descrição da tabela (muito mais que termo achado só em colunas);
   - tabelas que casam mais termos da pergunta;
   - tabelas com mais dados (as de movimento);
   - e rebaixa tabelas vazias, temporárias e de parâmetros com centenas de colunas.
4. **`descrever_tabela`** mostra as colunas reais com o significado de cada uma (inclusive códigos,
   ex.: `stat_emp` = A ativa / I inativa / …), evitando SQL com colunas inventadas.

**Prefixos de módulo:** `ge` geral/empresas · `ct` contabilidade · `ef` escrita fiscal ·
`fo` folha · `pa`/`PM` patrimônio · `HR` honorários/financeiro do escritório.

**Vocabulário da Domínio** (sinônimos úteis na busca):

| Você diz | A Domínio chama de |
|---|---|
| rubrica / verba | **evento** (`foeventos`, `FOLANCAMENTOS_EVENTOS`, `fobasesserv`) |
| faturamento / vendas | **nota de saída** (`efsaidas`) + **serviço** (`efservicos`) |
| compras | **nota de entrada** (`efentradas`) |
| impostos por nota | `efimpsai`, `efimpent`, `efimpser` |
| apuração de impostos | **saldo dos impostos** (`efsdoimp`) |
| itens das notas | **produtos** (`efmvspro`, `efmvepro`) |
| patrimônio | **bem**, **depreciação** (`pabens`, `PM*`) |

## 10. Segurança e LGPD

**Proteções no servidor**

- Aceita apenas **uma** instrução `SELECT` ou `WITH … SELECT` (sem `;` no meio).
- Bloqueia `INSERT/UPDATE/DELETE/MERGE/TRUNCATE/DROP/ALTER/CREATE/GRANT/REVOKE`, `CALL/EXEC`,
  `SELECT … INTO`, `FOR UPDATE`, `UNLOAD`, procedimentos `xp_*`/`sa_*`/`sp_*` e leitura de arquivos
  (`OPENSTRING`, `read_client_file`). Comentários e textos entre aspas são ignorados na checagem.
- Conexão com `isolation_level = 0`: leitura sem bloqueios, **não trava** quem está usando a Domínio.
- `request_timeout` no servidor de banco limita consultas pesadas.
- Limite de linhas devolvidas ao LLM (`DOMINIO_MAX_ROWS`).

> O driver SQL Anywhere não aceita o modo ODBC `readonly` (erro `HYC00`), então a proteção é feita
> pela validação acima. **A proteção definitiva é o usuário do banco ter só permissão de leitura** —
> confirme isso com o responsável pelo banco.

**Credenciais**: ficam apenas no `.env`, que está no `.gitignore`. Nunca cole a senha em chat.

**LGPD**: com Claude Desktop/Cursor, o resultado das consultas é enviado ao provedor do modelo.
Isso pode incluir razão social e CNPJ de clientes e, se consultados, **CPF, salários e dados de
empregados** (tabelas `fo*`). Defina com o escritório quais áreas podem ser consultadas por IA
e prefira consultas agregadas (totais) em vez de dados linha a linha.

## 11. Exemplos de perguntas

- "Liste as empresas ativas com código e CNPJ."
- "Faturamento mensal (notas de saída + serviços, sem canceladas) da empresa 12 em 2025, em gráfico de barras."
- "Top 10 fornecedores por valor de entradas no último trimestre da empresa 5."
- "Quais impostos foram destacados nas notas de saída de março? Agrupe por imposto."
- "Quantos empregados ativos por empresa? Exporte para CSV."
- "Monte um resumo do ano da empresa 3 e transforme em uma apresentação de 5 slides."

## 12. Solução de problemas

| Erro | Causa provável | Solução |
|---|---|---|
| `Database server not found (-100)` | Motor não está rodando ou `DOMINIO_SERVER` errado | Abra a Domínio; confira o nome real do servidor (seção 6); ou `DOMINIO_AUTOSTART=1` |
| `Driver not capable (HYC00)` | Atributo ODBC não suportado pelo driver | Já tratado no código; se aparecer em outra versão, abra uma issue |
| `Data source name not found` | Driver de 64 bits ausente / nome do driver errado | Verifique `Get-OdbcDriver`; ajuste `DOMINIO_DRIVER` |
| `Invalid user ID or password` | Credenciais erradas | Revise `DOMINIO_UID`/`DOMINIO_PWD` no `.env` |
| `Credenciais não configuradas` | `.env` não encontrado | Crie o `.env` ou aponte `DOMINIO_ENV_FILE` |
| `Failed to persist temporary file` no `uv sync` | Caminho longo (> 260 caracteres) | Use `UV_PROJECT_ENVIRONMENT` como na seção 4 |
| Acentos estranhos nos textos | Codificação | Ajuste `DOMINIO_CHARSET` (ex.: `UTF-8`) |
| Consulta cancelada | Passou de `DOMINIO_QUERY_TIMEOUT` | Agregue no SQL (`GROUP BY`) ou aumente o limite |

## 13. Estrutura do projeto

```
dominio-mcp/
├── src/dominio_mcp/
│   ├── __init__.py   # servidor MCP e definição das ferramentas
│   ├── __main__.py   # permite "python -m dominio_mcp"
│   ├── runtime.py    # configurar(...): app, pasta de dados, conexão ativa, Cofre, .env
│   ├── db.py         # pool ODBC, validação somente leitura, execução de SELECT
│   ├── catalog.py    # catálogo em cache + busca de tabelas e colunas
│   ├── mapa.py       # mapa curado das tabelas (data/mapa.json)
│   ├── conexoes.py   # nova conexão pelo chat: perfis, senha em janela local e no Cofre
│   ├── acesso.py     # áreas liberadas para a IA e permissões do usuário do banco
│   ├── privacy.py    # mascaramento LGPD (CPF, salário...) nas respostas para a IA
│   └── guide.py      # guia do banco Domínio entregue ao LLM
├── tests/            # pytest, 100% offline (ODBC falso)
├── pyproject.toml    # dependências: mcp, pyodbc, python-dotenv, keyring
└── uv.lock
```

Dependências: [`mcp`](https://github.com/modelcontextprotocol/python-sdk) 2.x (classe `MCPServer`),
[`pyodbc`](https://github.com/mkleehammer/pyodbc), [`python-dotenv`](https://github.com/theskumar/python-dotenv).

### Uso como pacote comum (Mirante e BuscAI)

Este repositório é a **fonte única** da camada de dados dos apps. Eles não copiam mais `src/dominio_mcp/`:
dependem do pacote por tag.

```toml
# pyproject.toml do app
dependencies = ["dominio-mcp[cofre] @ git+https://github.com/meninbom/dominio-mcp.git@v0.3.0"]
```

No boot, cada app chama `configurar` uma vez, antes de consultar o banco:

```python
import dominio_mcp

dominio_mcp.configurar(
    app_nome="BuscAI",                 # pasta em %APPDATA% (settings.json e .env do app)
    env_conexao="BUSCAI_CONNECTION",   # variável com o id do perfil de conexão ativo
    servico_cofre="buscai",            # serviço do Cofre do Windows com a senha (db_pwd:<id>)
)
```

| Parâmetro | Padrão | Para quê |
|---|---|---|
| `app_nome` | `dominio-mcp` | Nome do app; define `pasta_dados` quando ela não é informada e o texto do script de usuário só de leitura. |
| `pasta_dados` | `%APPDATA%\<app_nome>` | Onde ficam o `.env` e o `settings.json` (lista `connections`) do app. |
| `env_conexao` | `DOMINIO_CONNECTION` | Variável com o id do perfil ativo (`env` = usar só o `.env`). |
| `servico_cofre` | nenhum | Serviço do `keyring` de onde sai a senha do perfil. |
| `env_file`, `export_dir` | `DOMINIO_ENV_FILE`, `DOMINIO_EXPORT_DIR` | `.env` explícito e pasta dos CSV do `exportar_csv`. |
| `carregador_conexao` | nenhum | Função `(id) -> {DOMINIO_*: valor}` para o app resolver o perfil por conta própria. |

O servidor MCP que os CLIs de IA abrem (`python -m dominio_mcp`) recebe só a variável da conexão. Por
compatibilidade, `DOMINIO_DASH_CONNECTION` (Mirante; antes Domínio Dashboards) e `BUSCAI_CONNECTION`
continuam reconhecidas: o pacote acha a pasta e o serviço do Cofre de cada app sozinho. Para outro app,
use `DOMINIO_APP_NAME`, `DOMINIO_DATA_DIR`, `DOMINIO_CONNECTION_ENV` e `DOMINIO_KEYRING_SERVICE`.
Um app que cuida das conexões na própria tela passa `DOMINIO_MCP_CONEXOES=0` para o servidor não
oferecer `nova_conexao`, `usar_conexao` e `remover_conexao` aos agentes.

Testes: `uv sync --group dev` e `uv run pytest -q`.

## 14. Limitações conhecidas e próximos passos

- Transporte apenas `stdio` (clientes locais). Próximo passo para uso em rede/web: transporte HTTP + autenticação.
- Sem log de auditoria das consultas feitas pela IA.
- Sem relatórios padrão validados (DRE, balancete, custo da folha) — o exemplo de saldo contábil no
  guia ainda não foi validado contra dados reais.
- Busca por palavras (não semântica): termos que não aparecem nas descrições podem exigir sinônimos.
- Testado com SQL Anywhere 17.0.11 e a versão do banco Domínio desta instalação; nomes de colunas
  podem variar entre versões — por isso o LLM é instruído a confirmar com `descrever_tabela`.
