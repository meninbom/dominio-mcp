"""Busca de tabelas por nome e descrição (tabelas e colunas) no catálogo da Domínio.

O catálogo (≈5 mil tabelas, ≈60 mil colunas com descrição) é lido uma vez e mantido em memória;
a busca é feita em Python para ignorar acentos e maiúsculas ("saida" encontra "Saída").
"""

from __future__ import annotations

import math
import os
import re
import threading
import time
import unicodedata
from dataclasses import dataclass, field

from . import db

CACHE_TTL = int(os.getenv("DOMINIO_CATALOG_TTL", "3600"))
OWNER = os.getenv("DOMINIO_CATALOG_OWNER", "bethadba")

_STOP = {
    "de", "da", "do", "das", "dos", "por", "para", "com", "sem", "em", "no", "na", "nos", "nas",
    "um", "uma", "os", "as", "ao", "aos", "que", "qual", "quais", "e", "o", "a", "ou", "pelo",
    "pela", "mes", "ano", "valor", "valores", "total", "dados", "tabela", "tabelas", "codigo",
}


def norm(text: str | None) -> str:
    if not text:
        return ""
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c))
    return text.lower()


def _terms(query: str) -> list[str]:
    out: list[str] = []
    for raw in re.split(r"[^\w]+", norm(query)):
        if len(raw) < 3 or raw in _STOP:
            continue
        # radical simples: "rubricas" -> "rubrica", "impostos" -> "imposto", "notas" -> "nota"
        t = raw[:-1] if len(raw) > 4 and raw.endswith("s") else raw
        if t not in out:
            out.append(t)
    return out


@dataclass
class _Table:
    name: str
    remark: str
    rows: int
    name_n: str = ""
    remark_n: str = ""
    cols: list[tuple[str, str, str]] = field(default_factory=list)  # (nome, desc, texto_norm)


_lock = threading.Lock()
_cache: dict[str, _Table] = {}
_loaded_at = 0.0


def _load() -> dict[str, _Table]:
    global _cache, _loaded_at
    with _lock:
        if _cache and time.time() - _loaded_at < CACHE_TTL:
            return _cache
        tables: dict[str, _Table] = {}
        r = db.run_select(
            "SELECT t.table_name, r.remarks, t.count FROM SYS.SYSTAB t "
            "JOIN SYS.SYSUSER u ON u.user_id = t.creator "
            "LEFT JOIN SYS.SYSREMARK r ON r.object_id = t.object_id "
            "WHERE u.user_name = ?",
            [OWNER], 50_000, check=False,
        )
        for name, remark, rows in r["rows"]:
            tables[name.lower()] = _Table(name, remark or "", int(rows or 0),
                                          norm(name), norm(remark))
        r = db.run_select(
            "SELECT tname, cname, remarks FROM SYS.SYSCOLUMNS WHERE creator = ? ORDER BY tname, colno",
            [OWNER], 500_000, check=False,
        )
        for tname, cname, remark in r["rows"]:
            t = tables.get(tname.lower())
            if t is not None:
                t.cols.append((cname, remark or "", norm(cname) + " " + norm(remark)))
        _cache, _loaded_at = tables, time.time()
        return _cache


def table_remark(name: str) -> str:
    t = _load().get(name.lower())
    return t.remark if t else ""


def search(query: str, limit: int = 15, incluir_vazias: bool = False) -> dict:
    terms = _terms(query)
    if not terms:
        raise ValueError("Informe ao menos um termo com 3+ letras (ex.: 'rubrica folha').")
    results = []
    for t in _load().values():
        if not incluir_vazias and t.rows == 0:
            continue
        score = 0.0
        hit_terms: set[str] = set()
        hit_cols: dict[str, str] = {}
        for term in terms:
            s = 0.0
            if term in t.name_n:
                s += 5
            if term in t.remark_n:
                s += 6 if re.search(rf"\b{re.escape(term)}", t.remark_n) else 3
            # termo no nome/descrição da tabela pesa muito mais que termo achado só em colunas
            score += 10 if s else 0
            n_cols = 0
            for cname, cdesc, ctext in t.cols:
                if term in ctext:
                    n_cols += 1
                    if len(hit_cols) < 6:
                        hit_cols[cname] = cdesc
            s += min(n_cols, 6) * 0.5
            if s:
                hit_terms.add(term)
                score += s
        if not hit_terms:
            continue
        # prioriza tabelas que casam mais termos, depois pontuação e volume de dados
        score += len(hit_terms) * 4 + math.log10(t.rows + 1) * 1.5
        # tabelas "parâmetro/configuração" com centenas de colunas casam qualquer coisa
        if len(t.cols) > 120:
            score -= 4
        # tabelas auxiliares/temporárias costumam ser ruído
        if re.search(r"(_temp|_tmp|_bkp|_backup|_log|websocket)", t.name_n):
            score -= 8
        results.append((score, t, hit_terms, hit_cols))
    results.sort(key=lambda x: -x[0])
    out = [
        {
            "tabela": f"{OWNER}.{t.name}",
            "descricao": t.remark,
            "linhas_aprox": t.rows,
            "termos_encontrados": sorted(ht),
            "colunas_relevantes": [f"{c}: {d}" if d else c for c, d in hc.items()],
        }
        for _, t, ht, hc in results[: max(1, min(limit, 50))]
    ]
    return {"termos": terms, "total_encontradas": len(results), "resultados": out}
