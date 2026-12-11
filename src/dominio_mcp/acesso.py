"""Áreas do banco que a IA pode consultar (perfil de acesso) e checagem de permissões do usuário.

As tabelas da Domínio têm prefixo por módulo: ef = escrita fiscal, fo = folha, ct = contabilidade,
ge = cadastros gerais (empresas, impostos: sempre liberado). DOMINIO_AI_BLOCK lista as áreas
bloqueadas para a IA, ex.: "folha,contabil" (o app de dashboards define a partir das Configurações).
A trava vale para tudo que a IA pede: consultas, amostras, descrição e busca de tabelas, gráficos
e documentos. Não substitui as permissões do usuário do banco, que são a proteção de verdade.
"""

from __future__ import annotations

import os
import re
import threading
from typing import Any

from . import db

OWNER = "bethadba"
AREAS = {"fiscal": ("ef",), "folha": ("fo",), "contabil": ("ct",)}
LABEL = {"fiscal": "Fiscal", "folha": "Folha de pagamento", "contabil": "Contábil", "outros": "Outros módulos"}
SEMPRE = ("ge",)  # cadastros gerais: empresas, impostos...

_tables: set[str] | None = None
_lock = threading.Lock()


def reset() -> None:
    """Esquece a lista de tabelas (troca de conexão)."""
    global _tables
    with _lock:
        _tables = None


def bloqueadas() -> set[str]:
    return {a.strip() for a in os.getenv("DOMINIO_AI_BLOCK", "").split(",") if a.strip()}


def area_de(tabela: str) -> str:
    t = tabela.rsplit(".", 1)[-1].lower()
    if t.startswith(SEMPRE):
        return "geral"
    for area, prefixos in AREAS.items():
        if t.startswith(prefixos):
            return area
    return "outros"


def permitida(tabela: str) -> bool:
    b = bloqueadas()
    return not b or area_de(tabela) not in b


def _todas() -> set[str]:
    global _tables
    with _lock:
        if _tables is None:
            r = db.run_select(
                "SELECT t.table_name FROM SYS.SYSTAB t JOIN SYS.SYSUSER u ON u.user_id = t.creator "
                "WHERE u.user_name = ?", [OWNER], 20000, check=False)
            _tables = {str(x[0]).lower() for x in r["rows"]}
        return _tables


def _erro(tabela: str) -> PermissionError:
    a = area_de(tabela)
    return PermissionError(f"A área {LABEL.get(a, a)} está bloqueada para a IA neste computador "
                           f"(tabela {tabela}). Peça ao responsável para liberar em Configurações > Acesso.")


def checar_tabela(tabela: str) -> None:
    if bloqueadas() and not permitida(tabela):
        raise _erro(tabela)


def checar_sql(sql: str) -> None:
    """Recusa SQL que cite tabelas de áreas bloqueadas (qualquer identificador que seja tabela)."""
    if not bloqueadas():
        return
    limpo = db._strip_comments_and_strings(sql)
    nomes = _todas()
    for tok in set(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", limpo)):
        if tok.lower() in nomes and not permitida(tok):
            raise _erro(tok)


def filtrar(res: Any) -> Any:
    """Tira tabelas bloqueadas de resultados de busca/listagem (dicts com 'tabela' ou colunas)."""
    if not bloqueadas():
        return res
    if isinstance(res, dict) and "columns" in res and "rows" in res:
        cols = [c.lower() for c in res["columns"]]
        if "tabela" in cols:
            i = cols.index("tabela")
            rows = [r for r in res["rows"] if permitida(str(r[i]))]
            return {**res, "rows": rows, "row_count": len(rows)}
        return res
    if isinstance(res, dict):
        return {k: filtrar(v) for k, v in res.items()}
    if isinstance(res, list):
        return [x for x in (filtrar(v) for v in res)
                if not (isinstance(x, dict) and "tabela" in x and not permitida(str(x["tabela"])))]
    return res


# ------------------------------------------------- permissões do usuário do banco


def permissoes() -> dict[str, Any]:
    """Quem está conectado e se consegue alterar dados (DBA, RESOURCE ou permissão de escrita)."""
    def q(sql: str) -> list[list[Any]]:
        try:
            return db.run_select(sql, None, 1000, check=False)["rows"]
        except Exception:
            return []

    usuario = (q("SELECT CURRENT USER") or [["?"]])[0][0]
    grupos = [r[0] for r in q("SELECT group_name FROM SYS.SYSGROUPS WHERE member_name = CURRENT USER")]
    alvo = [str(usuario), *[str(g) for g in grupos]]
    lista = ",".join("'" + n.replace("'", "''") + "'" for n in alvo)
    auth = [r[0] for r in q(f"SELECT a.auth FROM SYS.SYSUSERAUTHORITY a JOIN SYS.SYSUSER u ON u.user_id = a.user_id "
                            f"WHERE u.user_name IN ({lista})")]
    escrita = q(f"SELECT u.user_name, t.table_name FROM SYS.SYSTABLEPERM p JOIN SYS.SYSUSER u ON u.user_id = p.grantee "
                f"JOIN SYS.SYSTAB t ON t.table_id = p.stable_id WHERE u.user_name IN ({lista}) AND (p.insertauth <> 'N' "
                f"OR p.updateauth <> 'N' OR p.deleteauth <> 'N' OR p.alterauth <> 'N') ORDER BY 1, 2")
    n_escrita = len(escrita)
    perigosas = [a for a in auth if str(a).upper() in ("DBA", "RESOURCE", "REMOTE DBA")]
    return {"usuario": usuario, "grupos": grupos, "autoridades": auth, "tabelas_com_escrita": n_escrita,
            "escrita": [{"via": str(g), "tabela": str(t)} for g, t in escrita[:200]],
            "somente_leitura": not perigosas and n_escrita == 0}


_ROTULOS = {"Mirante": "o Mirante", "DominioDashboards": "o Domínio Dashboards", "BuscAI": "o BuscAI"}


def _rotulo_app() -> str:
    from . import runtime

    nome = runtime.configuracao().app_nome
    return _ROTULOS.get(nome, "o acesso à Domínio por IA (dominio-mcp, Mirante, BuscAI)")


def script_usuario_leitura(usuario: str, areas: list[str]) -> str:
    """SQL para o DBA criar um usuário só de leitura com SELECT apenas nas áreas escolhidas."""
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{1,30}", usuario or ""):
        raise ValueError("Nome de usuário inválido (letras, números e _).")
    tabelas = sorted(_todas())
    escolhidas = [t for t in tabelas if area_de(t) == "geral" or area_de(t) in areas]
    linhas = [
        f"-- Usuário só de leitura para {_rotulo_app()} ({len(escolhidas)} tabelas: geral + {', '.join(areas) or 'nenhuma área'})",
        "-- Rode como DBA no Interactive SQL (dbisql) conectado ao banco da Domínio.",
        "-- Troque a senha abaixo antes de rodar e depois cadastre o usuário em Configurações > Conexão.",
        f"CREATE USER {usuario} IDENTIFIED BY 'TROQUE_ESTA_SENHA';",
        "",
    ]
    linhas += [f"GRANT SELECT ON {OWNER}.{t} TO {usuario};" for t in escolhidas]
    return "\n".join(linhas) + "\n"
