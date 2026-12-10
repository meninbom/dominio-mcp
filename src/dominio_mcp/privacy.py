"""Mascaramento de dados pessoais (LGPD) antes de enviar resultados a um modelo de IA.

Regra: o usuário vê tudo na tela, localmente; o que vai para o provedor de IA passa por aqui.
- Colunas com nome sensível (CPF, PIS, RG, salário, nascimento, endereço, telefone, e-mail,
  nome de pessoa física da folha...) têm o valor trocado por "***".
- Valores com formato de CPF ou e-mail são mascarados em qualquer coluna.
- O número de linhas devolvido à IA é limitado (DOMINIO_AI_MAX_ROWS, padrão 50).

Ative no servidor MCP com DOMINIO_AI_MASK=1 (o app de dashboards faz isso sozinho).
Modo "esquema" (DOMINIO_AI_PRIVACY=esquema): a IA não recebe nenhuma linha, só colunas e contagem.
"""

from __future__ import annotations

import os
import re
from typing import Any

MASK = "***"

_SENSITIVE_COL = re.compile(
    r"(^|_)(cpf|pis|pasep|nit|rg|identidade|cart_prof|ctps|cnh|titulo_eleitor|"
    r"salario|sal|remuneracao|data_nascimento|nascimento|dt_nasc|"
    r"endereco|logradouro|complemento|bairro|cep|fone|telefone|celular|email|e_mail|"
    r"nome_mae|nome_pai|mae|pai|conta_corrente|conta_corr|conta_fgts|agencia|pix)($|_)",
    re.IGNORECASE,
)
# nomes de pessoas (folha): a coluna se chama só "nome" em foempregados e afins
_PERSON_NAME_COL = re.compile(r"^(nome|nome_empregado|nome_func|nome_funcionario|nome_dependente)$",
                              re.IGNORECASE)

_CPF_VALUE = re.compile(r"^\s*\d{3}\.?\d{3}\.?\d{3}-?\d{2}\s*$")
_EMAIL_VALUE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
# documento da pessoa/empresa (CNPJ ou CPF no mesmo campo, como cgce_for/cgce_cli)
_DOC_COL = re.compile(r"(^|_)(cgce|cnpj|cpf|cpf_cnpj|documento|insc)", re.IGNORECASE)
# nome ou razão social de cliente/fornecedor: vira dado pessoal quando a linha é de pessoa física
_ANY_NAME_COL = re.compile(r"(^|_)(nome|nomr|razao|fornecedor|cliente|participante|favorecido)", re.IGNORECASE)


def _is_cpf(v: Any) -> bool:
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        v = str(int(v)) if float(v).is_integer() else ""
    if not isinstance(v, str):
        return False
    digits = re.sub(r"\D", "", v)
    return bool(_CPF_VALUE.match(v)) or len(digits) == 11 and len(v.strip()) in (11, 14)


def mode() -> str:
    """'mascarar' (padrão), 'esquema' (nenhuma linha vai para a IA) ou 'livre'."""
    return os.getenv("DOMINIO_AI_PRIVACY", "mascarar").strip().lower()


def max_rows() -> int:
    return int(os.getenv("DOMINIO_AI_MAX_ROWS", "50"))


def sensitive_column(name: str) -> bool:
    return bool(_SENSITIVE_COL.search(name) or _PERSON_NAME_COL.match(name))


def _mask_value(v: Any) -> Any:
    if isinstance(v, str):
        if _CPF_VALUE.match(v):
            return MASK
        if _EMAIL_VALUE.search(v):
            return _EMAIL_VALUE.sub(MASK, v)
    return v


def for_ai(result: dict[str, Any]) -> dict[str, Any]:
    """Versão de um resultado {columns, rows, ...} segura para mandar ao modelo."""
    m = mode()
    columns = list(result.get("columns", []))
    rows = result.get("rows", [])
    if m == "livre":
        return result
    out = {k: v for k, v in result.items() if k != "rows"}
    if m == "esquema":
        out["rows"] = []
        out["aviso_privacidade"] = (
            f"{len(rows)} linha(s) exibidas ao usuário no app; por política de privacidade "
            "os valores não são enviados à IA."
        )
        return out
    masked_idx = [i for i, c in enumerate(columns) if sensitive_column(c)]
    # colunas de documento (cgce_*, cnpj, cpf...) e de nome/razão social (nome_for, razao_cli, nomr_*)
    doc_idx = [i for i, c in enumerate(columns) if _DOC_COL.search(c)]
    name_idx = [i for i, c in enumerate(columns) if _ANY_NAME_COL.search(c)]
    limit = max_rows()
    safe_rows = []
    pf_rows = 0
    for r in rows[:limit]:
        # linha de pessoa física: algum documento (ou valor) com cara de CPF -> o nome é de uma pessoa
        is_pf = any(_is_cpf(r[i]) for i in doc_idx) or any(_is_cpf(v) for v in r)
        r = [_mask_value(v) for v in r]
        for i in masked_idx:
            r[i] = MASK
        if is_pf:
            pf_rows += 1
            for i in name_idx:
                r[i] = MASK
        safe_rows.append(r)
    if pf_rows:
        out["linhas_pessoa_fisica_mascaradas"] = pf_rows
    out["rows"] = safe_rows
    out["row_count"] = len(safe_rows)
    if len(rows) > limit:
        out["truncated"] = True
        out["linhas_exibidas_ao_usuario"] = len(rows)
    if masked_idx:
        out["colunas_mascaradas"] = [columns[i] for i in masked_idx]
    return out


def enabled_in_mcp() -> bool:
    return os.getenv("DOMINIO_AI_MASK", "0") == "1"
