"""Servidor MCP somente leitura para o banco da Domínio (Thomson Reuters) via ODBC."""

from __future__ import annotations

import csv
import os
import re
from typing import Any

from . import runtime
from .runtime import configurar, configuracao  # noqa: F401  (API pública para os apps)

# Carrega o .env e, quando um app abriu este servidor com outra conexão escolhida, o perfil dela
# (lido pelo id no settings.json do app, com a senha do Cofre): a senha não passa por linha de
# comando nem por arquivo temporário. Os apps chamam configurar(...) no boot; ver runtime.py.
runtime.inicializar_ambiente()

from . import acesso, catalog, conexoes, db, mapa, privacy  # noqa: E402
from .guide import GUIA  # noqa: E402

_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_mcp_server: Any = None


def _guard_sql(sql: str) -> None:
    if privacy.enabled_in_mcp():
        acesso.checar_sql(sql)


def _guard_table(tabela: str) -> None:
    if privacy.enabled_in_mcp():
        acesso.checar_tabela(tabela)


def _out(r: dict[str, Any]) -> dict[str, Any]:
    """Com DOMINIO_AI_MASK=1 (uso pelo app de dashboards), mascara dados pessoais (LGPD)."""
    return privacy.for_ai(r) if privacy.enabled_in_mcp() else r


def _split_table(name: str) -> tuple[str, str]:
    owner, _, table = name.rpartition(".")
    owner = owner or "bethadba"
    if not (_IDENT.match(owner) and _IDENT.match(table)):
        raise ValueError(f"Nome de tabela inválido: {name!r}")
    return owner, table


def guia_dominio() -> str:
    """Guia do modelo de dados da Domínio e do dialeto SQL Anywhere. Leia antes da primeira consulta."""
    return GUIA + "\n\n" + mapa.modulos_texto()


def testar_conexao() -> dict[str, Any]:
    """Verifica se o banco responde e mostra versão, banco e usuário conectados."""
    r = db.run_select(
        "SELECT PROPERTY('ProductVersion') AS versao, DB_NAME() AS banco, CURRENT USER AS usuario",
        check=False,
    )
    return dict(zip(r["columns"], r["rows"][0]))


def listar_empresas(filtro: str = "", max_linhas: int = 200) -> dict[str, Any]:
    """Lista as empresas cadastradas (bethadba.geempre). `filtro` busca por parte do nome ou CNPJ."""
    sql = (
        "SELECT codi_emp, nome_emp, cgce_emp FROM bethadba.geempre "
        "WHERE ? = '' OR nome_emp LIKE ? OR cgce_emp LIKE ? ORDER BY codi_emp"
    )
    like = f"%{filtro}%"
    return db.run_select(sql, [filtro, like, like], max_linhas, check=False)


def buscar_tabelas(termos: str, limite: int = 15, incluir_vazias: bool = False) -> dict[str, Any]:
    """PONTO DE PARTIDA para achar tabelas a partir do pedido do usuário.
    Busca palavras-chave (ex.: 'rubrica folha departamento', 'imposto nota saida', 'bem depreciacao')
    no nome e na DESCRIÇÃO das tabelas e das colunas da Domínio, ignorando acentos/maiúsculas.
    Retorna as tabelas mais relevantes com descrição, nº aproximado de linhas e colunas que casaram.
    Use termos de negócio em português (2–4 palavras); refaça com sinônimos se não achar
    (na Domínio: rubrica = 'evento', faturamento = 'nota saida'/'servico', patrimônio = 'bem').
    Por padrão ignora tabelas vazias (incluir_vazias=true para vê-las)."""
    r = catalog.search(termos, limite, incluir_vazias)
    return acesso.filtrar(r) if privacy.enabled_in_mcp() else r


def _guard_column_scope(modulo: str, tabela: str) -> None:
    if tabela:
        t = tabela.rpartition(".")[2].strip()
        if t and not acesso.permitida(t):
            acesso.checar_tabela(t)
    if modulo:
        prefs = catalog.resolve_modulo(modulo)
        if prefs and all(not acesso.permitida(p) for p in prefs):
            acesso.checar_tabela(prefs[0])


def buscar_colunas(
    termos: str,
    modulo: str = "",
    tabela: str = "",
    limite: int = 25,
    incluir_vazias: bool = False,
) -> dict[str, Any]:
    """Localiza COLUNAS/CAMPOS específicos em todo o catálogo da Domínio (~5 mil tabelas, ~60 mil+ colunas).
    Use quando o usuário perguntar em qual tabela e coluna fica um campo ou informação do sistema
    (ex.: 'chave acesso nfe', 'aliquota icms', 'cfop nota saida', 'data admissao', 'cbo', 'uf').
    Cruza nome técnico da coluna, comentário do banco, colunas curadas do mapa e contexto da tabela.
    Opcionalmente restrinja por `modulo` ('fiscal'/'ef', 'folha'/'fo', 'contabil'/'ct', 'geral'/'ge',
    'honorarios'/'hr', 'lalur'/'lr', 'patrimonio'/'pm') ou por `tabela` (nome ou trecho, ex.: 'efsaidas').
    Depois de obter candidatas, valide com `descrever_tabela` e `consultar` (preenchimento/amostra)
    para confirmar com segurança qual tabela.coluna corresponde ao campo."""
    if privacy.enabled_in_mcp():
        _guard_column_scope(modulo, tabela)
    r = catalog.search_columns(termos, modulo=modulo, tabela=tabela, limit=limite, incluir_vazias=incluir_vazias)
    return acesso.filtrar(r) if privacy.enabled_in_mcp() else r


def listar_tabelas(filtro: str = "%", dono: str = "bethadba", max_linhas: int = 500) -> dict[str, Any]:
    """Lista tabelas/views pelo NOME. `filtro` usa LIKE (ex.: 'ct%', '%empre%').
    Retorna dono, nome, descrição, tipo e número aproximado de linhas.
    Para procurar por assunto/descrição, use `buscar_tabelas`."""
    sql = (
        "SELECT u.user_name AS dono, t.table_name AS tabela, r.remarks AS descricao, "
        "t.table_type_str AS tipo, t.count AS linhas_aprox "
        "FROM SYS.SYSTAB t JOIN SYS.SYSUSER u ON u.user_id = t.creator "
        "LEFT JOIN SYS.SYSREMARK r ON r.object_id = t.object_id "
        "WHERE t.table_name LIKE ? AND (? = '' OR u.user_name = ?) "
        "ORDER BY u.user_name, t.table_name"
    )
    r = db.run_select(sql, [filtro, dono, dono], max_linhas, check=False)
    return acesso.filtrar(r) if privacy.enabled_in_mcp() else r


def descrever_tabela(tabela: str) -> dict[str, Any]:
    """Colunas de uma tabela (tipo, tamanho, nulos, chave primária). Aceita 'dono.tabela'
    ou só 'tabela' (assume dono bethadba)."""
    owner, table = _split_table(tabela)
    _guard_table(table)
    sql = (
        "SELECT cname AS coluna, coltype AS tipo, length AS tamanho, syslength AS escala, "
        "nulls AS aceita_nulo, in_primary_key AS pk, remarks AS comentario "
        "FROM SYS.SYSCOLUMNS WHERE creator = ? AND tname = ? ORDER BY colno"
    )
    r = db.run_select(sql, [owner, table], 1000, check=False)
    if not r["rows"]:
        raise ValueError(f"Tabela {owner}.{table} não encontrada. Use listar_tabelas.")
    m = mapa.info(table)
    if m:  # finalidade, granularidade, chave, junções e armadilhas do mapa curado
        r["mapa"] = m
    return r


def mapa_assunto(termos: str, limite: int = 4) -> dict[str, Any]:
    """Mapa curado de um ASSUNTO de negócio (ex.: 'faturamento', 'impostos apuracao icms',
    'ferias folha', 'lancamentos contabeis', 'honorarios'). Devolve os temas que casam, com as
    tabelas principais de cada um (finalidade, granularidade, chave, filtro de empresa, coluna de
    data, colunas importantes, junções e armadilhas) e consultas de exemplo já testadas.
    Use ANTES de buscar_tabelas quando o pedido for sobre um assunto conhecido."""
    r = mapa.assunto(termos, limite)
    return acesso.filtrar(r) if privacy.enabled_in_mcp() else r


def amostra(tabela: str, linhas: int = 10, codi_emp: int | None = None) -> dict[str, Any]:
    """Primeiras linhas de uma tabela para entender o conteúdo. Filtra por empresa se informado."""
    owner, table = _split_table(tabela)
    _guard_table(table)
    n = max(1, min(linhas, 100))
    sql = f'SELECT TOP {n} * FROM "{owner}"."{table}"'
    params: list[Any] = []
    if codi_emp is not None:
        sql += " WHERE codi_emp = ?"
        params.append(codi_emp)
    return _out(db.run_select(sql, params, n, check=False))


def consultar(sql: str, max_linhas: int = 500) -> dict[str, Any]:
    """Executa UMA consulta SELECT (dialeto SQL Anywhere) e devolve colunas e linhas.
    Somente leitura: INSERT/UPDATE/DELETE/DDL/procedures são bloqueados.
    Use TOP/GROUP BY para manter o resultado pequeno; `truncated=true` indica que havia mais linhas."""
    _guard_sql(sql)
    return _out(db.run_select(sql, None, max_linhas))


def exportar_csv(sql: str, nome_arquivo: str, max_linhas: int = 50000) -> dict[str, Any]:
    """Executa um SELECT e salva o resultado em CSV (separador ';', UTF-8 com BOM, abre no Excel)
    na pasta de exportação. Útil para alimentar dashboards, planilhas e apresentações."""
    _guard_sql(sql)
    r = db.run_select(sql, None, max_linhas)
    safe = re.sub(r"[^\w\-. ]", "_", nome_arquivo).strip() or "consulta"
    if not safe.lower().endswith(".csv"):
        safe += ".csv"
    pasta = runtime.resolver_export_dir()
    pasta.mkdir(parents=True, exist_ok=True)
    path = pasta / safe
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(r["columns"])
        w.writerows(r["rows"])
    return {"arquivo": str(path), "linhas": r["row_count"], "truncated": r["truncated"],
            "colunas": r["columns"]}


def listar_conexoes() -> dict[str, Any]:
    """Conexões de banco cadastradas (sem senha) e qual está ativa. `env` = a do arquivo .env."""
    return conexoes.listar()


def nova_conexao(
    nome: str,
    usuario: str,
    servidor: str = "Contabil",
    banco: str = "Contabil",
    host: str = "",
    ativar: bool = True,
) -> dict[str, Any]:
    """Cria uma NOVA conexão com um banco da Domínio e (por padrão) passa a usá-la.
    Antes de chamar, pergunte ao usuário: um nome para a conexão, o USUÁRIO EXTERNO do banco
    (ex.: EXTERNO), e, se o banco for de outra máquina, o host:porta (ex.: 192.168.0.10:2638).
    `servidor` é o nome do motor SQL Anywhere e `banco` o nome do banco (ambos normalmente 'Contabil').
    NUNCA peça nem aceite a SENHA no chat: esta ferramenta abre uma janela no computador do usuário
    com campo mascarado; a senha vai direto para o Cofre do Windows. Avise o usuário que a janela vai
    abrir. A conexão é testada antes de ser salva; se falhar, nada é gravado e o erro é devolvido."""
    return conexoes.nova(nome, usuario, servidor, banco, host, ativar=ativar)


def usar_conexao(id: str) -> dict[str, Any]:
    """Troca a conexão ativa pelo `id` de `listar_conexoes` ('env' volta ao arquivo .env).
    Se a senha não estiver no Cofre, abre a janela local para digitá-la (nunca peça no chat)."""
    return conexoes.usar(id)


def remover_conexao(id: str) -> dict[str, Any]:
    """Remove uma conexão cadastrada e apaga a senha dela do Cofre. Confirme com o usuário antes."""
    return conexoes.remover(id)


def guia_resource() -> str:
    """Guia do modelo de dados da Domínio."""
    return GUIA + "\n\n" + mapa.modulos_texto()


def _get_mcp():
    """Constrói o servidor MCP sob demanda (evita importar FastMCP/Starlette/Uvicorn no startup da GUI)."""
    global _mcp_server
    if _mcp_server is not None:
        return _mcp_server
    from mcp.server.mcpserver import MCPServer
    from mcp.types import ToolAnnotations

    ro = ToolAnnotations(readOnlyHint=True, openWorldHint=False)
    conexoes_ok = ferramentas_de_conexao()
    server = MCPServer(
        "dominio",
        instructions=(
            "Acesso SOMENTE LEITURA ao banco da Domínio (SQL Anywhere 17). Antes de escrever SQL, "
            "chame `guia_dominio` uma vez. Para um assunto de negócio, comece por `mapa_assunto` (tabelas "
            "principais, junções e consultas de exemplo do mapa curado); para achar outras tabelas use "
            "`buscar_tabelas` com palavras-chave; para localizar um campo/coluna específico do sistema use "
            "`buscar_colunas` (com filtro opcional de `modulo`/`tabela`) e valide candidatas com "
            "`descrever_tabela` e `consultar` antes de confirmar tabela.coluna. Filtre sempre por `codi_emp` "
            "(veja `listar_empresas`). Use `SELECT TOP n`, nunca LIMIT."
            + (" Para conectar em outro banco, pergunte nome da conexão, usuário externo e host (se for outra "
               "máquina) e chame `nova_conexao`: a senha é digitada numa janela local, NUNCA no chat."
               if conexoes_ok else "")
        ),
    )
    for fn in (
        guia_dominio, testar_conexao, listar_empresas, buscar_tabelas, buscar_colunas, listar_tabelas,
        descrever_tabela, mapa_assunto, amostra, consultar, exportar_csv,
    ):
        server.tool(annotations=ro)(fn)
    if conexoes_ok:
        cfg_conn = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False)
        for fn in (listar_conexoes, nova_conexao, usar_conexao):
            server.tool(annotations=ro if fn is listar_conexoes else cfg_conn)(fn)
        server.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=False))(
            remover_conexao)
    server.resource("dominio://guia", name="guia", mime_type="text/markdown")(guia_resource)
    _mcp_server = server
    return server


def ferramentas_de_conexao() -> bool:
    """As ferramentas de conexão (`nova_conexao`, `usar_conexao`...) ficam de fora quando o app que
    abriu o servidor cuida das conexões na própria tela (`DOMINIO_MCP_CONEXOES=0`)."""
    return os.getenv("DOMINIO_MCP_CONEXOES", "1").strip().lower() not in ("0", "false", "nao", "não")


def __getattr__(name: str):
    if name == "mcp":
        return _get_mcp()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def main() -> None:
    import sys

    if len(sys.argv) >= 3 and sys.argv[1] == "conexao-senha":
        raise SystemExit(conexoes.senha_pelo_terminal(sys.argv[2]))
    _get_mcp().run("stdio")
