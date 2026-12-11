"""Configuração explícita de runtime do pacote `dominio_mcp`.

Permite que aplicativos hospedeiros (ex.: GUIs desktop ou serviços) definam nome do app,
pasta de dados, variável de ambiente de perfil de conexão e serviço do Cofre do Windows
no boot via `configurar(...)`, sem acoplar o pacote a nenhum aplicativo específico.

No modo standalone (`python -m dominio_mcp`), os padrões mantêm o comportamento
baseado em `.env` e variáveis `DOMINIO_*`.
"""

from __future__ import annotations

import json
import os
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping

from dotenv import load_dotenv

DEFAULT_APP_NAME = "dominio-mcp"
DEFAULT_ENV_CONEXAO = "DOMINIO_CONNECTION"

CONN_ENV_KEYS: tuple[str, ...] = (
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
)

CarregadorConexao = Callable[[str], Mapping[str, str | None] | None]

_PROJECT_ROOT = Path(__file__).resolve().parents[2]


def pasta_dados_padrao(app_nome: str) -> Path:
    """Pasta de dados padrão do SO para um aplicativo (`%APPDATA%\\<app>` no Windows)."""
    nome = (app_nome or DEFAULT_APP_NAME).strip() or DEFAULT_APP_NAME
    appdata = os.getenv("APPDATA")
    if appdata:
        return Path(appdata) / nome
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / nome
    if sys.platform == "win32":
        return Path.home() / nome
    xdg = os.getenv("XDG_CONFIG_HOME")
    return (Path(xdg) if xdg else Path.home() / ".config") / nome


@dataclass(frozen=True)
class Config:
    """Configuração ativa do pacote `dominio_mcp`."""

    app_nome: str = DEFAULT_APP_NAME
    pasta_dados: Path | None = None
    env_conexao: str = DEFAULT_ENV_CONEXAO
    servico_cofre: str | None = None
    env_file: Path | None = None
    export_dir: Path | None = None
    carregador_conexao: CarregadorConexao | None = None


_lock = threading.RLock()
_config = Config()


# Variáveis que os apps já passam ao abrir o servidor MCP (CLIs de IA): continuam valendo sem
# precisar de DOMINIO_APP_NAME/DOMINIO_CONNECTION_ENV/DOMINIO_KEYRING_SERVICE.
#   variável da conexão -> [(nome do app = pasta em %APPDATA%, serviço do Cofre), ...]
# Com mais de um candidato, vale o primeiro cuja pasta existe (o Domínio Dashboards virou Mirante
# na 0.9 e renomeia a pasta na primeira abertura).
APPS_CONHECIDOS: dict[str, list[tuple[str, str]]] = {
    "DOMINIO_DASH_CONNECTION": [("Mirante", "mirante"), ("DominioDashboards", "dominio-dashboards")],
    "BUSCAI_CONNECTION": [("BuscAI", "buscai")],
}


def _app_conhecido(var: str) -> tuple[str, str]:
    candidatos = APPS_CONHECIDOS[var]
    for app, cofre in candidatos:
        if pasta_dados_padrao(app).is_dir():
            return app, cofre
    return candidatos[0]


def _config_from_env() -> Config:
    """Constrói uma configuração inicial a partir de variáveis de ambiente genéricas, se definidas."""
    raw_app = (os.getenv("DOMINIO_APP_NAME") or "").strip()
    raw_dir = (os.getenv("DOMINIO_DATA_DIR") or "").strip()
    raw_env_conn = (os.getenv("DOMINIO_CONNECTION_ENV") or "").strip()
    raw_vault = (os.getenv("DOMINIO_KEYRING_SERVICE") or "").strip()

    if not raw_env_conn:
        for var in APPS_CONHECIDOS:
            if (os.getenv(var) or "env").strip() != "env":
                app, cofre = _app_conhecido(var)
                raw_env_conn = var
                raw_app = raw_app or app
                raw_vault = raw_vault or cofre
                break

    app_nome = raw_app or DEFAULT_APP_NAME
    pasta_dados: Path | None
    if raw_dir:
        pasta_dados = Path(raw_dir)
    elif raw_app and raw_app != DEFAULT_APP_NAME:
        pasta_dados = pasta_dados_padrao(raw_app)
    else:
        pasta_dados = None

    return Config(
        app_nome=app_nome,
        pasta_dados=pasta_dados,
        env_conexao=raw_env_conn or DEFAULT_ENV_CONEXAO,
        servico_cofre=raw_vault or None,
    )


def configuracao() -> Config:
    """Retorna a configuração ativa atual do pacote."""
    with _lock:
        return _config


def resolver_env_file(cfg: Config | None = None) -> Path:
    """Resolve qual `.env` carregar: explícito, `DOMINIO_ENV_FILE`, `<pasta_dados>/.env`,
    `./.env` ou `<raiz_do_projeto>/.env`."""
    c = cfg or configuracao()
    if c.env_file is not None:
        return c.env_file
    env_override = os.getenv("DOMINIO_ENV_FILE")
    if env_override:
        return Path(env_override)
    if c.pasta_dados is not None:
        app_env = c.pasta_dados / ".env"
        if app_env.exists():
            return app_env
    cwd_env = Path.cwd() / ".env"
    if cwd_env.exists():
        return cwd_env
    return _PROJECT_ROOT / ".env"


def resolver_export_dir(cfg: Config | None = None) -> Path:
    """Resolve a pasta padrão de exportação de CSV."""
    c = cfg or configuracao()
    if c.export_dir is not None:
        return c.export_dir
    env_dir = os.getenv("DOMINIO_EXPORT_DIR")
    if env_dir:
        return Path(env_dir)
    return Path.home() / "Documents" / "dominio-exports"


def carregar_dotenv(cfg: Config | None = None, *, override: bool = False) -> Path:
    """Carrega o arquivo `.env` resolvido para a configuração atual."""
    path = resolver_env_file(cfg)
    load_dotenv(path, override=override)
    return path


def perfil_para_env(perfil: Mapping[str, Any], pwd: str | None = None) -> dict[str, str | None]:
    """Converte um perfil de conexão (`settings.json`) em variáveis `DOMINIO_*`."""
    out: dict[str, str | None] = {k: None for k in CONN_ENV_KEYS}
    tipo = str(perfil.get("tipo") or "servidor").strip().lower()
    if tipo == "string":
        cs = str(perfil.get("conn_str") or "").strip().rstrip(";")
        if pwd and "pwd=" not in cs.lower():
            cs += f";PWD={pwd}"
        out["DOMINIO_CONN_STR"] = cs
    elif tipo == "dsn":
        out.update(
            DOMINIO_DSN=str(perfil.get("dsn") or ""),
            DOMINIO_UID=str(perfil["uid"]) if perfil.get("uid") else None,
            DOMINIO_PWD=pwd,
        )
    else:
        out.update(
            DOMINIO_UID=str(perfil.get("uid") or ""),
            DOMINIO_PWD=pwd or "",
            DOMINIO_SERVER=str(perfil.get("server") or "Contabil"),
            DOMINIO_DATABASE=str(perfil.get("database") or "Contabil"),
            DOMINIO_DRIVER=str(perfil.get("driver") or "SQL Anywhere 17"),
            DOMINIO_HOST=str(perfil["host"]) if perfil.get("host") else None,
            DOMINIO_AUTOSTART="1" if perfil.get("autostart") else "0",
            DOMINIO_DBFILE=str(perfil["dbfile"]) if perfil.get("dbfile") else None,
        )
    return out


def _ler_senha_cofre(servico_cofre: str | None, conn_id: str) -> str | None:
    if not servico_cofre:
        return None
    try:
        import keyring

        return keyring.get_password(servico_cofre, f"db_pwd:{conn_id}")
    except Exception:
        return None


def _carregar_perfil_pasta_dados(pasta_dados: Path, servico_cofre: str | None, conn_id: str) -> dict[str, str | None] | None:
    settings_path = pasta_dados / "settings.json"
    try:
        data = json.loads(settings_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    connections = data.get("connections")
    if not isinstance(connections, list):
        return None
    perfil = next((c for c in connections if isinstance(c, dict) and c.get("id") == conn_id), None)
    if perfil is None:
        return None
    pwd = _ler_senha_cofre(servico_cofre, conn_id)
    return perfil_para_env(perfil, pwd)


def _aplicar_env_map(env_map: Mapping[str, str | None]) -> None:
    for key in CONN_ENV_KEYS:
        if key not in env_map:
            continue
        val = env_map[key]
        if val is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = str(val)


def _resetar_caches() -> None:
    from . import acesso, catalog, db

    db.reset()
    catalog.reset()
    acesso.reset()


def aplicar_conexao_ambiente(cfg: Config | None = None) -> str:
    """Se a variável `cfg.env_conexao` apontar para um perfil != `'env'`, carrega o perfil
    (via `carregador_conexao` ou `<pasta_dados>/settings.json` + Cofre) e aplica em `os.environ`."""
    c = cfg or configuracao()
    raw = os.getenv(c.env_conexao)
    pasta_standalone: Path | None = None
    if raw is None and c.pasta_dados is None and c.carregador_conexao is None:
        # Uso standalone: vale a conexão ativa escolhida pelo chat (nova_conexao/usar_conexao).
        pasta_standalone = pasta_dados_padrao(c.app_nome)
        try:
            data = json.loads((pasta_standalone / "settings.json").read_text(encoding="utf-8"))
            raw = str(data.get("active_connection") or "env") if isinstance(data, dict) else None
        except (OSError, ValueError):
            raw = None
    conn_id = (raw or "env").strip()
    if not conn_id or conn_id == "env":
        return "env"

    env_map: Mapping[str, str | None] | None = None
    changed = False
    if pasta_standalone is not None:
        env_map = _carregar_perfil_pasta_dados(pasta_standalone, c.servico_cofre or "dominio-mcp", conn_id)
        if env_map is not None:
            _aplicar_env_map(env_map)
            changed = True
    elif c.carregador_conexao is not None:
        env_map = c.carregador_conexao(conn_id)
        if env_map is not None:
            _aplicar_env_map(env_map)
        changed = True
    elif c.pasta_dados is not None:
        env_map = _carregar_perfil_pasta_dados(c.pasta_dados, c.servico_cofre, conn_id)
        if env_map is not None:
            _aplicar_env_map(env_map)
            changed = True

    if changed:
        _resetar_caches()
        return conn_id
    return "env"


def configurar(
    app_nome: str | None = None,
    pasta_dados: Path | str | None = None,
    env_conexao: str | None = None,
    servico_cofre: str | None = None,
    *,
    env_file: Path | str | None = None,
    export_dir: Path | str | None = None,
    carregador_conexao: CarregadorConexao | None = None,
    carregar_env: bool = True,
    override_env: bool = False,
    aplicar_conexao: bool = True,
) -> Config:
    """Configura o pacote `dominio_mcp` para o aplicativo hospedeiro.

    Deve ser chamada no boot do aplicativo antes de executar consultas ou subir o servidor MCP.
    Quando não chamada, valem os padrões do servidor MCP standalone (`python -m dominio_mcp`).

    Parâmetros:
        app_nome: Nome identificador do app (usado em `AppInfo` do ODBC, comentários do script
            de usuário somente leitura e fallback de `pasta_dados`). Padrão: `"dominio-mcp"`.
        pasta_dados: Pasta de dados do app onde residem `.env` e/ou `settings.json`.
            Se omitida e `app_nome` for informado, usa `pasta_dados_padrao(app_nome)`.
        env_conexao: Nome da variável de ambiente que informa o ID do perfil de conexão ativo
            (ex.: `"DOMINIO_DASH_CONNECTION"` ou `"BUSCAI_CONNECTION"`). Padrão: `"DOMINIO_CONNECTION"`.
        servico_cofre: Nome do serviço no Cofre de Credenciais do SO (`keyring`) usado para ler
            senhas de conexão (`db_pwd:<id>`). Padrão: `None`.
        env_file: Caminho explícito de arquivo `.env` (tem precedência sobre `DOMINIO_ENV_FILE`).
        export_dir: Pasta padrão para arquivos CSV gerados por `exportar_csv`.
        carregador_conexao: Callback opcional `(conn_id) -> Mapping[str, str | None] | None`
            para resolver perfis de conexão por conta própria.
        carregar_env: Se `True` (padrão), carrega o `.env` resolvido.
        override_env: Se `True`, sobrescreve variáveis já definidas ao carregar o `.env`.
        aplicar_conexao: Se `True` (padrão), aplica o perfil indicado em `env_conexao` se != `"env"`.
    """
    global _config

    nome = (app_nome or DEFAULT_APP_NAME).strip() or DEFAULT_APP_NAME
    if pasta_dados is not None:
        pasta: Path | None = Path(pasta_dados)
    elif app_nome and nome != DEFAULT_APP_NAME:
        pasta = pasta_dados_padrao(nome)
    else:
        pasta = None

    env_var = (env_conexao or DEFAULT_ENV_CONEXAO).strip() or DEFAULT_ENV_CONEXAO
    cofre = servico_cofre.strip() if servico_cofre else None
    arq_env = Path(env_file) if env_file is not None else None
    dir_export = Path(export_dir) if export_dir is not None else None

    cfg = Config(
        app_nome=nome,
        pasta_dados=pasta,
        env_conexao=env_var,
        servico_cofre=cofre,
        env_file=arq_env,
        export_dir=dir_export,
        carregador_conexao=carregador_conexao,
    )
    with _lock:
        _config = cfg

    if carregar_env:
        carregar_dotenv(cfg, override=override_env)
    if aplicar_conexao:
        aplicar_conexao_ambiente(cfg)

    return cfg


def resetar_configuracao(*, limpar_caches: bool = False) -> Config:
    """Restaura a configuração padrão standalone (`dominio-mcp`)."""
    global _config
    with _lock:
        _config = Config()
        cfg = _config
    if limpar_caches:
        _resetar_caches()
    return cfg


def inicializar_ambiente() -> Config:
    """Inicialização leve executada no import do pacote (respeita `DOMINIO_*` do ambiente)."""
    global _config
    cfg = _config_from_env()
    with _lock:
        _config = cfg
    carregar_dotenv(cfg, override=False)
    aplicar_conexao_ambiente(cfg)
    return cfg
