"""Nova conexão pelo chat: senha fora da conversa, teste antes de salvar, troca e remoção."""

from __future__ import annotations

import json
import os
import sys
import types
from pathlib import Path

import pytest

from dominio_mcp import conexoes, runtime


@pytest.fixture(autouse=True)
def _ambiente(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    for v in ("DOMINIO_CONNECTION", "DOMINIO_APP_NAME", "DOMINIO_DATA_DIR", "DOMINIO_CONNECTION_ENV",
              "DOMINIO_KEYRING_SERVICE", "DOMINIO_DASH_CONNECTION", "BUSCAI_CONNECTION", "DOMINIO_ENV_FILE"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    runtime.resetar_configuracao()
    conexoes._senhas_sessao.clear()
    yield
    runtime.resetar_configuracao()


@pytest.fixture
def cofre(monkeypatch: pytest.MonkeyPatch):
    senhas: dict[tuple[str, str], str] = {}
    mod = types.ModuleType("keyring")
    mod.get_password = lambda s, u: senhas.get((s, u))  # type: ignore[attr-defined]
    mod.set_password = lambda s, u, p: senhas.__setitem__((s, u), p)  # type: ignore[attr-defined]
    mod.delete_password = lambda s, u: senhas.pop((s, u), None)  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "keyring", mod)
    return senhas


@pytest.fixture
def janela(monkeypatch: pytest.MonkeyPatch):
    estado = {"senha": "s3gredo", "chamadas": []}

    def pedir(titulo: str, rotulo: str):
        estado["chamadas"].append(rotulo)
        if isinstance(estado["senha"], Exception):
            raise estado["senha"]
        return estado["senha"]

    monkeypatch.setattr(conexoes, "_pedir_senha", pedir)
    return estado


def _settings(tmp_path: Path) -> dict:
    return json.loads((tmp_path / "dominio-mcp" / "settings.json").read_text(encoding="utf-8"))


def test_nova_conexao_testa_salva_e_ativa(tmp_path: Path, cofre, janela):
    vistos = []
    r = conexoes.nova("Cliente Norte", "EXTERNO", host="10.0.0.5:2638",
                      sondar=lambda cs: vistos.append(cs) or {"usuario": "EXTERNO"})
    assert r["status"] == "ok" and r["id"] == "cliente-norte" and r["ativa"]
    assert "Cofre" in r["senha_guardada"]
    assert "PWD=s3gredo" in vistos[0] and "Host=10.0.0.5:2638" in vistos[0]

    s = _settings(tmp_path)
    perfil = s["connections"][0]
    assert s["active_connection"] == "cliente-norte"
    assert "s3gredo" not in json.dumps(s)  # senha nunca no settings.json
    assert perfil["uid"] == "EXTERNO" and perfil["host"] == "10.0.0.5:2638"
    assert cofre[("dominio-mcp", "db_pwd:cliente-norte")] == "s3gredo"
    assert os.environ["DOMINIO_UID"] == "EXTERNO" and os.environ["DOMINIO_HOST"] == "10.0.0.5:2638"
    assert "s3gredo" not in json.dumps(r)

    lista = conexoes.listar()
    assert lista["conexao_ativa"] == "cliente-norte"
    assert lista["conexoes"][1]["tem_senha"] is True
    assert "s3gredo" not in json.dumps(lista)


def test_falha_de_conexao_nao_salva_e_esconde_senha(tmp_path: Path, cofre, janela):
    def sonda(cs):
        raise RuntimeError("Invalid user ID or password (PWD=s3gredo)")

    r = conexoes.nova("X", "EXTERNO", sondar=sonda)
    assert r["status"] == "falhou" and "s3gredo" not in r["erro"]
    assert not (tmp_path / "dominio-mcp" / "settings.json").exists()
    assert not cofre


def test_cancelar_janela_nao_salva(tmp_path: Path, cofre, janela):
    janela["senha"] = None
    r = conexoes.nova("X", "EXTERNO", sondar=lambda cs: {})
    assert r["status"] == "cancelado"
    assert not (tmp_path / "dominio-mcp" / "settings.json").exists()


def test_sem_interface_grafica_salva_perfil_sem_senha(tmp_path: Path, cofre, janela):
    janela["senha"] = RuntimeError("sem GUI.")
    r = conexoes.nova("Servidor B", "EXTERNO", sondar=lambda cs: {})
    assert r["status"] == "sem_janela" and "conexao-senha servidor-b" in r["mensagem"]
    s = _settings(tmp_path)
    assert s["connections"][0]["id"] == "servidor-b" and "active_connection" not in s


def test_ids_unicos_validacao_e_host(cofre, janela):
    a = conexoes.nova("Matriz", "E", sondar=lambda cs: {})
    b = conexoes.nova("Matriz", "E", sondar=lambda cs: {})
    assert (a["id"], b["id"]) == ("matriz", "matriz-2")
    with pytest.raises(ValueError):
        conexoes.nova("", "E")
    with pytest.raises(ValueError):
        conexoes.nova("Y", "E", host="10.0.0.1;DatabaseFile=x")


def test_usar_e_remover(cofre, janela):
    conexoes.nova("A", "UA", sondar=lambda cs: {}, ativar=False)
    conexoes.nova("B", "UB", sondar=lambda cs: {})
    assert conexoes.usar("a")["conexao_ativa"] == "a"
    assert os.environ["DOMINIO_UID"] == "UA"
    r = conexoes.remover("a")
    assert r["conexao_ativa"] == "env"
    assert ("dominio-mcp", "db_pwd:a") not in cofre
    with pytest.raises(ValueError):
        conexoes.usar("nao-existe")


def test_standalone_reabre_com_conexao_ativa(tmp_path: Path, cofre, janela, monkeypatch: pytest.MonkeyPatch):
    conexoes.nova("Filial", "EXT", sondar=lambda cs: {})
    for k in runtime.CONN_ENV_KEYS + ("DOMINIO_CONNECTION",):
        monkeypatch.delenv(k, raising=False)
    runtime.resetar_configuracao()
    assert runtime.aplicar_conexao_ambiente() == "filial"
    assert os.environ["DOMINIO_UID"] == "EXT" and os.environ["DOMINIO_PWD"] == "s3gredo"


def test_ferramentas_registradas():
    import dominio_mcp

    nomes = {"listar_conexoes", "nova_conexao", "usar_conexao", "remover_conexao", "mapa_assunto", "buscar_colunas"}
    assert nomes <= set(dir(dominio_mcp))
