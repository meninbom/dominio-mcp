"""Servidor MCP somente leitura para o banco da Domínio (Thomson Reuters) via ODBC."""

from __future__ import annotations

import csv
import os
import re
import sys
from pathlib import Path
from typing import Any

from dotenv import load_dotenv


def _app_dir() -> Path:
    appdata = os.getenv("APPDATA")
    if appdata:
        return Path(appdata) / "DominioDashboards"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "DominioDashboards"
    if sys.platform == "win32":
        return Path.home() / "DominioDashboards"
    xdg = os.getenv("XDG_CONFIG_HOME")
    return (Path(xdg) if xdg else Path.home() / ".config") / "DominioDashboards"


# .env ao lado do projeto (ou caminho em DOMINIO_ENV_FILE)
_ROOT = Path(__file__).resolve().parents[2]
_APP_ENV = _app_dir() / ".env"
load_dotenv(os.getenv("DOMINIO_ENV_FILE") or (_APP_ENV if _APP_ENV.exists() else _ROOT / ".env"))

# Aberto pelo app de dashboards com outra conexão escolhida: lê o perfil (e a senha, do Cofre do
# Windows) pelo id, para a senha não passar por linha de comando nem por arquivo temporário.
if os.getenv("DOMINIO_DASH_CONNECTION", "env") != "env":
    try:
        from dominio_dashboards import config as _dash_config

        _dash_config.apply_connection_env()
    except Exception:  # pragma: no cover - sem o app instalado, fica o .env
        pass

from . import acesso, catalog, db, mapa, privacy  # noqa: E402
from .guide import GUIA  # noqa: E402

EXPORT_DIR = Path(os.getenv("DOMINIO_EXPORT_DIR", Path.home() / "Documents" / "dominio-exports"))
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
    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    path = EXPORT_DIR / safe
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(r["columns"])
        w.writerows(r["rows"])
    return {"arquivo": str(path), "linhas": r["row_count"], "truncated": r["truncated"],
            "colunas": r["columns"]}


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
        ),
    )
    for fn in (
        guia_dominio, testar_conexao, listar_empresas, buscar_tabelas, buscar_colunas, listar_tabelas,
        descrever_tabela, mapa_assunto, amostra, consultar, exportar_csv,
    ):
        server.tool(annotations=ro)(fn)
    server.resource("dominio://guia", name="guia", mime_type="text/markdown")(guia_resource)
    _mcp_server = server
    return server


def __getattr__(name: str):
    if name == "mcp":
        return _get_mcp()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def main() -> None:
    _get_mcp().run("stdio")
