"""Testes de acesso.py (DOMINIO_AI_BLOCK) e privacy.py (mascaramento LGPD)."""

from __future__ import annotations

import pytest

from dominio_mcp import acesso, privacy


# ------------------------------------------------------------------- acesso.py


@pytest.mark.parametrize(
    "tabela,area",
    [
        ("efsaidas", "fiscal"),
        ("bethadba.EFENTRADAS", "fiscal"),
        ("foempregados", "folha"),
        ("ctlancto", "contabil"),
        ("geempre", "geral"),
        ("bethadba.geimposto", "geral"),
        ("pabens", "outros"),
        ("hrclientes", "outros"),
    ],
)
def test_area_de(tabela: str, area: str):
    assert acesso.area_de(tabela) == area


def test_bloqueios_e_checar_tabela(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("DOMINIO_AI_BLOCK", "folha, contabil")
    assert acesso.bloqueadas() == {"folha", "contabil"}
    assert acesso.permitida("efsaidas") is True
    assert acesso.permitida("geempre") is True
    assert acesso.permitida("foempregados") is False
    assert acesso.permitida("bethadba.ctlancto") is False

    acesso.checar_tabela("efsaidas")
    acesso.checar_tabela("geempre")
    with pytest.raises(PermissionError, match="Folha de pagamento"):
        acesso.checar_tabela("foempregados")


def test_checar_sql_bloqueia_tabelas_e_ignora_literais(fake_odbc, monkeypatch: pytest.MonkeyPatch):
    fake_odbc(
        lambda sql, params: (
            ["table_name"],
            [("efsaidas",), ("foempregados",), ("ctlancto",), ("geempre",)],
        )
    )
    monkeypatch.setenv("DOMINIO_AI_BLOCK", "folha")

    # Permitido: fiscal e geral
    acesso.checar_sql("SELECT * FROM bethadba.efsaidas s JOIN bethadba.geempre g ON g.codi_emp = s.codi_emp")
    # Permitido: nome de tabela bloqueada apenas dentro de literal ou comentário
    acesso.checar_sql("SELECT 'foempregados' AS origem FROM bethadba.geempre -- foempregados")

    # Bloqueado: referência direta
    with pytest.raises(PermissionError, match="foempregados"):
        acesso.checar_sql("SELECT COUNT(*) FROM bethadba.foempregados")

    # Bloqueado: tentativa com -- dentro de string antes da tabela bloqueada
    with pytest.raises(PermissionError, match="foempregados"):
        acesso.checar_sql("SELECT 'x--' FROM bethadba.foempregados")


def test_filtrar_resultados_tabelas_bloqueadas(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("DOMINIO_AI_BLOCK", "folha,outros")

    # Formato lista de dicts (buscar_tabelas / buscar_colunas)
    busca = {
        "resultados": [
            {"tabela": "bethadba.efsaidas", "coluna": "vcon_sai"},
            {"tabela": "bethadba.foempregados", "coluna": "salario"},
            {"tabela": "bethadba.pabens", "coluna": "valor"},
            {"tabela": "bethadba.geempre", "coluna": "nome_emp"},
        ]
    }
    filtrado = acesso.filtrar(busca)
    assert [r["tabela"] for r in filtrado["resultados"]] == ["bethadba.efsaidas", "bethadba.geempre"]

    # Formato tabular {columns, rows} (listar_tabelas)
    tab = {
        "columns": ["dono", "tabela", "tipo"],
        "rows": [
            ["bethadba", "efsaidas", "BASE"],
            ["bethadba", "foempregados", "BASE"],
            ["bethadba", "geempre", "BASE"],
        ],
        "row_count": 3,
    }
    tab_f = acesso.filtrar(tab)
    assert tab_f["row_count"] == 2
    assert [r[1] for r in tab_f["rows"]] == ["efsaidas", "geempre"]


def test_script_usuario_leitura(fake_odbc):
    fake_odbc(
        lambda sql, params: (
            ["table_name"],
            [("geempre",), ("efsaidas",), ("foempregados",), ("ctlancto",)],
        )
    )
    sql = acesso.script_usuario_leitura("leitor_fiscal", ["fiscal"])
    assert "CREATE USER leitor_fiscal IDENTIFIED BY" in sql
    assert "GRANT SELECT ON bethadba.geempre TO leitor_fiscal;" in sql
    assert "GRANT SELECT ON bethadba.efsaidas TO leitor_fiscal;" in sql
    assert "foempregados" not in sql
    assert "ctlancto" not in sql

    with pytest.raises(ValueError, match="inválido"):
        acesso.script_usuario_leitura("bad;user", ["fiscal"])


# ------------------------------------------------------------------ privacy.py


@pytest.mark.parametrize(
    "col,sensivel",
    [
        ("cpf", True),
        ("cpf_func", True),
        ("salario", True),
        ("data_nascimento", True),
        ("email_cli", True),
        ("telefone", True),
        ("pix", True),
        ("nome", True),
        ("nome_empregado", True),
        ("codi_emp", False),
        ("vcon_sai", False),
        ("nome_emp", False),
    ],
)
def test_sensitive_column(col: str, sensivel: bool):
    assert privacy.sensitive_column(col) is sensivel


def test_privacy_modo_mascarar_colunas_cpf_email_pf_e_limite(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("DOMINIO_AI_PRIVACY", "mascarar")
    monkeypatch.setenv("DOMINIO_AI_MAX_ROWS", "2")

    raw = {
        "columns": ["codi_emp", "cgce_for", "nome_for", "salario", "obs"],
        "rows": [
            # Linha de pessoa física (CPF) -> nome_for e CPF mascarados; email em obs mascarado
            [1, "123.456.789-01", "João da Silva", 4500.0, "contato: joao@empresa.com.br"],
            # Linha de pessoa jurídica (CNPJ) -> nome_for preservado; salario continua mascarado
            [1, "12.345.678/0001-99", "ACME LTDA", 0.0, "nota regular"],
            # 3ª linha deve ser cortada pelo limite de 2 linhas
            [1, "98.765.432/0001-10", "OUTRA LTDA", 0.0, "ok"],
        ],
        "row_count": 3,
        "truncated": False,
    }
    safe = privacy.for_ai(raw)

    assert safe["row_count"] == 2
    assert safe["truncated"] is True
    assert safe["linhas_exibidas_ao_usuario"] == 3
    assert safe["colunas_mascaradas"] == ["salario"]
    assert safe["linhas_pessoa_fisica_mascaradas"] == 1

    # Linha PF
    assert safe["rows"][0] == [1, "***", "***", "***", "contato: ***"]
    # Linha PJ
    assert safe["rows"][1] == [1, "12.345.678/0001-99", "ACME LTDA", "***", "nota regular"]


def test_privacy_modo_esquema_e_livre(monkeypatch: pytest.MonkeyPatch):
    raw = {"columns": ["cpf", "nome"], "rows": [["12345678901", "Maria"]], "row_count": 1}

    monkeypatch.setenv("DOMINIO_AI_PRIVACY", "esquema")
    esq = privacy.for_ai(raw)
    assert esq["rows"] == []
    assert esq["columns"] == ["cpf", "nome"]
    assert "privacidade" in esq["aviso_privacidade"].lower()

    monkeypatch.setenv("DOMINIO_AI_PRIVACY", "livre")
    assert privacy.for_ai(raw) == raw
