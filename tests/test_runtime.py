"""Configuração do pacote pelos apps (configurar) e compatibilidade com as variáveis antigas."""

from __future__ import annotations

import json
import sys
import types
from pathlib import Path

import pytest

from dominio_mcp import acesso, runtime

_VARS = ("DOMINIO_APP_NAME", "DOMINIO_DATA_DIR", "DOMINIO_CONNECTION_ENV", "DOMINIO_KEYRING_SERVICE",
         "DOMINIO_CONNECTION", "DOMINIO_DASH_CONNECTION", "BUSCAI_CONNECTION", "DOMINIO_EXPORT_DIR",
         "DOMINIO_ENV_FILE")


@pytest.fixture(autouse=True)
def _limpa(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    for v in _VARS:
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    yield
    runtime.resetar_configuracao()


@pytest.fixture
def cofre(monkeypatch: pytest.MonkeyPatch):
    """keyring falso (o pacote não depende de keyring: os apps é que o instalam)."""
    senhas: dict[tuple[str, str], str] = {}
    mod = types.ModuleType("keyring")
    mod.get_password = lambda s, u: senhas.get((s, u))  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "keyring", mod)
    return senhas


def _settings(pasta: Path, perfis: list[dict]) -> None:
    pasta.mkdir(parents=True, exist_ok=True)
    (pasta / "settings.json").write_text(json.dumps({"connections": perfis}), encoding="utf-8")


def test_padrao_standalone():
    cfg = runtime.resetar_configuracao()
    assert cfg.app_nome == "dominio-mcp" and cfg.pasta_dados is None and cfg.env_conexao == "DOMINIO_CONNECTION"
    assert runtime.aplicar_conexao_ambiente() == "env"
    assert runtime.resolver_export_dir() == Path.home() / "Documents" / "dominio-exports"


def test_configurar_aplica_perfil_do_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cofre):
    pasta = tmp_path / "MeuApp"
    _settings(pasta, [{"id": "c1", "tipo": "servidor", "uid": "EXTERNO", "host": "10.0.0.5:2638"}])
    cofre[("meu-app", "db_pwd:c1")] = "segredo"
    monkeypatch.setenv("MEUAPP_CONNECTION", "c1")
    monkeypatch.delenv("DOMINIO_HOST", raising=False)

    cfg = runtime.configurar("MeuApp", env_conexao="MEUAPP_CONNECTION", servico_cofre="meu-app",
                             export_dir=tmp_path / "csv")
    assert cfg.pasta_dados == pasta
    import os

    assert os.environ["DOMINIO_UID"] == "EXTERNO"
    assert os.environ["DOMINIO_PWD"] == "segredo"
    assert os.environ["DOMINIO_HOST"] == "10.0.0.5:2638"
    assert runtime.resolver_export_dir() == tmp_path / "csv"
    assert runtime.configuracao() is cfg


def test_carregador_proprio_tem_precedencia(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("X_CONN", "abc")
    pedidos: list[str] = []

    def carregar(conn_id: str):
        pedidos.append(conn_id)
        return {"DOMINIO_CONN_STR": "DSN=Teste"}

    runtime.configurar("X", pasta_dados=tmp_path, env_conexao="X_CONN", carregador_conexao=carregar)
    import os

    assert pedidos == ["abc"] and os.environ["DOMINIO_CONN_STR"] == "DSN=Teste"


@pytest.mark.parametrize("var,app,servico", [
    ("DOMINIO_DASH_CONNECTION", "Mirante", "mirante"),
    ("DOMINIO_DASH_CONNECTION", "DominioDashboards", "dominio-dashboards"),
    ("BUSCAI_CONNECTION", "BuscAI", "buscai"),
])
def test_variaveis_antigas_dos_apps(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cofre, var, app, servico):
    """Servidor MCP aberto pelos CLIs de IA dos apps: só recebe a variável da conexão."""
    _settings(tmp_path / app, [{"id": "k9", "tipo": "string", "conn_str": "DSN=Dominio;UID=EXT"}])
    cofre[(servico, "db_pwd:k9")] = "pw"
    monkeypatch.setenv(var, "k9")
    monkeypatch.delenv("DOMINIO_CONN_STR", raising=False)

    cfg = runtime.inicializar_ambiente()
    import os

    assert (cfg.app_nome, cfg.servico_cofre, cfg.env_conexao) == (app, servico, var)
    assert os.environ["DOMINIO_CONN_STR"] == "DSN=Dominio;UID=EXT;PWD=pw"


def test_perfil_inexistente_mantem_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cofre):
    _settings(tmp_path / "BuscAI", [])
    monkeypatch.setenv("BUSCAI_CONNECTION", "nao-existe")
    monkeypatch.setenv("DOMINIO_UID", "do-env")
    runtime.inicializar_ambiente()
    import os

    assert os.environ["DOMINIO_UID"] == "do-env"


def test_env_file_da_pasta_do_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    pasta = tmp_path / "App"
    pasta.mkdir()
    (pasta / ".env").write_text("DOMINIO_DSN=DoApp\n", encoding="utf-8")
    monkeypatch.delenv("DOMINIO_DSN", raising=False)
    cfg = runtime.configurar("App")
    import os

    assert runtime.resolver_env_file(cfg) == pasta / ".env"
    assert os.environ["DOMINIO_DSN"] == "DoApp"


def test_perfil_para_env_tipos():
    assert runtime.perfil_para_env({"tipo": "dsn", "dsn": "D", "uid": "U"}, "p")["DOMINIO_DSN"] == "D"
    srv = runtime.perfil_para_env({"uid": "U"}, None)
    assert srv["DOMINIO_SERVER"] == "Contabil" and srv["DOMINIO_AUTOSTART"] == "0" and srv["DOMINIO_PWD"] == ""
    assert runtime.perfil_para_env({"tipo": "string", "conn_str": "DSN=X;PWD=a;"}, "b")["DOMINIO_CONN_STR"] == "DSN=X;PWD=a"


def test_script_de_usuario_cita_o_app(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(acesso, "_todas", lambda: {"efsaidas", "geempre", "foempregados"})
    runtime.configurar("BuscAI", carregar_env=False, aplicar_conexao=False)
    s = acesso.script_usuario_leitura("LEITOR", ["fiscal"])
    assert s.startswith("-- Usuário só de leitura para o BuscAI")
    assert "GRANT SELECT ON bethadba.efsaidas TO LEITOR;" in s and "foempregados" not in s
    runtime.resetar_configuracao()
    assert "dominio-mcp" in acesso.script_usuario_leitura("LEITOR", [])


def test_dash_prefere_a_pasta_do_mirante(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cofre):
    """Com as duas pastas (Mirante e a antiga DominioDashboards), vale a do Mirante."""
    _settings(tmp_path / "DominioDashboards", [{"id": "k1", "tipo": "string", "conn_str": "DSN=Antigo"}])
    _settings(tmp_path / "Mirante", [{"id": "k1", "tipo": "string", "conn_str": "DSN=Novo"}])
    monkeypatch.setenv("DOMINIO_DASH_CONNECTION", "k1")
    monkeypatch.delenv("DOMINIO_CONN_STR", raising=False)
    cfg = runtime.inicializar_ambiente()
    import os

    assert cfg.app_nome == "Mirante" and os.environ["DOMINIO_CONN_STR"] == "DSN=Novo"


def test_app_pode_desligar_ferramentas_de_conexao(monkeypatch: pytest.MonkeyPatch):
    import dominio_mcp

    assert dominio_mcp.ferramentas_de_conexao() is True
    monkeypatch.setenv("DOMINIO_MCP_CONEXOES", "0")
    assert dominio_mcp.ferramentas_de_conexao() is False


def test_script_cita_o_mirante(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(acesso, "_todas", lambda: {"efsaidas", "geempre"})
    runtime.configurar("Mirante", carregar_env=False, aplicar_conexao=False)
    try:
        assert acesso.script_usuario_leitura("LEITOR", []).startswith("-- Usuário só de leitura para o Mirante")
    finally:
        runtime.resetar_configuracao()
