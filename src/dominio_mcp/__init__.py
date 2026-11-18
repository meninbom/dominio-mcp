"""Servidor MCP somente leitura para o banco da Domínio (Thomson Reuters) via ODBC."""

from __future__ import annotations

import csv
import os
import re
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

# .env ao lado do projeto (ou caminho em DOMINIO_ENV_FILE)
_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(os.getenv("DOMINIO_ENV_FILE", _ROOT / ".env"))

from mcp.server.mcpserver import MCPServer  # noqa: E402
from mcp.types import ToolAnnotations  # noqa: E402

from . import catalog, db  # noqa: E402
from .guide import GUIA  # noqa: E402

EXPORT_DIR = Path(os.getenv("DOMINIO_EXPORT_DIR", Path.home() / "Documents" / "dominio-exports"))
RO = ToolAnnotations(readOnlyHint=True, openWorldHint=False)

mcp = MCPServer(
    "dominio",
    instructions=(
        "Acesso SOMENTE LEITURA ao banco da Domínio (SQL Anywhere 17). Antes de escrever SQL, "
        "chame `guia_dominio` uma vez. Para achar as tabelas do assunto pedido, use `buscar_tabelas` "
        "com palavras-chave de negócio (busca nas descrições); depois `descrever_tabela` para confirmar "
        "colunas. Filtre sempre por `codi_emp` (veja `listar_empresas`). Use `SELECT TOP n`, nunca LIMIT."
    ),
)

_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _split_table(name: str) -> tuple[str, str]:
    owner, _, table = name.rpartition(".")
    owner = owner or "bethadba"
    if not (_IDENT.match(owner) and _IDENT.match(table)):
        raise ValueError(f"Nome de tabela inválido: {name!r}")
    return owner, table


@mcp.tool(annotations=RO)
def guia_dominio() -> str:
    """Guia do modelo de dados da Domínio e do dialeto SQL Anywhere. Leia antes da primeira consulta."""
    return GUIA


@mcp.tool(annotations=RO)
def testar_conexao() -> dict[str, Any]:
    """Verifica se o banco responde e mostra versão, banco e usuário conectados."""
    r = db.run_select(
        "SELECT PROPERTY('ProductVersion') AS versao, DB_NAME() AS banco, CURRENT USER AS usuario",
        check=False,
    )
    return dict(zip(r["columns"], r["rows"][0]))


@mcp.tool(annotations=RO)
def listar_empresas(filtro: str = "", max_linhas: int = 200) -> dict[str, Any]:
    """Lista as empresas cadastradas (bethadba.geempre). `filtro` busca por parte do nome ou CNPJ."""
    sql = (
        "SELECT codi_emp, nome_emp, cgce_emp FROM bethadba.geempre "
        "WHERE ? = '' OR nome_emp LIKE ? OR cgce_emp LIKE ? ORDER BY codi_emp"
    )
    like = f"%{filtro}%"
    return db.run_select(sql, [filtro, like, like], max_linhas, check=False)


@mcp.tool(annotations=RO)
def buscar_tabelas(termos: str, limite: int = 15, incluir_vazias: bool = False) -> dict[str, Any]:
    """PONTO DE PARTIDA para achar tabelas a partir do pedido do usuário.
    Busca palavras-chave (ex.: 'rubrica folha departamento', 'imposto nota saida', 'bem depreciacao')
    no nome e na DESCRIÇÃO das tabelas e das colunas da Domínio, ignorando acentos/maiúsculas.
    Retorna as tabelas mais relevantes com descrição, nº aproximado de linhas e colunas que casaram.
    Use termos de negócio em português (2–4 palavras); refaça com sinônimos se não achar
    (na Domínio: rubrica = 'evento', faturamento = 'nota saida'/'servico', patrimônio = 'bem').
    Por padrão ignora tabelas vazias (incluir_vazias=true para vê-las)."""
    return catalog.search(termos, limite, incluir_vazias)


@mcp.tool(annotations=RO)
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
    return db.run_select(sql, [filtro, dono, dono], max_linhas, check=False)


@mcp.tool(annotations=RO)
def descrever_tabela(tabela: str) -> dict[str, Any]:
    """Colunas de uma tabela (tipo, tamanho, nulos, chave primária). Aceita 'dono.tabela'
    ou só 'tabela' (assume dono bethadba)."""
    owner, table = _split_table(tabela)
    sql = (
        "SELECT cname AS coluna, coltype AS tipo, length AS tamanho, syslength AS escala, "
        "nulls AS aceita_nulo, in_primary_key AS pk, remarks AS comentario "
        "FROM SYS.SYSCOLUMNS WHERE creator = ? AND tname = ? ORDER BY colno"
    )
    r = db.run_select(sql, [owner, table], 1000, check=False)
    if not r["rows"]:
        raise ValueError(f"Tabela {owner}.{table} não encontrada. Use listar_tabelas.")
    return r


@mcp.tool(annotations=RO)
def amostra(tabela: str, linhas: int = 10, codi_emp: int | None = None) -> dict[str, Any]:
    """Primeiras linhas de uma tabela para entender o conteúdo. Filtra por empresa se informado."""
    owner, table = _split_table(tabela)
    n = max(1, min(linhas, 100))
    sql = f'SELECT TOP {n} * FROM "{owner}"."{table}"'
    params: list[Any] = []
    if codi_emp is not None:
        sql += " WHERE codi_emp = ?"
        params.append(codi_emp)
    return db.run_select(sql, params, n, check=False)


@mcp.tool(annotations=RO)
def consultar(sql: str, max_linhas: int = 500) -> dict[str, Any]:
    """Executa UMA consulta SELECT (dialeto SQL Anywhere) e devolve colunas e linhas.
    Somente leitura: INSERT/UPDATE/DELETE/DDL/procedures são bloqueados.
    Use TOP/GROUP BY para manter o resultado pequeno; `truncated=true` indica que havia mais linhas."""
    return db.run_select(sql, None, max_linhas)


@mcp.tool(annotations=RO)
def exportar_csv(sql: str, nome_arquivo: str, max_linhas: int = 50000) -> dict[str, Any]:
    """Executa um SELECT e salva o resultado em CSV (separador ';', UTF-8 com BOM, abre no Excel)
    na pasta de exportação. Útil para alimentar dashboards, planilhas e apresentações."""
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


@mcp.resource("dominio://guia", name="guia", mime_type="text/markdown")
def guia_resource() -> str:
    """Guia do modelo de dados da Domínio."""
    return GUIA


def main() -> None:
    mcp.run("stdio")
