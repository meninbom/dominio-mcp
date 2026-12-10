"""Fixtures compartilhadas e isolamento de ODBC/dados locais para os testes."""

from __future__ import annotations

import sys
import types
from typing import Any, Callable

import pytest

# Garante que os testes funcionem mesmo em ambientes sem driver/libodbc do SO
try:
    import pyodbc as _real_pyodbc  # noqa: F401
except Exception:  # pragma: no cover - fallback para ambientes sem unixODBC
    class _FakeError(Exception):
        pass

    class _FakeOperationalError(_FakeError):
        pass

    _fake_pyodbc = types.ModuleType("pyodbc")
    _fake_pyodbc.Error = _FakeError  # type: ignore[attr-defined]
    _fake_pyodbc.OperationalError = _FakeOperationalError  # type: ignore[attr-defined]
    _fake_pyodbc.Connection = object  # type: ignore[attr-defined]
    _fake_pyodbc.Cursor = object  # type: ignore[attr-defined]
    _fake_pyodbc.drivers = lambda: []  # type: ignore[attr-defined]
    _fake_pyodbc.dataSources = lambda: {}  # type: ignore[attr-defined]

    def _fail_connect(*_args: Any, **_kwargs: Any) -> Any:
        raise _FakeOperationalError("ODBC desabilitado nos testes")

    _fake_pyodbc.connect = _fail_connect  # type: ignore[attr-defined]
    sys.modules["pyodbc"] = _fake_pyodbc


class FakeCursor:
    """Cursor ODBC falso com despachante configurável por SQL."""

    def __init__(self, handler: Callable[[str, list[Any]], tuple[list[str], list[tuple[Any, ...]]]]):
        self._handler = handler
        self.description: list[tuple[Any, ...]] | None = None
        self._rows: list[tuple[Any, ...]] = []
        self.executed: list[tuple[str, list[Any]]] = []
        self.closed = False

    def execute(self, sql: str, params: Any = None) -> FakeCursor:
        plist = list(params) if params else []
        self.executed.append((sql, plist))
        # Comandos internos de sessão do pool
        if sql.strip().upper().startswith("SET TEMPORARY OPTION"):
            self.description = None
            self._rows = []
            return self
        cols, rows = self._handler(sql, plist)
        self.description = [(c, None, None, None, None, None, None) for c in cols] if cols else None
        self._rows = list(rows)
        return self

    def fetchmany(self, size: int) -> list[tuple[Any, ...]]:
        chunk, self._rows = self._rows[:size], self._rows[size:]
        return chunk

    def fetchone(self) -> tuple[Any, ...] | None:
        return self._rows.pop(0) if self._rows else None

    def fetchall(self) -> list[tuple[Any, ...]]:
        rows, self._rows = self._rows, []
        return rows

    def close(self) -> None:
        self.closed = True


class FakeConnection:
    """Conexão ODBC falsa para isolar o pool de dominio_mcp.db."""

    def __init__(self, handler: Callable[[str, list[Any]], tuple[list[str], list[tuple[Any, ...]]]]):
        self._handler = handler
        self.timeout = 0
        self.closed = False
        self.cursors: list[FakeCursor] = []

    def cursor(self) -> FakeCursor:
        cur = FakeCursor(self._handler)
        self.cursors.append(cur)
        return cur

    def close(self) -> None:
        self.closed = True


@pytest.fixture(autouse=True)
def _reset_global_state(monkeypatch: pytest.MonkeyPatch):
    """Evita vazamento de estado global (cache de catálogo, pool, variáveis de ambiente) entre testes."""
    import dominio_mcp.acesso as acesso
    import dominio_mcp.catalog as catalog
    import dominio_mcp.db as db

    for var in (
        "DOMINIO_AI_BLOCK",
        "DOMINIO_AI_MASK",
        "DOMINIO_AI_PRIVACY",
        "DOMINIO_AI_MAX_ROWS",
        "DOMINIO_CONN_STR",
        "DOMINIO_DSN",
        "DOMINIO_UID",
        "DOMINIO_PWD",
        "DOMINIO_SERVER",
        "DOMINIO_DATABASE",
        "DOMINIO_DRIVER",
        "DOMINIO_HOST",
        "DOMINIO_AUTOSTART",
        "DOMINIO_DBFILE",
    ):
        monkeypatch.delenv(var, raising=False)

    db.reset()
    catalog.reset()
    acesso.reset()
    yield
    db.reset()
    catalog.reset()
    acesso.reset()


@pytest.fixture
def fake_odbc(monkeypatch: pytest.MonkeyPatch):
    """Substitui pyodbc.connect por uma fábrica controlável pelo teste."""
    import pyodbc

    import dominio_mcp.db as db

    state: dict[str, Any] = {
        "handler": lambda sql, params: ([], []),
        "connections": [],
        "connect_calls": [],
    }

    def _connect(conn_str: str, **kwargs: Any) -> FakeConnection:
        state["connect_calls"].append((conn_str, kwargs))
        conn = FakeConnection(state["handler"])
        state["connections"].append(conn)
        return conn

    monkeypatch.setattr(pyodbc, "connect", _connect)
    monkeypatch.setenv("DOMINIO_CONN_STR", "Driver={Fake};Server=Test")
    db.reset()

    def configure(handler: Callable[[str, list[Any]], tuple[list[str], list[tuple[Any, ...]]]]) -> dict[str, Any]:
        state["handler"] = handler
        return state

    configure.state = state  # type: ignore[attr-defined]
    return configure
