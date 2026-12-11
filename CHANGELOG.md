# Changelog

## 0.4.0 (dez/2026): pacote do Mirante

- O Mirante (antigo Domínio Dashboards) passa a usar este pacote em vez de uma cópia própria.
- Conexões ODBC com `prefetch` ligado e `arraysize = 500` (menos idas e voltas em resultados grandes).
- Erro de conexão (SQLSTATE classe 08) descarta a conexão do pool em vez de devolvê-la quebrada.
- `DOMINIO_DASH_CONNECTION` procura primeiro a pasta e o Cofre do Mirante (`%APPDATA%\Mirante`,
  serviço `mirante`) e só depois os do Domínio Dashboards.
- `DOMINIO_MCP_CONEXOES=0` tira as ferramentas de conexão do servidor (para apps que cuidam das
  conexões na própria tela) e a menção a elas nas instruções.
- Script de usuário só de leitura cita o Mirante quando configurado com `app_nome="Mirante"`.

## 0.3.0 (dez/2026): nova conexão pelo chat

- Ferramentas `listar_conexoes`, `nova_conexao`, `usar_conexao` e `remover_conexao` (`conexoes.py`).
- O agente pede nome, usuário externo e host; a senha é digitada numa janela local com campo mascarado
  (processo separado, fora do canal MCP) e vai direto para o Cofre do Windows. Nunca passa pelo chat.
- A conexão é testada antes de salvar; erros voltam com a senha ocultada.
- Uso standalone: a conexão ativa escolhida pelo chat vale também nas próximas sessões.
- Sem interface gráfica: `dominio-mcp conexao-senha <id>` grava a senha pelo terminal.
- `keyring` passa a ser dependência obrigatória (o extra `cofre` continua aceito).
- Instruções do servidor citam `mapa_assunto`, `buscar_colunas` e o fluxo de nova conexão.

## 0.2.0 (dez/2026): pacote comum dos apps

- Traz a camada de dados evoluída no Domínio Dashboards e no BuscAI: pool de conexões ODBC, busca de
  colunas no catálogo, mapa curado (`mapa.py` + `data/mapa.json`), mascaramento LGPD (`privacy.py`) e
  áreas liberadas para a IA e checagem de permissões (`acesso.py`).
- Novo `runtime.configurar(...)`: o app informa nome, pasta de dados, variável da conexão ativa e serviço
  do Cofre. O pacote não importa mais nada de nenhum app (antes lia `%APPDATA%\DominioDashboards` e
  importava `dominio_dashboards.config`).
- `DOMINIO_DASH_CONNECTION` e `BUSCAI_CONNECTION` continuam valendo para o servidor MCP aberto pelos
  CLIs de IA dos apps.
- `exportar_csv` lê a pasta de exportação na hora (configurável por `configurar(export_dir=...)`).
- `acesso.reset()` e o script de usuário só de leitura citando o app configurado.
- Extra opcional `cofre` (`keyring`).
- Testes offline (pytest, ODBC falso): somente leitura, privacidade/acesso, catálogo, mapa e runtime.

## 0.1.0

- Servidor MCP somente leitura para o banco da Domínio via ODBC.
