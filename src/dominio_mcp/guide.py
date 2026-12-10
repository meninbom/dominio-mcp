"""Dicas sobre o modelo de dados da Domínio entregues ao LLM.

Os nomes abaixo são os mais usados no banco da Domínio (dono `bethadba`), mas as colunas
podem variar entre versões: o LLM deve SEMPRE confirmar com `descrever_tabela` antes de usar.
"""

GUIA = """
# Guia do banco Domínio (SQL Anywhere 17)

## Regras de SQL (dialeto SQL Anywhere)
- Prefixe tabelas com o dono: `bethadba.geempre`.
- Limitar linhas: `SELECT TOP 100 ...` (não existe LIMIT). Paginação: `SELECT TOP 100 START AT 101 ...`.
- Datas: `'2025-01-31'`, `YEAR(data)`, `MONTH(data)`, `DATEFORMAT(data,'yyyy-mm')`, `DATEADD(month,-1,data)`.
- Texto: `||` concatena; `LIKE` não diferencia maiúsculas por padrão.
- Quase toda tabela tem `codi_emp` (código da empresa): filtre SEMPRE por ela para não misturar empresas.
- Prefira agregar no banco (SUM/COUNT/GROUP BY) em vez de trazer milhares de linhas.
- NUNCA dê a um agregado o mesmo nome de uma coluna usada em outra expressão do SELECT: o SQL Anywhere
  resolve aliases do SELECT, então `SUM(saidas) AS saidas, SUM(saidas + servicos) AS total` vira agregado
  aninhado e dá erro -156 "Invalid expression near 'SUM'". Use nomes distintos na subconsulta (ex.: `vs`, `vv`).

## Fluxo recomendado
1. `listar_empresas` para achar o `codi_emp`.
2. `buscar_tabelas` com 2–4 palavras de negócio do pedido (busca no nome e na DESCRIÇÃO de
   ~5 mil tabelas e ~60 mil colunas). Se não vier o esperado, tente sinônimos (abaixo).
   `listar_tabelas` serve para buscar por prefixo de nome (ex.: 'ct%', 'fo%').
   Quando a dúvida for sobre um **campo/coluna específico** do sistema (ex.: onde fica a chave da NF-e,
   alíquota, CFOP, situação cadastral), use `buscar_colunas` (aceita filtro opcional de `modulo` ou `tabela`)
   e valide a candidata com `descrever_tabela` + consulta rápida em `consultar`.
3. `descrever_tabela` para ver colunas reais (com descrição) antes de escrever o SQL.
4. `consultar` com agregações; `exportar_csv` quando precisar dos dados para dashboard/planilha.

## Vocabulário da Domínio (sinônimos para a busca)
- rubrica / verba da folha -> **evento** (`foeventos` cadastro, `FOLANCAMENTOS_EVENTOS`, `fobasesserv` bases de cálculo)
- faturamento / vendas -> **nota saida**, **servico**; compras -> **nota entrada**
- impostos por nota -> `efimpsai` / `efimpent` / `efimpser`; apuração -> **saldo imposto** (`efsdoimp`)
- itens/produtos da nota -> **produto** (`efmvspro` saídas, `efmvepro` entradas)
- patrimônio -> **bem**, **depreciacao** (tabelas `PM*` e `pabens`)
- honorários / financeiro do escritório -> tabelas `HR*` (**contas a pagar**, **cliente**, **cobranca**)
- tabelas com `linhas_aprox` alto costumam ser as de movimento (as principais para relatórios).

## Prefixos de módulo (convenção da Domínio)
- `ge*`  Geral / cadastro de empresas (ex.: `geempre`)
- `ct*`  Contabilidade (ex.: `ctcontas` plano de contas, `ctlancto` lançamentos)
- `ef*`  Escrita Fiscal (ex.: `efentradas`, `efsaidas`, `efservicos`, `efacumuladores`, `efsdoimp` saldos/apurações de impostos, `effornece`, `efclientes`)
- `fo*`  Folha de Pagamento (ex.: `foempregados`, `fohistempregados`)
- `pa*`  Patrimônio (ex.: `pabens`)

`descrever_tabela` devolve o COMENTÁRIO de cada coluna (ex.: significado dos códigos de status): leia-o.
Tabelas grandes (efsaidas ~170 colunas, foempregados ~400) -> selecione só as colunas necessárias.

## Colunas confirmadas
- `geempre`: `codi_emp`, `nome_emp`, `razao_emp`, `cgce_emp` (CNPJ), `stat_emp` (A ativa / I inativa / C constituição / M sem movimento / B em baixa), `dina_emp` (data inatividade), `dtinicio_emp`, `ramo_emp`.
- `ctcontas`: `codi_emp`, `codi_cta` (código reduzido), `clas_cta` (classificação), `nome_cta`, `tipo_cta` (A analítica / S sintética), `SITUACAO_CTA`, `grdre_cta` (grupo DRE), `EBITDA_CTA`.
- `ctlancto`: `codi_emp`, `nume_lan`, `data_lan`, `vlor_lan`, `cdeb_lan` (conta débito), `ccre_lan` (conta crédito), `codi_his`, `chis_lan` (histórico), `orig_lan` (origem: 1 normal, 5 saídas, 6 entradas, 7 serviços, 13 folha...).
- `efentradas`: `codi_emp`, `codi_ent`, `codi_for` (-> effornece), `codi_acu` (-> efacumuladores), `nume_ent`, `dent_ent` (entrada), `ddoc_ent` (emissão), `vcon_ent` (valor contábil).
- `efsaidas`: `codi_emp`, `codi_sai`, `codi_cli` (-> efclientes), `codi_acu`, `nume_sai`, `dsai_sai` (saída), `ddoc_sai`, `vcon_sai`, `sigl_est`.
- `efservicos`: `codi_emp`, `codi_ser`, `codi_cli`, `nume_ser`, `dser_ser`, `vcon_ser`, `cancelada_ser` (S/N).
- `effornece` / `efclientes`: `codi_emp`, `codi_for`/`codi_cli`, `nome_for`/`nome_cli` (razão), `nomr_*` (nome), `cgce_*` (CNPJ), `sigl_est`, `cida_*`.
- `efacumuladores`: `CODI_EMP`, `CODI_ACU`, `NOME_ACU`, `VIGENCIA_ACU` (pode haver várias vigências por acumulador).
- `foempregados`: `codi_emp`, `i_empregados`, `nome`, `admissao`, `salario`, `categoria`, `i_ccustos`, `i_filiais`.
- Faturamento: some `efsaidas.vcon_sai` + `efservicos.vcon_ser` (sem canceladas), agrupando por `codi_emp` e mês.

## Montando saldo contábil (exemplo)
```sql
SELECT c.clas_cta, c.nome_cta,
       SUM(CASE WHEN l.cdeb_lan = c.codi_cta THEN l.vlor_lan ELSE 0 END) -
       SUM(CASE WHEN l.ccre_lan = c.codi_cta THEN l.vlor_lan ELSE 0 END) AS saldo
FROM bethadba.ctcontas c
JOIN bethadba.ctlancto l ON l.codi_emp = c.codi_emp
                        AND (l.cdeb_lan = c.codi_cta OR l.ccre_lan = c.codi_cta)
WHERE c.codi_emp = 1 AND l.data_lan BETWEEN '2025-01-01' AND '2025-12-31'
GROUP BY c.clas_cta, c.nome_cta
ORDER BY c.clas_cta
```
"""
