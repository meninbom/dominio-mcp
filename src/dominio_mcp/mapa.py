"""Mapa curado das tabelas da Domínio (data/mapa.json).

Gerado a partir do catálogo do banco (nomes, descrições, colunas, chaves estrangeiras) e de amostras
mascaradas, analisado por módulo e consolidado. Diz, para as tabelas que importam: para que servem,
granularidade, chave, filtro de empresa, coluna de data, colunas importantes, junções e armadilhas;
agrupa tudo em temas de negócio com consultas de exemplo. Só estrutura e significado: nenhum dado de
cliente ou empregado. Regerar: scripts/mapa (ver README).
"""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path
from typing import Any

from .catalog import norm

_FILE = Path(__file__).with_name("data") / "mapa.json"
_lock = threading.Lock()
_data: dict[str, Any] | None = None

PESO = {"alta": 8.0, "media": 2.0, "baixa": -4.0}


def data() -> dict[str, Any]:
    global _data
    if _data is not None:
        return _data
    with _lock:
        if _data is None:
            try:
                loaded = json.loads(_FILE.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                loaded = {"tabelas": {}, "temas": [], "consultas": [], "modulos": {}}
            for t in loaded.get("tabelas", {}).values():
                t["_texto"] = norm(" ".join(str(t.get(c) or "") for c in ("assunto", "finalidade", "granularidade")))
                cols_imp = t.get("colunas_importantes")
                if isinstance(cols_imp, dict):
                    t["_cols_norm"] = {
                        k.lower(): (k, str(v or ""), norm(k) + " " + norm(str(v or "")))
                        for k, v in cols_imp.items()
                    }
                else:
                    t["_cols_norm"] = {}
            for tm in loaded.get("temas", []):
                tm["_texto"] = norm(tm.get("tema", "") + " " + tm.get("descricao", ""))
            for c in loaded.get("consultas", []):
                c["_texto"] = norm(c.get("pergunta", "") + " " + c.get("sql", ""))
            _data = loaded
        return _data


def disponivel() -> bool:
    return bool(data().get("tabelas"))


def info(tabela: str) -> dict[str, Any] | None:
    name = tabela.rpartition(".")[2].lower()
    t = data().get("tabelas", {}).get(name)
    return {k: v for k, v in t.items() if not k.startswith("_")} if t else None


def texto_busca(tabela: str) -> str:
    t = data().get("tabelas", {}).get(tabela.lower())
    return t["_texto"] if t else ""


def peso(tabela: str) -> float:
    t = data().get("tabelas", {}).get(tabela.lower())
    return PESO.get(t.get("importancia", ""), 0.0) if t else 0.0


def resumo(tabela: str) -> dict[str, Any]:
    """Campos curtos para resultados de busca."""
    t = data().get("tabelas", {}).get(tabela.lower())
    if not t:
        return {}
    out = {k: t[k] for k in ("assunto", "finalidade", "importancia", "granularidade", "filtro_empresa", "coluna_data")
           if t.get(k)}
    return out


def _score(texto: str, termos: list[str]) -> int:
    return sum(1 for t in termos if re.search(rf"\b{re.escape(t)}", texto))


def assunto(termos: str, limite: int = 4) -> dict[str, Any]:
    """Temas que casam com os termos, com as tabelas principais, junções e consultas de exemplo."""
    from . import acesso
    from .catalog import _terms

    tt = _terms(termos)
    if not tt:
        raise ValueError("Informe ao menos um termo de negócio com 3+ letras (ex.: 'faturamento', 'ferias').")
    d = data()
    temas = []
    for tm in d.get("temas", []):
        s = _score(tm["_texto"], tt) * 3
        s += sum(_score(texto_busca(x), tt) for x in tm.get("tabelas_principais", []))
        if s:
            temas.append((s, tm))
    temas.sort(key=lambda x: -x[0])
    out = []
    for _, tm in temas[: max(1, min(limite, 8))]:
        tabs = []
        for name in tm.get("tabelas_principais", [])[:8]:
            t = info(name)
            if not t or not acesso.permitida(name):
                continue
            tabs.append({k: t[k] for k in ("tabela", "finalidade", "importancia", "granularidade", "chave", "filtro_empresa",
                                           "coluna_data", "colunas_importantes", "relacionamentos", "observacoes")
                         if t.get(k)})
        if not tabs:
            continue
        out.append({"tema": tm["tema"], "modulo": tm.get("modulo"), "descricao": tm.get("descricao"), "tabelas": tabs})
    def liberada(sql: str) -> bool:  # áreas bloqueadas para a IA também somem dos exemplos
        try:
            acesso.checar_sql(sql)
            return True
        except Exception:  # noqa: BLE001
            return False

    consultas = []
    for c in d.get("consultas", []):
        if not liberada(c.get("sql", "")):
            continue
        s = _score(c.get("_texto") or norm(c.get("pergunta", "") + " " + c.get("sql", "")), tt)
        if s:
            consultas.append((s, c))
    consultas.sort(key=lambda x: (-x[0], not x[1].get("verificada")))
    return {"termos": tt, "temas": out,
            "consultas_exemplo": [{k: v for k, v in c.items() if not k.startswith("_")} for _, c in consultas[:5]],
            "dica": "Confirme colunas com descrever_tabela antes de montar o SQL; troque :codi_emp/:data_ini/:data_fim."}


def modulos_texto() -> str:
    """Resumo dos módulos e temas para o guia."""
    d = data()
    if not d.get("modulos"):
        return ""
    lin = ["## Mapa dos módulos (tabelas com dados / total)"]
    for p, m in sorted(d["modulos"].items(), key=lambda x: -x[1].get("com_dados", 0)):
        if not m.get("com_dados"):
            continue
        temas = ", ".join(t["tema"] for t in d.get("temas", []) if t.get("modulo") == p)[:220]
        lin.append(f"- `{p}*` {m.get('nome', '')} ({m.get('com_dados')}/{m.get('total')}): {temas}")
    lin.append("Use `mapa_assunto` com o tema do pedido para ver as tabelas principais, junções e exemplos.")
    return "\n".join(lin)
