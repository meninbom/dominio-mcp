# Próximos passos: extrair a camada de IA e de conexões dos apps

A versão 0.2.0 tornou este pacote a fonte única da **camada de dados** (`dominio_mcp`). Os apps
Domínio Dashboards e BuscAI ainda têm, cada um, a sua cópia de `ai.py`, `modelos.py`, `conversas.py`
e `config.py`. Comparação feita em dez/2026, ignorando fim de linha e espaços:

| Módulo | Linhas diferentes | O que muda de um app para o outro |
|---|---|---|
| `conversas.py` | 2 | Só a docstring (nome da pasta). Pode vir para cá já. |
| `modelos.py` | 23 | Mensagens de erro ao listar modelos (o Dashboards explica mais; vale adotar a versão dele) e o resumo da conversa ao trocar de provedor, que descreve os itens próprios de cada app (gráfico/documento × campos/consulta). |
| `config.py` | 58 | Nome do app, serviço do Cofre, pastas extras do Dashboards (dashboards, documentos, marca) e a importação de conexões do Dashboards que só o BuscAI tem. A parte de conexões (perfis, senha no Cofre, `profile_env`, `apply_connection_env`) é igual e já tem equivalente aqui em `runtime.perfil_para_env` / `aplicar_conexao_ambiente`. |
| `ai.py` | 73 | Os cinco provedores são iguais. Mudam: os blocos que os CLIs devolvem (```` ```dashboard``` ````/```` ```documento``` ```` × ```` ```campos``` ````/```` ```consulta``` ````), o tratamento de cada bloco e a variável da conexão passada ao servidor MCP. |

## Proposta

1. **`dominio_mcp.conexoes`**: perfis de conexão, senha no Cofre e importação de outro app, a partir de
   `config.py`. Cada app passa só nome, serviço do Cofre e pastas. Aproveita `runtime.perfil_para_env`.
2. **`dominio_mcp.conversas`**: o histórico de conversas, com a pasta vinda de `configurar`.
3. **`dominio_mcp.ia`** (extra opcional `ia`, com `anthropic` e `openai`): provedores, lista de modelos e
   troca de provedor. O que é próprio de cada app entra por registro:
   - `blocos={"campos": tratar_campos, ...}`: nomes dos blocos ```` ``` ```` que os CLIs devolvem e a
     função que executa cada um;
   - `resumir_item(item) -> str | None`: como cada item próprio aparece no resumo ao trocar de provedor;
   - as ferramentas extras (`registrar_campos`, `propor_consulta`, gráficos, documentos) continuam no
     `tools.py` de cada app.
4. Mensagens: adotar as do Dashboards (mais explicativas) nos dois apps.

Fazer depois que os dois apps estiverem dependendo da 0.2.0, com os testes de `ai`/`modelos` de cada app
rodando contra o pacote antes de apagar as cópias.
