"""Conexão ODBC somente leitura com o banco da Domínio (SQL Anywhere)."""

from __future__ import annotations

import datetime as dt
import decimal
import os
import re
import threading
from contextlib import contextmanager
from typing import Any, Iterator, Mapping

import pyodbc

# ---------------------------------------------------------------- configuração


def connection_string(env: Mapping[str, str | None] | None = None) -> str:
    """Monta a string de conexão a partir das variáveis de ambiente (.env) ou de `env`
    (perfil de conexão escolhido no app de dashboards)."""
    get = (lambda k, d=None: env.get(k) if env.get(k) is not None else d) if env is not None else os.getenv
    full = get("DOMINIO_CONN_STR")
    if full:
        return full

    uid = get("DOMINIO_UID")
    pwd = get("DOMINIO_PWD")
    dsn = get("DOMINIO_DSN")
    if dsn:  # DSN do Administrador ODBC do Windows (usuário/senha opcionais se o DSN já tiver)
        parts = {"DSN": dsn}
        if uid:
            parts["UID"] = uid
        if pwd:
            parts["PWD"] = pwd
        return ";".join(f"{k}={v}" for k, v in parts.items())
    if not uid or pwd is None:
        raise RuntimeError(
            "Credenciais não configuradas. Defina DOMINIO_UID e DOMINIO_PWD no arquivo .env "
            "(veja .env.example) ou escolha uma conexão nas Configurações do app."
        )

    parts = {
        "Driver": "{" + get("DOMINIO_DRIVER", "SQL Anywhere 17") + "}",
        "ServerName": get("DOMINIO_SERVER", "Contabil"),
        "DatabaseName": get("DOMINIO_DATABASE", "Contabil"),
        "UID": uid,
        "PWD": pwd,
        "CharSet": get("DOMINIO_CHARSET", "windows-1252"),
        "AppInfo": "dominio-mcp",
    }
    host = get("DOMINIO_HOST")  # ex.: 192.168.0.10:2638 (acesso pela rede)
    if host:
        parts["Host"] = host
    if get("DOMINIO_AUTOSTART", "0") == "1":
        # Sobe o motor localmente se ele ainda não estiver rodando (igual ao DSN da Domínio).
        parts["DatabaseFile"] = get("DOMINIO_DBFILE", r"C:\Contabil\Dados\Contabil.db")
        parts["AutoStop"] = "yes"
    return ";".join(f"{k}={v}" for k, v in parts.items())


MAX_ROWS = int(os.getenv("DOMINIO_MAX_ROWS", "500"))
QUERY_TIMEOUT = int(os.getenv("DOMINIO_QUERY_TIMEOUT", "60"))
POOL_SIZE = max(1, min(int(os.getenv("DOMINIO_POOL_SIZE", "3")), 8))

# ------------------------------------------------------------ guarda de leitura

_FORBIDDEN = re.compile(
    r"\b(insert|update|delete|merge|truncate|drop|alter|create|grant|revoke|"
    r"call|exec|execute|commit|rollback|unload|into|waitfor|"
    r"xp_\w+|sp_\w+|sa_\w+|openstring|read_client_file|write_client_file|forward)\b",
    re.IGNORECASE,
)


_SQL_TOKEN_RE = re.compile(
    r"'(?:[^']|'')*'"
    r"|--[^\n]*"
    r"|//[^\n]*"
    r"|/\*.*?\*/",
    re.S,
)


def _strip_comments_and_strings(sql: str) -> str:
    return _SQL_TOKEN_RE.sub(lambda m: "''" if m.group(0).startswith("'") else " ", sql)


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


# ----------------------------------------------------------- pool de conexões

_pool_lock = threading.Lock()
_sem = threading.BoundedSemaphore(POOL_SIZE)
_pool: list[pyodbc.Connection] = []
_gen = 0


def _close_quietly(conn: pyodbc.Connection | None) -> None:
    if conn is None:
        return
    try:
        conn.close()
    except Exception:
        pass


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
    try:  # leitura em blocos pelo driver (menos idas e voltas em resultados grandes)
        cur.execute("SET TEMPORARY OPTION prefetch = 'On'")
    except pyodbc.Error:
        pass
    cur.close()
    return conn


def reset() -> None:
    """Fecha todas as conexões ociosas e invalida as em uso (a próxima consulta reconecta
    com a configuração nova)."""
    global _gen
    with _pool_lock:
        _gen += 1
        stale = list(_pool)
        _pool.clear()
    for conn in stale:
        _close_quietly(conn)


def probe(conn_str: str, timeout: int = 8) -> dict[str, Any]:
    """Testa uma string de conexão sem mexer no pool em uso."""
    conn = pyodbc.connect(conn_str, autocommit=True, timeout=timeout)
    try:
        cur = conn.cursor()
        cur.execute("SELECT PROPERTY('ProductVersion'), DB_NAME(), CURRENT USER")
        versao, banco, usuario = cur.fetchone()
        return {"versao": versao, "banco": banco, "usuario": usuario}
    finally:
        conn.close()


@contextmanager
def cursor() -> Iterator[pyodbc.Cursor]:
    _sem.acquire()
    conn: pyodbc.Connection | None = None
    cur: pyodbc.Cursor | None = None
    gen = 0
    broken = False
    try:
        for attempt in (1, 2):
            with _pool_lock:
                gen = _gen
                conn = _pool.pop() if _pool else None
            try:
                if conn is None:
                    conn = _connect()
                cur = conn.cursor()
                cur.arraysize = 500
                break
            except pyodbc.Error:
                _close_quietly(conn)
                conn = None
                if attempt == 2:
                    raise
        try:
            yield cur  # type: ignore[misc]
        except pyodbc.OperationalError:
            # conexão caiu (ex.: Domínio reiniciou o banco) -> descarta e reconecta na próxima
            broken = True
            raise
        except pyodbc.Error as exc:
            # SQLSTATE classe 08 (erro de conexão): não devolve a conexão quebrada ao pool
            if str(exc.args[0] if exc.args else "").startswith("08"):
                broken = True
            raise
    finally:
        if cur is not None:
            try:
                cur.close()
            except Exception:
                pass
        if conn is not None:
            if broken:
                _close_quietly(conn)
            else:
                keep = False
                with _pool_lock:
                    if _gen == gen and len(_pool) < POOL_SIZE:
                        _pool.append(conn)
                        keep = True
                if not keep:
                    _close_quietly(conn)
        _sem.release()


def _jsonable(v: Any) -> Any:
    if isinstance(v, decimal.Decimal):
        return float(v)
    if isinstance(v, (dt.date, dt.datetime, dt.time)):
        return v.isoformat()
    if isinstance(v, (bytes, bytearray)):
        return f"<{len(v)} bytes>"
    return v


def run_select(sql: str, params: list[Any] | None = None, max_rows: int | None = None,
               check: bool = True, hard_limit: int = 50_000) -> dict[str, Any]:
    """Executa um SELECT e devolve {columns, rows, row_count, truncated}."""
    if check:
        sql = ensure_read_only(sql)
    limit = max(1, min(max_rows or MAX_ROWS, hard_limit))
    with cursor() as cur:
        cur.execute(sql, params or [])
        columns = [d[0] for d in cur.description] if cur.description else []
        fetched = cur.fetchmany(limit + 1)
    truncated = len(fetched) > limit
    rows = [[_jsonable(v) for v in r] for r in fetched[:limit]]
    return {"columns": columns, "rows": rows, "row_count": len(rows), "truncated": truncated}
