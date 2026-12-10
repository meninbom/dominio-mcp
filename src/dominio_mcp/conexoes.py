"""Perfis de conexão criados pelo chat (ferramentas `nova_conexao`, `listar_conexoes`, `usar_conexao`).

O agente informa só os dados que não são secretos (nome, usuário externo, servidor, banco, host).
A SENHA nunca passa pela conversa: é pedida numa janela local do Windows (campo mascarado), aberta
pelo próprio servidor MCP na máquina do usuário, e vai direto para o Cofre do Windows (`keyring`).

Os perfis ficam no mesmo formato dos apps Domínio Dashboards e BuscAI (`settings.json` com a lista
`connections` e `active_connection`), na pasta de dados configurada (`%APPDATA%\\dominio-mcp` no uso
standalone, ou a pasta do app que abriu o servidor). A senha fica no Cofre como `db_pwd:<id>`.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import unicodedata
from pathlib import Path
from typing import Any, Callable

from . import runtime

SERVICO_COFRE_PADRAO = "dominio-mcp"
_lock = threading.RLock()

# Senhas digitadas nesta sessão quando o Cofre não está disponível (somente em memória).
_senhas_sessao: dict[str, str] = {}

# Janela de senha: roda num processo separado (o stdout do servidor é o canal MCP; o tkinter não
# pode escrever nele). Devolve a senha pelo stdout do processo filho, nunca pela conversa.
_DIALOGO = r"""
import sys, tkinter as tk
titulo, rotulo = sys.argv[1], sys.argv[2]
res = {"v": None}
root = tk.Tk(); root.title(titulo); root.resizable(False, False)
root.attributes("-topmost", True)
tk.Label(root, text=rotulo, justify="left", padx=16, pady=10).pack(anchor="w")
e = tk.Entry(root, show="*", width=36); e.pack(padx=16, pady=(0, 10)); e.focus_force()
def ok(*_): res["v"] = e.get(); root.destroy()
def cancelar(*_): root.destroy()
f = tk.Frame(root); f.pack(pady=(0, 12))
tk.Button(f, text="Conectar", width=12, command=ok).pack(side="left", padx=6)
tk.Button(f, text="Cancelar", width=12, command=cancelar).pack(side="left", padx=6)
root.bind("<Return>", ok); root.bind("<Escape>", cancelar)
root.update_idletasks()
x = (root.winfo_screenwidth() - root.winfo_width()) // 2
y = (root.winfo_screenheight() - root.winfo_height()) // 3
root.geometry(f"+{x}+{y}"); root.lift(); root.focus_force()
root.mainloop()
if res["v"] is None:
    sys.exit(2)
sys.stdout.write(res["v"])
"""


# ------------------------------------------------------------------ armazenamento


def pasta() -> Path:
    cfg = runtime.configuracao()
    return cfg.pasta_dados or runtime.pasta_dados_padrao(cfg.app_nome)


def servico_cofre() -> str:
    return runtime.configuracao().servico_cofre or SERVICO_COFRE_PADRAO


def _settings_path() -> Path:
    return pasta() / "settings.json"


def _ler() -> dict[str, Any]:
    try:
        data = json.loads(_settings_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _gravar(data: dict[str, Any]) -> None:
    path = _settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _perfis(data: dict[str, Any]) -> list[dict[str, Any]]:
    conns = data.get("connections")
    return [c for c in conns if isinstance(c, dict) and c.get("id")] if isinstance(conns, list) else []


def _slug(nome: str) -> str:
    s = unicodedata.normalize("NFKD", nome).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")[:40] or "conexao"


def _keyring():
    try:
        import keyring

        return keyring
    except Exception:
        return None


def _salvar_senha(conn_id: str, senha: str) -> bool:
    kr = _keyring()
    if kr is not None:
        try:
            kr.set_password(servico_cofre(), f"db_pwd:{conn_id}", senha)
            return True
        except Exception:
            pass
    _senhas_sessao[conn_id] = senha
    return False


def _ler_senha(conn_id: str) -> str | None:
    if conn_id in _senhas_sessao:
        return _senhas_sessao[conn_id]
    kr = _keyring()
    if kr is None:
        return None
    try:
        return kr.get_password(servico_cofre(), f"db_pwd:{conn_id}")
    except Exception:
        return None


def _apagar_senha(conn_id: str) -> None:
    _senhas_sessao.pop(conn_id, None)
    kr = _keyring()
    if kr is None:
        return
    try:
        kr.delete_password(servico_cofre(), f"db_pwd:{conn_id}")
    except Exception:
        pass


def _resumo(p: dict[str, Any], ativa: str) -> dict[str, Any]:
    return {
        "id": p.get("id"),
        "nome": p.get("nome") or p.get("id"),
        "usuario": p.get("uid") or "",
        "servidor": p.get("server") or "",
        "banco": p.get("database") or "",
        "host": p.get("host") or "",
        "ativa": p.get("id") == ativa,
        "tem_senha": _ler_senha(str(p.get("id"))) is not None,
    }


# ------------------------------------------------------------------ senha (fora do chat)


PedirSenha = Callable[[str, str], str | None]


def pedir_senha_janela(titulo: str, rotulo: str, timeout: int = 300) -> str | None:
    """Abre uma janela local com campo mascarado. Devolve a senha, None se o usuário cancelou.
    Lança RuntimeError se não houver interface gráfica disponível."""
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe":
        exe = exe.with_name("python.exe")
    try:
        proc = subprocess.run(
            [str(exe), "-I", "-c", _DIALOGO, titulo, rotulo],
            capture_output=True, text=True, encoding="utf-8", timeout=timeout,
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired:
        return None
    except OSError as e:
        raise RuntimeError(f"Não foi possível abrir a janela de senha: {e}") from e
    if proc.returncode == 2:
        return None
    if proc.returncode != 0:
        raise RuntimeError("Não foi possível abrir a janela de senha (sem interface gráfica).")
    return proc.stdout


_pedir_senha: PedirSenha = pedir_senha_janela  # substituível nos testes


# ------------------------------------------------------------------ operações


def ativa() -> str:
    cfg = runtime.configuracao()
    return (os.getenv(cfg.env_conexao) or "").strip() or str(_ler().get("active_connection") or "env")


def listar() -> dict[str, Any]:
    data = _ler()
    at = ativa()
    perfis = [_resumo(p, at) for p in _perfis(data)]
    return {
        "conexao_ativa": at,
        "conexoes": [{"id": "env", "nome": "Arquivo .env", "ativa": at == "env"}] + perfis,
        "pasta": str(pasta()),
    }


def _ativar(perfil: dict[str, Any], senha: str | None) -> None:
    cfg = runtime.configuracao()
    runtime._aplicar_env_map(runtime.perfil_para_env(perfil, senha))
    os.environ[cfg.env_conexao] = str(perfil["id"])
    runtime._resetar_caches()


def nova(
    nome: str,
    usuario: str,
    servidor: str = "Contabil",
    banco: str = "Contabil",
    host: str = "",
    driver: str = "SQL Anywhere 17",
    ativar: bool = True,
    *,
    sondar: Callable[[str], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    from . import db

    nome = (nome or "").strip()
    usuario = (usuario or "").strip()
    if not nome or not usuario:
        raise ValueError("Informe o nome da conexão e o usuário externo do banco.")
    if host and not re.match(r"^[\w.\-]+(:\d{1,5})?$", host.strip()):
        raise ValueError("Host inválido. Use IP ou nome da máquina, com porta opcional (ex.: 192.168.0.10:2638).")

    with _lock:
        data = _ler()
        existentes = {str(p["id"]) for p in _perfis(data)}
    base = _slug(nome)
    conn_id, n = base, 2
    while conn_id in existentes or conn_id == "env":
        conn_id, n = f"{base}-{n}", n + 1

    perfil = {
        "id": conn_id, "nome": nome, "tipo": "servidor", "uid": usuario,
        "server": (servidor or "Contabil").strip(), "database": (banco or "Contabil").strip(),
        "driver": (driver or "SQL Anywhere 17").strip(), "host": host.strip(),
        "autostart": False, "dbfile": "", "somente_leitura": True,
    }
    destino = f"{perfil['server']}/{perfil['database']}" + (f" em {perfil['host']}" if perfil["host"] else " (local)")
    try:
        senha = _pedir_senha(
            "Domínio — nova conexão",
            f"Senha do usuário {usuario}\nConexão: {nome}\nBanco: {destino}",
        )
    except RuntimeError as e:
        with _lock:
            data = _ler()
            data.setdefault("connections", []).append(perfil)
            _gravar(data)
        return {"status": "sem_janela", "id": conn_id, "mensagem": str(e) + " O perfil foi salvo sem senha "
                f"e sem testar. Peça ao usuário para rodar no terminal: dominio-mcp conexao-senha {conn_id} "
                "e depois chame usar_conexao."}
    if senha is None:
        return {"status": "cancelado", "mensagem": "O usuário cancelou a janela de senha. Nada foi salvo."}

    env = runtime.perfil_para_env(perfil, senha)
    try:
        info = (sondar or db.probe)(db.connection_string(env))
    except Exception as e:  # pyodbc.Error e afins: não salva um perfil que não conecta
        msg = str(e)
        if senha:
            msg = msg.replace(senha, "***")
        return {"status": "falhou", "mensagem": "A conexão não respondeu. Nada foi salvo.",
                "erro": msg[:500], "dica": "Confira usuário, servidor (nome do motor), banco e host:porta; "
                "depois chame nova_conexao de novo."}

    with _lock:
        data = _ler()
        data.setdefault("connections", [])
        if not isinstance(data["connections"], list):
            data["connections"] = []
        data["connections"].append(perfil)
        if ativar:
            data["active_connection"] = conn_id
        _gravar(data)
    no_cofre = _salvar_senha(conn_id, senha)
    if ativar:
        _ativar(perfil, senha)
    return {
        "status": "ok",
        "id": conn_id,
        "ativa": ativar,
        "banco_conectado": info,
        "senha_guardada": "Cofre do Windows" if no_cofre else "somente nesta sessão (keyring indisponível)",
    }


def usar(conn_id: str) -> dict[str, Any]:
    conn_id = (conn_id or "").strip()
    cfg = runtime.configuracao()
    with _lock:
        data = _ler()
        if conn_id == "env":
            perfil = None
        else:
            perfil = next((p for p in _perfis(data) if p["id"] == conn_id), None)
            if perfil is None:
                raise ValueError(f"Conexão {conn_id!r} não encontrada. Veja listar_conexoes.")
        data["active_connection"] = conn_id
        _gravar(data)
    if perfil is None:
        os.environ[cfg.env_conexao] = "env"
        for k in runtime.CONN_ENV_KEYS:
            os.environ.pop(k, None)
        runtime.carregar_dotenv(cfg, override=True)
        runtime._resetar_caches()
    else:
        senha = _ler_senha(conn_id)
        if senha is None:
            senha = _pedir_senha("Domínio — senha", f"Senha do usuário {perfil.get('uid')}\nConexão: {perfil.get('nome')}")
            if senha is None:
                return {"status": "cancelado", "mensagem": "Sem senha, a conexão não foi trocada."}
            _salvar_senha(conn_id, senha)
        _ativar(perfil, senha)
    return {"status": "ok", "conexao_ativa": conn_id}


def remover(conn_id: str) -> dict[str, Any]:
    conn_id = (conn_id or "").strip()
    if conn_id == "env":
        raise ValueError("A conexão do arquivo .env não pode ser removida por aqui.")
    with _lock:
        data = _ler()
        perfis = _perfis(data)
        if not any(p["id"] == conn_id for p in perfis):
            raise ValueError(f"Conexão {conn_id!r} não encontrada.")
        data["connections"] = [p for p in data.get("connections", []) if not (isinstance(p, dict) and p.get("id") == conn_id)]
        era_ativa = data.get("active_connection") == conn_id
        if era_ativa:
            data["active_connection"] = "env"
        _gravar(data)
    _apagar_senha(conn_id)
    if era_ativa:
        usar("env")
    return {"status": "ok", "removida": conn_id, "conexao_ativa": "env" if era_ativa else ativa()}


def senha_pelo_terminal(nome_ou_id: str) -> int:
    """`dominio-mcp conexao-senha <nome|id>`: grava a senha de um perfil existente lendo do terminal."""
    import getpass

    data = _ler()
    alvo = next((p for p in _perfis(data) if p["id"] == nome_ou_id or p.get("nome") == nome_ou_id), None)
    if alvo is None:
        print(f"Conexão {nome_ou_id!r} não encontrada em {_settings_path()}.", file=sys.stderr)
        return 1
    senha = getpass.getpass(f"Senha do usuário {alvo.get('uid')} ({alvo.get('nome')}): ")
    if not senha:
        print("Senha vazia: nada foi gravado.", file=sys.stderr)
        return 1
    if not _salvar_senha(str(alvo["id"]), senha):
        print("keyring indisponível: instale o extra 'cofre'.", file=sys.stderr)
        return 1
    print("Senha gravada no Cofre do Windows.")
    return 0
