"""Testes de validação somente leitura (ensure_read_only), consultar() e connection_string()."""

from __future__ import annotations

import datetime as dt
import decimal

import pytest

import dominio_mcp
from dominio_mcp import db


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT 1",
        "  select TOP 10 codi_emp, nome_emp FROM bethadba.geempre; ",
        "WITH cte AS (SELECT codi_emp FROM bethadba.geempre) SELECT * FROM cte",
        "-- comentário inicial\nSELECT codi_emp FROM bethadba.geempre",
        "/* bloco */ SELECT /* interno */ 1 AS ok",
        "// comentário sql anywhere\nSELECT 1",
        "SELECT 'DELETE INSERT DROP UPDATE' AS texto FROM bethadba.geempre",
        "SELECT 'https://exemplo.com.br/a--b' AS url FROM bethadba.geempre",
        "SELECT 'texto com ''aspas'' e ; ponto e virgula' AS s",
    ],
)
def test_ensure_read_only_aceita_selects_validos(sql: str):
    cleaned = db.ensure_read_only(sql)
    assert cleaned
    assert not cleaned.endswith(";")


@pytest.mark.parametrize(
    "sql,trecho",
    [
        ("", "vazia"),
        ("   ;  ", "vazia"),
        ("INSERT INTO bethadba.geempre VALUES (1)", "SELECT"),
        ("UPDATE bethadba.geempre SET nome_emp = 'x'", "SELECT"),
        ("DELETE FROM bethadba.geempre", "SELECT"),
        ("DROP TABLE bethadba.geempre", "SELECT"),
        ("ALTER TABLE bethadba.geempre ADD x INT", "SELECT"),
        ("CREATE TABLE t (id INT)", "SELECT"),
        ("TRUNCATE TABLE t", "SELECT"),
        ("MERGE INTO t USING s ON t.id = s.id", "SELECT"),
        ("GRANT SELECT ON t TO u", "SELECT"),
        ("REVOKE SELECT ON t FROM u", "SELECT"),
        ("CALL sp_alguma()", "SELECT"),
        ("EXEC sp_help", "SELECT"),
        ("EXECUTE sp_help", "SELECT"),
        ("SELECT 1; SELECT 2", "uma instrução"),
        ("SELECT 1; DROP TABLE x", "uma instrução"),
        ("SELECT * INTO nova_tabela FROM bethadba.geempre", "INTO"),
        ("SELECT xp_cmdshell('dir')", "xp_cmdshell"),
        ("SELECT sa_disk_free_space()", "sa_disk_free_space"),
        ("SELECT sp_iqstatus()", "sp_iqstatus"),
        ("SELECT * FROM OPENSTRING(FILE 'c:/a.txt')", "OPENSTRING"),
        ("SELECT read_client_file('x')", "read_client_file"),
        ("SELECT write_client_file('x', 'y')", "write_client_file"),
        ("WITH x AS (SELECT 1) DELETE FROM bethadba.geempre", "DELETE"),
        # Tentativas de bypass escondendo ; ou DDL depois de --, // ou /* dentro de string
        ("SELECT 'a--'; DROP TABLE x", "uma instrução"),
        ("SELECT 'http://'; DELETE FROM bethadba.geempre", "uma instrução"),
        ("SELECT '/*' ; DROP TABLE x -- */", "uma instrução"),
        ("SELECT 'a--' INTO x FROM bethadba.geempre", "INTO"),
    ],
)
def test_ensure_read_only_rejeita_escrita_ddl_e_multiplas(sql: str, trecho: str):
    with pytest.raises(ValueError, match=trecho):
        db.ensure_read_only(sql)


def test_consultar_executa_select_e_serializa_tipos(fake_odbc):
    state = fake_odbc(
        lambda sql, params: (
            ["codi_emp", "valor", "data", "blob"],
            [
                (1, decimal.Decimal("123.45"), dt.date(2025, 3, 15), b"abc"),
                (2, decimal.Decimal("50.00"), dt.datetime(2025, 3, 16, 10, 30), bytearray(b"xy")),
                (3, decimal.Decimal("10.00"), dt.time(8, 15), b""),
            ],
        )
    )

    res = dominio_mcp.consultar("SELECT codi_emp, valor, data, blob FROM bethadba.efsaidas", max_linhas=2)
    assert res["columns"] == ["codi_emp", "valor", "data", "blob"]
    assert res["row_count"] == 2
    assert res["truncated"] is True
    assert res["rows"][0] == [1, 123.45, "2025-03-15", "<3 bytes>"]
    assert res["rows"][1] == [2, 50.0, "2025-03-16T10:30:00", "<2 bytes>"]
    assert len(state["connect_calls"]) == 1


def test_consultar_rejeita_escrita_sem_conectar(fake_odbc):
    state = fake_odbc(lambda sql, params: (["ok"], [(1,)]))
    with pytest.raises(ValueError):
        dominio_mcp.consultar("DELETE FROM bethadba.efsaidas")
    assert state["connect_calls"] == []


def test_connection_string_variacoes():
    assert db.connection_string({"DOMINIO_CONN_STR": "Driver={X};PWD=1"}) == "Driver={X};PWD=1"
    assert db.connection_string({"DOMINIO_DSN": "Contabil", "DOMINIO_UID": "EXT"}) == "DSN=Contabil;UID=EXT"

    cs = db.connection_string(
        {
            "DOMINIO_UID": "EXTERNO",
            "DOMINIO_PWD": "segredo",
            "DOMINIO_HOST": "10.0.0.5:2638",
            "DOMINIO_SERVER": "Srv",
            "DOMINIO_DATABASE": "Db",
        }
    )
    assert "Driver={SQL Anywhere 17}" in cs
    assert "ServerName=Srv" in cs
    assert "DatabaseName=Db" in cs
    assert "Host=10.0.0.5:2638" in cs
    assert "UID=EXTERNO;PWD=segredo" in cs

    with pytest.raises(RuntimeError, match="Credenciais não configuradas"):
        db.connection_string({})


def test_pool_configura_opcoes_sessao_arraysize_e_descarta_conexao_quebrada(fake_odbc):
    import pyodbc

    mode = {"action": "ok"}

    def handler(_sql, _params):
        if mode["action"] == "syntax":
            raise pyodbc.Error("42000", "syntax error")
        if mode["action"] == "drop":
            raise pyodbc.Error("08S01", "communication link failure")
        return ["ok"], [(1,)]

    state = fake_odbc(handler)

    with db.cursor() as cur:
        assert cur.arraysize == 500
        cur.execute("SELECT 1")
        assert cur.fetchone() == (1,)

    conn = state["connections"][0]
    init_sqls = [sql for sql, _ in conn.cursors[0].executed]
    assert any("isolation_level = 0" in s for s in init_sqls)
    assert any("request_timeout" in s for s in init_sqls)
    assert any("prefetch = 'On'" in s for s in init_sqls)
    assert not conn.closed

    # Erro de sintaxe (42000) mantém a mesma conexão saudável no pool
    mode["action"] = "syntax"
    with pytest.raises(pyodbc.Error):
        with db.cursor() as cur:
            cur.execute("SELECT 1")
    assert not conn.closed
    assert len(state["connections"]) == 1

    # Erro classe 08 (queda de conexão) descarta a conexão do pool
    mode["action"] = "drop"
    with pytest.raises(pyodbc.Error):
        with db.cursor() as cur:
            cur.execute("SELECT 1")
    assert conn.closed

    # Próxima consulta abre conexão nova automaticamente
    mode["action"] = "ok"
    with db.cursor() as cur:
        cur.execute("SELECT 1")
        assert cur.fetchone() == (1,)
    assert len(state["connections"]) == 2
