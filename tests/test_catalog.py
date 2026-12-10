"""Testes de catalog.py: busca de tabelas, buscar_colunas, fallback offline e bloqueios."""

from __future__ import annotations

from typing import Any

import pytest

import dominio_mcp
from dominio_mcp import catalog


_FAKE_TABLES = [
    ("efsaidas", "Notas fiscais de Saída", 250_000),
    ("efsaidas_log", "Log auxiliar de saídas", 15_000),
    ("efparmto", "Parâmetros da escrita fiscal", 10),
    ("efentradas", "Notas fiscais de Entrada", 180_000),
    ("efvazia", "Tabela fiscal sem registros", 0),
    ("foempregados", "Cadastro de empregados da folha", 8_000),
    ("ctlancto", "Lançamentos contábeis", 500_000),
    ("geempre", "Cadastro de empresas", 450),
]

_FAKE_COLUMNS = [
    # efsaidas
    ("efsaidas", "codi_emp", "integer", 4, "Y", "Código da empresa"),
    ("efsaidas", "codi_sai", "integer", 4, "Y", "Código da nota de saída"),
    ("efsaidas", "chave_nfe_sai", "varchar", 44, "N", "Chave de acesso da NF-e"),
    ("efsaidas", "vcon_sai", "numeric", 15, "N", "Valor contábil da nota"),
    ("efsaidas", "sigl_est", "char", 2, "N", "Sigla da UF do destinatário"),
    ("efsaidas", "aliq_icms_sai", "numeric", 5, "N", "Alíquota de ICMS da nota"),
    ("efsaidas", "aliq_icms_obs", "numeric", 5, "N", "Alíquota ICMS (sem uso)"),
    ("efsaidas", "aliq_icms_1", "numeric", 5, "N", "Alíquota ICMS 1"),
    ("efsaidas", "aliq_icms_2", "numeric", 5, "N", "Alíquota ICMS 2"),
    ("efsaidas", "aliq_icms_3", "numeric", 5, "N", "Alíquota ICMS 3"),
    ("efsaidas", "aliq_icms_4", "numeric", 5, "N", "Alíquota ICMS 4"),
    ("efsaidas", "aliq_icms_5", "numeric", 5, "N", "Alíquota ICMS 5"),
    # efsaidas_log (ruído)
    ("efsaidas_log", "chave_nfe_sai", "varchar", 44, "N", "Chave de acesso da NF-e no log"),
    # efparmto (configuração)
    ("efparmto", "chave_nfe_sai", "varchar", 44, "N", "Chave NF-e padrão"),
    # efentradas
    ("efentradas", "codi_emp", "integer", 4, "Y", "Código da empresa"),
    ("efentradas", "chave_nfe_ent", "varchar", 44, "N", "Chave de acesso NF-e entrada"),
    # efvazia (0 linhas)
    ("efvazia", "chave_nfe_vazia", "varchar", 44, "N", "Chave de acesso NF-e"),
    # foempregados
    ("foempregados", "codi_emp", "integer", 4, "Y", "Código da empresa"),
    ("foempregados", "admissao", "date", 4, "N", "Data de admissão do empregado"),
    ("foempregados", "salario", "numeric", 12, "N", "Salário contratual"),
    # ctlancto
    ("ctlancto", "codi_emp", "integer", 4, "Y", "Código da empresa"),
    ("ctlancto", "data_lan", "date", 4, "N", "Data do lançamento contábil"),
    ("ctlancto", "vlor_lan", "numeric", 15, "N", "Valor do lançamento"),
    # geempre
    ("geempre", "codi_emp", "integer", 4, "Y", "Código da empresa"),
    ("geempre", "cgce_emp", "varchar", 14, "N", "CNPJ da empresa"),
]


def _catalog_handler(sql: str, _params: list[Any]):
    up = sql.upper()
    if "FROM SYS.SYSTAB" in up:
        if "SELECT T.TABLE_NAME FROM" in up:
            return ["table_name"], [(t[0],) for t in _FAKE_TABLES]
        return ["table_name", "remarks", "count"], list(_FAKE_TABLES)
    if "FROM SYS.SYSCOLUMNS" in up:
        return ["tname", "cname", "coltype", "length", "in_primary_key", "remarks"], list(_FAKE_COLUMNS)
    return [], []


def test_search_tabelas_ignora_acentos_ranking_e_vazias(fake_odbc):
    fake_odbc(_catalog_handler)

    res = catalog.search("nota saida")
    tabelas = [r["tabela"] for r in res["resultados"]]
    assert "bethadba.efsaidas" in tabelas
    # Tabela principal deve ranquear acima do log de ruído
    assert tabelas.index("bethadba.efsaidas") < tabelas.index("bethadba.efsaidas_log")
    # Tabela vazia é omitida por padrão
    assert "bethadba.efvazia" not in tabelas

    res_com_vazias = catalog.search("fiscal registros", incluir_vazias=True)
    assert any(r["tabela"] == "bethadba.efvazia" for r in res_com_vazias["resultados"])


def test_search_tabelas_rejeita_termos_insuficientes(fake_odbc):
    fake_odbc(_catalog_handler)
    with pytest.raises(ValueError, match="3\\+ letras"):
        catalog.search("de da do")


def test_buscar_colunas_ranking_e_penalizacao_ruido(fake_odbc):
    fake_odbc(_catalog_handler)

    res = catalog.search_columns("chave nfe saida")
    assert res["fonte"] == "catalogo_banco"
    assert res["resultados"]
    primeiro = res["resultados"][0]
    assert primeiro["tabela"] == "bethadba.efsaidas"
    assert primeiro["coluna"] == "chave_nfe_sai"
    assert primeiro["tipo"] == "varchar(44)"

    # efsaidas deve aparecer antes de efsaidas_log e efparmto
    tabelas = [r["tabela"] for r in res["resultados"]]
    if "bethadba.efsaidas_log" in tabelas:
        assert tabelas.index("bethadba.efsaidas") < tabelas.index("bethadba.efsaidas_log")
    if "bethadba.efparmto" in tabelas:
        assert tabelas.index("bethadba.efsaidas") < tabelas.index("bethadba.efparmto")


def test_buscar_colunas_filtro_modulo_e_tabela(fake_odbc):
    fake_odbc(_catalog_handler)

    res_folha = catalog.search_columns("data admissao", modulo="folha")
    assert res_folha["modulo_filtro"] == ["fo"]
    assert res_folha["resultados"]
    assert all(r["tabela"].startswith("bethadba.fo") for r in res_folha["resultados"])
    assert res_folha["resultados"][0]["coluna"] == "admissao"

    # Filtro explícito por tabela inclui até tabela vazia e remove teto de 4 por tabela
    res_vazia = catalog.search_columns("chave nfe", tabela="bethadba.efvazia")
    assert res_vazia["tabela_filtro"] == "efvazia"
    assert [r["coluna"] for r in res_vazia["resultados"]] == ["chave_nfe_vazia"]

    # Sem filtro de tabela, cap é 4 colunas por tabela; com filtro, traz todas
    res_sem_tab = catalog.search_columns("aliquota icms")
    em_efsaidas = [r for r in res_sem_tab["resultados"] if r["tabela"] == "bethadba.efsaidas"]
    assert len(em_efsaidas) <= 4

    res_com_tab = catalog.search_columns("aliquota icms", tabela="efsaidas", limit=20)
    assert len(res_com_tab["resultados"]) > 4


def test_buscar_colunas_fallback_offline_mapa_curado(monkeypatch: pytest.MonkeyPatch):
    def _boom():
        raise RuntimeError("Banco offline")

    monkeypatch.setattr(catalog, "_load", _boom)

    res = catalog.search_columns("vcon_sai", modulo="fiscal")
    assert res["fonte"] == "mapa_curado_offline"
    assert "Banco indisponível" in res["aviso"]
    assert res["resultados"]
    assert any(r["tabela"] == "bethadba.efsaidas" and r["coluna"].lower() == "vcon_sai" for r in res["resultados"])


def test_buscar_colunas_respeita_dominio_ai_block(fake_odbc, monkeypatch: pytest.MonkeyPatch):
    fake_odbc(_catalog_handler)
    monkeypatch.setenv("DOMINIO_AI_BLOCK", "folha")
    monkeypatch.setenv("DOMINIO_AI_MASK", "1")

    # Bloqueia explicitamente módulo bloqueado
    with pytest.raises(PermissionError, match="Folha de pagamento"):
        dominio_mcp.buscar_colunas("data admissao", modulo="folha")

    # Bloqueia explicitamente tabela bloqueada
    with pytest.raises(PermissionError, match="Folha de pagamento"):
        dominio_mcp.buscar_colunas("salario", tabela="foempregados")

    # Busca aberta filtra resultados da área bloqueada
    res = dominio_mcp.buscar_colunas("data")
    assert all(not r["tabela"].startswith("bethadba.fo") for r in res["resultados"])
    assert any(r["tabela"] == "bethadba.ctlancto" for r in res["resultados"])

