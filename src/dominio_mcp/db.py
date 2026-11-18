"""Conexão ODBC somente leitura com o banco da Domínio (SQL Anywhere)."""

from __future__ import annotations

import datetime as dt
import decimal
import os
import re
import threading
from contextlib import contextmanager
from typing import Any, Iterator

import pyodbc

# ---------------------------------------------------------------- configuração


def connection_string() -> str:
    """Monta a string de conexão a partir das variáveis de ambiente (.env)."""
    full = os.getenv("DOMINIO_CONN_STR")
    if full:
        return full

    uid = os.getenv("DOMINIO_UID")
    pwd = os.getenv("DOMINIO_PWD")
    if not uid or pwd is None:
        raise RuntimeError(
            "Credenciais não configuradas. Defina DOMINIO_UID e DOMINIO_PWD no arquivo .env "
            "(veja .env.example)."
        )

    parts = {
        "Driver": "{" + os.getenv("DOMINIO_DRIVER", "SQL Anywhere 17") + "}",
        "ServerName": os.getenv("DOMINIO_SERVER", "Contabil"),
        "DatabaseName": os.getenv("DOMINIO_DATABASE", "Contabil"),
        "UID": uid,
        "PWD": pwd,
        "CharSet": os.getenv("DOMINIO_CHARSET", "windows-1252"),
        "AppInfo": "dominio-mcp",
    }
    host = os.getenv("DOMINIO_HOST")  # ex.: 192.168.0.10:2638 (acesso pela rede)
    if host:
        parts["Host"] = host
    if os.getenv("DOMINIO_AUTOSTART", "0") == "1":
        # Sobe o motor localmente se ele ainda não estiver rodando (igual ao DSN da Domínio).
        parts["DatabaseFile"] = os.getenv("DOMINIO_DBFILE", r"C:\Contabil\Dados\Contabil.db")
        parts["AutoStop"] = "yes"
    return ";".join(f"{k}={v}" for k, v in parts.items())


MAX_ROWS = int(os.getenv("DOMINIO_MAX_ROWS", "500"))
QUERY_TIMEOUT = int(os.getenv("DOMINIO_QUERY_TIMEOUT", "60"))

# ------------------------------------------------------------ guarda de leitura

_FORBIDDEN = re.compile(
    r"\b(insert|update|delete|merge|truncate|drop|alter|create|grant|revoke|"
    r"call|exec|execute|commit|rollback|unload|into|waitfor|"
    r"xp_\w+|sp_\w+|sa_\w+|openstring|read_client_file|write_client_file|forward)\b",
    re.IGNORECASE,
)


def _strip_comments_and_strings(sql: str) -> str:
    sql = re.sub(r"--[^\n]*", " ", sql)
    sql = re.sub(r"//[^\n]*", " ", sql)
    sql = re.sub(r"/\*.*?\*/", " ", sql, flags=re.S)
    sql = re.sub(r"'(?:[^']|'')*'", "''", sql)
    return sql


def ensure_read_only(sql: str) -> str:
    """Aceita apenas um único SELECT / WITH ... SELECT. Lança ValueError caso contrário."""
    cleaned = sql.strip().rstrip(";").strip()
    if not cleaned:
        raise ValueError("Consulta vazia.")
    bare = _strip_comments_and_strings(cleaned)
    if ";" in bare:
        raise ValueError("Envie apenas uma instrução por vez (sem ';' no meio).")
    if not re.match(r"^\s*(select|with)\b", bare, re.IGNORECASE):
        raise ValueError("Somente consultas SELECT (ou WITH ... SELECT) são permitidas.")
    hit = _FORBIDDEN.search(bare)
    if hit:
        raise ValueError(f"Palavra-chave não permitida em modo leitura: '{hit.group(0)}'.")
    return cleaned


# ------------------------------------------------------------------- conexão

_lock = threading.Lock()
_conn: pyodbc.Connection | None = None


def _connect() -> pyodbc.Connection:
    # Obs.: o driver SQL Anywhere não aceita SQL_ATTR_ACCESS_MODE (readonly=True) -> HYC00.
    # A proteção fica no ensure_read_only() + permissões do usuário do banco.
    conn = pyodbc.connect(connection_string(), autocommit=True)
    try:
        conn.timeout = QUERY_TIMEOUT
    except pyodbc.Error:
        pass
    cur = conn.cursor()
    # Leitura "suja": não bloqueia nem é bloqueada pelos usuários da Domínio.
    cur.execute("SET TEMPORARY OPTION isolation_level = 0")
    try:  # limite de tempo por consulta no próprio servidor
        cur.execute(f"SET TEMPORARY OPTION request_timeout = {QUERY_TIMEOUT}")
    except pyodbc.Error:
        pass
    cur.close()
    return conn


@contextmanager
def cursor() -> Iterator[pyodbc.Cursor]:
    global _conn
    with _lock:
        for attempt in (1, 2):
            try:
                if _conn is None:
                    _conn = _connect()
                cur = _conn.cursor()
                break
            except pyodbc.Error:
                _conn = None
                if attempt == 2:
                    raise
        try:
            yield cur
        except pyodbc.OperationalError:
            # conexão caiu (ex.: Domínio reiniciou o banco) -> reconecta na próxima
            try:
                _conn.close()  # type: ignore[union-attr]
            except Exception:
                pass
            _conn = None
            raise
        finally:
            try:
                cur.close()
            except Exception:
                pass


def _jsonable(v: Any) -> Any:
    if isinstance(v, decimal.Decimal):
        return float(v)
    if isinstance(v, (dt.date, dt.datetime, dt.time)):
        return v.isoformat()
    if isinstance(v, (bytes, bytearray)):
        return f"<{len(v)} bytes>"
    return v


def run_select(sql: str, params: list[Any] | None = None, max_rows: int | None = None,
               check: bool = True) -> dict[str, Any]:
    """Executa um SELECT e devolve {columns, rows, row_count, truncated}."""
    if check:
        sql = ensure_read_only(sql)
    limit = max(1, min(max_rows or MAX_ROWS, 50_000))
    with cursor() as cur:
        cur.execute(sql, params or [])
        columns = [d[0] for d in cur.description] if cur.description else []
        fetched = cur.fetchmany(limit + 1)
    truncated = len(fetched) > limit
    rows = [[_jsonable(v) for v in r] for r in fetched[:limit]]
    return {"columns": columns, "rows": rows, "row_count": len(rows), "truncated": truncated}
