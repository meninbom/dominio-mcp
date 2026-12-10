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
_COL_STOP = {
    "de", "da", "do", "das", "dos", "por", "para", "com", "sem", "em", "no", "na", "nos", "nas",
    "um", "uma", "uns", "umas", "os", "as", "ao", "aos", "que", "qual", "quais", "onde", "fica",
    "esta", "estao", "campo", "campos", "coluna", "colunas", "tabela", "tabelas", "sistema",
    "dominio", "tela", "e", "o", "a", "ou", "pelo", "pela", "pelos", "pelas", "se", "so", "ja",
    "me", "te", "eu", "tu", "eh", "ser", "ter", "foi", "sao", "sobre", "qual", "como", "usar",
}
_KEEP_S = {"icms", "inss", "fgts", "cofins", "status", "simples", "ccustos", "pais", "mes", "cest", "csosn", "nbs", "pis", "iss"}
_MODULO_ALIASES: dict[str, tuple[str, ...]] = {
    "fiscal": ("ef",),
    "escrita": ("ef",),
    "escrita fiscal": ("ef",),
    "notas": ("ef",),
    "tributario": ("ef",),
    "folha": ("fo",),
    "folha de pagamento": ("fo",),
    "dp": ("fo",),
    "rh": ("fo",),
    "pessoal": ("fo",),
    "departamento pessoal": ("fo",),
    "trabalhista": ("fo",),
    "contabil": ("ct",),
    "contabilidade": ("ct",),
    "geral": ("ge",),
    "cadastro": ("ge",),
    "cadastros": ("ge",),
    "empresas": ("ge",),
    "honorarios": ("hr", "hn"),
    "honorario": ("hr", "hn"),
    "cobranca": ("hr", "hn"),
    "lalur": ("lr",),
    "patrimonio": ("pm", "pa"),
    "imobilizado": ("pm", "pa"),
    "ponto": ("po",),
    "ponto eletronico": ("po",),
    "auditoria": ("au",),
    "processos": ("pc",),
    "usuarios": ("us",),
}
_NOISE_RE = re.compile(r"(_temp|_tmp|_bkp|_backup|_log|websocket)")
_CONFIG_RE = re.compile(r"(parmto|parametro|configuracao)")


def conserta(s: str | None) -> str:
    """Descrições do banco com acento em dupla codificação ("ExceÃ§Ã£o" -> "Exceção")."""
    if not s or not any(c in s for c in "ÃÂ"):
        return s or ""
    try:
        return s.encode("cp1252").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return s


def norm(text: str | None) -> str:
    if not text:
        return ""
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c))
    return text.lower()


def _stem_pt(word: str) -> str:
    if word in _KEEP_S or len(word) <= 4:
        return word
    if word.endswith("oes") and len(word) > 5:
        return word[:-3] + "ao"
    if word.endswith("res") and len(word) > 5:
        return word[:-2]
    if word.endswith("ais") and len(word) > 5:
        return word[:-2] + "l"
    if word.endswith("s") and not word.endswith(("ss", "ms", "ns", "ts", "us", "is")):
        return word[:-1]
    return word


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


def _column_terms(query: str) -> list[str]:
    """Tokenização orientada a campos/colunas: preserva siglas (uf, ir, st, cfop, ncm),
    palavras de campo (valor, data, codigo, aliquota) e nomes com underscore (codi_nat)."""
    out: list[str] = []
    for raw in re.split(r"[^\w]+", norm(query)):
        if len(raw) < 2 or raw in _COL_STOP:
            continue
        t = _stem_pt(raw)
        if t not in out:
            out.append(t)
        if "_" in raw:
            for part in raw.split("_"):
                if len(part) >= 2 and part not in _COL_STOP:
                    pt = _stem_pt(part)
                    if pt not in out:
                        out.append(pt)
    return out


def resolve_modulo(modulo: str) -> tuple[str, ...]:
    """Converte nome ou prefixo de módulo (ex.: 'fiscal', 'ef', 'folha') nos prefixos de tabela."""
    m = norm(modulo).strip()
    if not m:
        return ()
    if m in _MODULO_ALIASES:
        return _MODULO_ALIASES[m]
    clean = re.sub(r"[^a-z0-9]", "", m)
    if clean in _MODULO_ALIASES:
        return _MODULO_ALIASES[clean]
    if 2 <= len(clean) <= 4:
        return (clean,)
    # tentativa parcial por nome de módulo
    for alias, prefs in _MODULO_ALIASES.items():
        if alias in m or m in alias:
            return prefs
    return ()


def _fmt_type(coltype: str, length: int) -> str:
    ct = (coltype or "").strip().lower()
    if length and ct in ("char", "varchar", "nchar", "nvarchar", "numeric", "decimal"):
        return f"{ct}({length})"
    return ct


@dataclass
class _Table:
    name: str
    remark: str
    rows: int
    name_n: str = ""
    remark_n: str = ""
    # (nome, tipo, tamanho, pk, desc, nome_norm, desc_norm)
    cols: list[tuple[str, str, int, bool, str, str, str]] = field(default_factory=list)


_lock = threading.Lock()
_cache: dict[str, _Table] = {}
_loaded_at = 0.0


def reset() -> None:
    """Descarta o catálogo em memória (ex.: ao trocar a conexão do banco)."""
    global _cache, _loaded_at
    with _lock:
        _cache = {}
        _loaded_at = 0.0


def _load() -> dict[str, _Table]:
    global _cache, _loaded_at
    if _cache and time.time() - _loaded_at < CACHE_TTL:
        return _cache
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
            remark = conserta(remark)
            tables[name.lower()] = _Table(name, remark, int(rows or 0), norm(name), norm(remark))
        r = db.run_select(
            "SELECT tname, cname, coltype, length, in_primary_key, remarks "
            "FROM SYS.SYSCOLUMNS WHERE creator = ? ORDER BY tname, colno",
            [OWNER], 500_000, check=False, hard_limit=500_000,
        )
        for tname, cname, coltype, length, in_pk, remark in r["rows"]:
            t = tables.get(tname.lower())
            if t is not None:
                remark = conserta(remark)
                t.cols.append((
                    cname,
                    str(coltype or "").strip(),
                    int(length or 0),
                    str(in_pk or "").upper() == "Y",
                    remark,
                    norm(cname),
                    norm(remark),
                ))
        _cache, _loaded_at = tables, time.time()
        return _cache


def table_remark(name: str) -> str:
    t = _load().get(name.lower())
    return t.remark if t else ""


def search(query: str, limit: int = 15, incluir_vazias: bool = False) -> dict:
    terms = _terms(query)
    if not terms:
        raise ValueError("Informe ao menos um termo com 3+ letras (ex.: 'rubrica folha').")
    from . import mapa

    mapa_tabs = mapa.data().get("tabelas", {})
    peso_map = mapa.PESO
    term_res = [(term, re.compile(rf"\b{re.escape(term)}")) for term in terms]

    results = []
    for t in _load().values():
        if not incluir_vazias and t.rows == 0:
            continue
        score = 0.0
        hit_terms: set[str] = set()
        hit_cols: dict[str, str] = {}
        mt = mapa_tabs.get(t.name_n)
        curado = mt["_texto"] if mt else ""
        for term, term_re in term_res:
            s = 0.0
            if term in t.name_n:
                s += 5
            if term in t.remark_n:
                s += 6 if term_re.search(t.remark_n) else 3
            if curado and term in curado and term_re.search(curado):
                s += 5
            # termo no nome/descrição da tabela pesa muito mais que termo achado só em colunas
            score += 10 if s else 0
            n_cols = 0
            for cname, _ct, _cl, _pk, cdesc, cname_n, cdesc_n in t.cols:
                if term in cname_n or term in cdesc_n:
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
        # importância vinda do mapa curado (tabelas centrais primeiro; logs e controles por último)
        if mt:
            score += peso_map.get(mt.get("importancia", ""), 0.0)
        # tabelas "parâmetro/configuração" com centenas de colunas casam qualquer coisa
        if len(t.cols) > 120:
            score -= 4
        # tabelas auxiliares/temporárias costumam ser ruído
        if _NOISE_RE.search(t.name_n):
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
            **mapa.resumo(t.name),
        }
        for _, t, ht, hc in results[: max(1, min(limit, 50))]
    ]
    return {"termos": terms, "total_encontradas": len(results), "resultados": out}


def search_columns(
    query: str,
    modulo: str = "",
    tabela: str = "",
    limit: int = 25,
    incluir_vazias: bool = False,
) -> dict:
    """Busca colunas/campos específicos em todas as tabelas do catálogo (ou no mapa curado se
    o banco estiver offline), cruzando nome técnico da coluna, comentário do banco, colunas
    curadas do mapa e contexto da tabela (nome, descrição, assunto e finalidade)."""
    terms = _column_terms(query)
    if not terms:
        raise ValueError("Informe ao menos um termo para buscar a coluna (ex.: 'chave nfe', 'aliquota icms', 'cfop').")

    from . import mapa

    mapa_tabs = mapa.data().get("tabelas", {})
    peso_map = mapa.PESO
    mod_prefs = resolve_modulo(modulo)
    tab_filter = norm(tabela.rpartition(".")[2] if "." in tabela else tabela).strip()
    exact_q = re.sub(r"\s+", "_", norm(query).strip())
    want_config = any(t in ("parametro", "parmto", "configuracao", "config") for t in terms)
    term_res = [(term, re.compile(rf"\b{re.escape(term)}")) for term in terms]

    fonte = "catalogo_banco"
    aviso = ""
    try:
        tables = _load().values()
    except Exception:  # noqa: BLE001 - fallback offline pelo mapa curado
        tables = []
        fonte = "mapa_curado_offline"
        aviso = "Banco indisponível; busca feita apenas nas colunas principais do mapa curado."

    candidates: list[tuple[float, str, dict]] = []

    def _table_matches_filters(tname_n: str, rows: int) -> bool:
        if not incluir_vazias and not tab_filter and rows == 0:
            return False
        if mod_prefs and not tname_n.startswith(mod_prefs):
            return False
        if tab_filter and tab_filter not in tname_n:
            return False
        return True

    def _table_context(tname_n: str, remark_n: str, mt: dict | None) -> tuple[float, set[str]]:
        ctx_score = 0.0
        ctx_hits: set[str] = set()
        curado = mt.get("_texto", "") if mt else ""
        for term, term_re in term_res:
            ts = 0.0
            if term in tname_n:
                ts += 4.5
            if remark_n and term in remark_n:
                ts += 5.0 if term_re.search(remark_n) else 2.5
            if curado and term in curado:
                ts += 4.5 if term_re.search(curado) else 2.0
            if ts:
                ctx_hits.add(term)
                ctx_score += ts
        return min(ctx_score, 14.0), ctx_hits

    if fonte == "catalogo_banco":
        for t in tables:
            if not _table_matches_filters(t.name_n, t.rows):
                continue
            mt = mapa_tabs.get(t.name_n)
            mcols = mt.get("_cols_norm", {}) if mt else {}
            ctx_score, ctx_hits = _table_context(t.name_n, t.remark_n, mt)

            t_base = math.log10(t.rows + 1) * 1.3
            if mt:
                t_base += peso_map.get(mt.get("importancia", ""), 0.0)
            if _NOISE_RE.search(t.name_n):
                t_base -= 9.0
            if not want_config and _CONFIG_RE.search(t.name_n):
                t_base -= 3.0
            if tab_filter and t.name_n == tab_filter:
                t_base += 8.0

            for cname, ctype, clen, is_pk, cdesc, cname_n, cdesc_n in t.cols:
                mcol = mcols.get(cname_n)
                mcol_desc = mcol[1] if mcol else ""
                mcol_text = mcol[2] if mcol else ""

                col_score = 0.0
                col_hits: set[str] = set()
                cname_parts = set(cname_n.split("_"))

                if exact_q and exact_q == cname_n:
                    col_score += 22.0

                for term, term_re in term_res:
                    s = 0.0
                    if term == cname_n:
                        s += 16.0
                    elif term in cname_parts:
                        s += 10.0
                    elif term in cname_n:
                        s += 6.5
                    desc_s = 0.0
                    if cdesc_n and term in cdesc_n:
                        desc_s = max(desc_s, 9.0 if term_re.search(cdesc_n) else 4.5)
                    if mcol_text and term in mcol_text:
                        desc_s = max(desc_s, 10.5 if term_re.search(mcol_text) else 5.5)
                    s += desc_s
                    if s:
                        col_hits.add(term)
                        col_score += s

                # a coluna em si precisa casar pelo menos um termo (nome, descrição ou mapa)
                if not col_hits:
                    continue

                all_hits = col_hits | ctx_hits
                score = col_score + t_base + ctx_score
                score += len(col_hits) * 6.0 + len(all_hits) * 6.0
                if len(terms) > 1 and len(all_hits) == len(terms):
                    score += 12.0
                if mcol:
                    score += 3.5
                if is_pk and any(k in terms for k in ("chave", "codigo", "id", "codi")):
                    score += 2.0
                if "sem uso" in cdesc_n or "nao utilizar" in cdesc_n or "obsolet" in cdesc_n:
                    score -= 4.0

                item: dict = {
                    "tabela": f"{OWNER}.{t.name}",
                    "coluna": cname,
                    "tipo": _fmt_type(ctype, clen),
                    "pk": is_pk,
                    "descricao_coluna": cdesc,
                    "linhas_aprox": t.rows,
                    "termos_encontrados": sorted(all_hits),
                }
                if mcol_desc:
                    item["descricao_mapa"] = mcol_desc
                if t.remark:
                    item["tabela_descricao"] = t.remark
                if mt:
                    for src_k, dst_k in (
                        ("assunto", "tabela_assunto"),
                        ("finalidade", "tabela_finalidade"),
                        ("importancia", "tabela_importancia"),
                        ("chave", "tabela_chave"),
                        ("filtro_empresa", "filtro_empresa"),
                    ):
                        if mt.get(src_k):
                            item[dst_k] = mt[src_k]
                candidates.append((score, t.name_n, item))
    else:
        for tname_n, mt in mapa_tabs.items():
            rows = int(mt.get("linhas") or 0)
            if not _table_matches_filters(tname_n, rows):
                continue
            remark = str(mt.get("descricao_oficial") or "")
            ctx_score, ctx_hits = _table_context(tname_n, norm(remark), mt)
            t_base = math.log10(rows + 1) * 1.3 + peso_map.get(mt.get("importancia", ""), 0.0)
            if _NOISE_RE.search(tname_n):
                t_base -= 9.0
            if not want_config and _CONFIG_RE.search(tname_n):
                t_base -= 3.0
            if tab_filter and tname_n == tab_filter:
                t_base += 8.0

            for cname_n, (cname, mcol_desc, mcol_text) in mt.get("_cols_norm", {}).items():
                col_score = 0.0
                col_hits: set[str] = set()
                cname_parts = set(cname_n.split("_"))
                if exact_q and exact_q == cname_n:
                    col_score += 22.0
                for term, term_re in term_res:
                    s = 0.0
                    if term == cname_n:
                        s += 16.0
                    elif term in cname_parts:
                        s += 10.0
                    elif term in cname_n:
                        s += 6.5
                    if mcol_text and term in mcol_text:
                        s += 11.0 if term_re.search(mcol_text) else 5.5
                    if s:
                        col_hits.add(term)
                        col_score += s
                if not col_hits:
                    continue
                all_hits = col_hits | ctx_hits
                score = col_score + t_base + ctx_score + len(col_hits) * 6.0 + len(all_hits) * 4.5
                if len(terms) > 1 and len(all_hits) == len(terms):
                    score += 8.0
                item = {
                    "tabela": f"{OWNER}.{mt.get('tabela', tname_n)}",
                    "coluna": cname,
                    "descricao_mapa": mcol_desc,
                    "linhas_aprox": rows,
                    "termos_encontrados": sorted(all_hits),
                }
                if remark:
                    item["tabela_descricao"] = remark
                for src_k, dst_k in (
                    ("assunto", "tabela_assunto"),
                    ("finalidade", "tabela_finalidade"),
                    ("importancia", "tabela_importancia"),
                    ("chave", "tabela_chave"),
                    ("filtro_empresa", "filtro_empresa"),
                ):
                    if mt.get(src_k):
                        item[dst_k] = mt[src_k]
                candidates.append((score, tname_n, item))

    candidates.sort(key=lambda x: -x[0])
    max_items = max(1, min(limit, 50))
    per_table_cap = max_items if tab_filter else 4
    seen_per_table: dict[str, int] = {}
    out: list[dict] = []
    for _, tname_n, item in candidates:
        if seen_per_table.get(tname_n, 0) >= per_table_cap:
            continue
        seen_per_table[tname_n] = seen_per_table.get(tname_n, 0) + 1
        out.append(item)
        if len(out) >= max_items:
            break

    res: dict = {
        "termos": terms,
        "fonte": fonte,
        "total_encontradas": len(candidates),
        "resultados": out,
        "dica": (
            "Valide as melhores candidatas com `descrever_tabela` (para ver comentários/chaves) "
            "e com uma consulta rápida via `consultar` (ex.: taxa de preenchimento, TOP 5 DISTINCT "
            "ou busca por valor de exemplo) antes de confirmar qual tabela.coluna corresponde ao campo."
        ),
    }
    if mod_prefs:
        res["modulo_filtro"] = list(mod_prefs)
    if tab_filter:
        res["tabela_filtro"] = tab_filter
    if aviso:
        res["aviso"] = aviso
    return res

