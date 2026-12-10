"""Testes do mapa curado (mapa.py + data/mapa.json)."""

from __future__ import annotations

import pytest

from dominio_mcp import mapa


def test_mapa_json_carrega_com_estrutura_valida():
    assert mapa.disponivel() is True
    d = mapa.data()

    assert isinstance(d.get("tabelas"), dict) and len(d["tabelas"]) > 100
    assert isinstance(d.get("temas"), list) and len(d["temas"]) > 10
    assert isinstance(d.get("consultas"), list)
    assert isinstance(d.get("modulos"), dict) and len(d["modulos"]) >= 4

    # Tabelas centrais conhecidas precisam estar presentes e válidas
    for nome in ("efsaidas", "geempre", "ctlancto", "foempregados"):
        info = mapa.info(nome)
        assert info is not None, f"Tabela central ausente do mapa.json: {nome}"
        # Chaves internas pré-calculadas (_texto, _cols_norm) não vazam em info()
        assert all(not k.startswith("_") for k in info)
        assert info.get("finalidade")
        assert info.get("importancia") in ("alta", "media", "baixa")

    # Aceita prefixo bethadba.
    assert mapa.info("bethadba.efsaidas") == mapa.info("efsaidas")


def test_mapa_resumo_peso_e_modulos_texto():
    assert mapa.peso("efsaidas") in (8.0, 2.0, -4.0)
    assert mapa.peso("tabela_inexistente_xyz") == 0.0

    res = mapa.resumo("efsaidas")
    assert "finalidade" in res
    assert mapa.resumo("tabela_inexistente_xyz") == {}

    txt = mapa.modulos_texto()
    assert "## Mapa dos módulos" in txt
    assert "`ef*`" in txt


def test_mapa_assunto_busca_e_respeita_bloqueio(fake_odbc, monkeypatch: pytest.MonkeyPatch):
    r = mapa.assunto("faturamento")
    assert r["temas"]
    assert any("efsaidas" in [t["tabela"].lower() for t in tm["tabelas"]] for tm in r["temas"])

    # Com folha bloqueada, nenhuma tabela fo* aparece em mapa_assunto
    fake_odbc(lambda sql, params: (["table_name"], [("foempregados",), ("efsaidas",), ("geempre",)]))
    monkeypatch.setenv("DOMINIO_AI_BLOCK", "folha")
    r_folha = mapa.assunto("ferias folha")
    for tm in r_folha["temas"]:
        for tab in tm["tabelas"]:
            assert not tab["tabela"].lower().startswith("fo")


def test_mapa_assunto_rejeita_termos_vazios():
    with pytest.raises(ValueError, match="3\\+ letras"):
        mapa.assunto("a e o")
