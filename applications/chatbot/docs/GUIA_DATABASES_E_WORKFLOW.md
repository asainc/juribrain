# Guia operacional — bases analíticas, filtros e workflow de GCPJs

**Revisão:** 17/12/2026. Responsável pela homologação: equipe técnica a definir.

## 1. Visão geral e pré-requisitos

A rota principal `/chatbot` tem três modos de resposta (Automático, Base de dados SQL, Assistente corporativo). No modo SQL, `text_generator` recebe apenas a pergunta e os metadados aprovados, gera uma instrução SQLite e o backend executa a consulta real em conexão de leitura. A Bridge Q&A (`agente_informacional`) é independente e executa os prompts por GCPJ. Nenhuma linha da base SQL é reenviada ao modelo automaticamente. A nova ferramenta de lote não depende do banco analítico.

Use Python 3.12, as versões do lock corporativo e o `.env` central. Para importar Parquet, instale `python -m pip install -r applications/chatbot/requirements-analytics.txt` no ambiente virtual homologado. O PyArrow é necessário só para a importação. Para SQL, configure `BRADESCO_TEXT_MODEL`; para lotes, `BRADESCO_QA_WORKFLOW_CODE`, autenticação e rede da Bridge no `.env` central. Não grave credenciais nos arquivos JSON nem exporte dados de produção para desenvolvimento.

## 2. Adicionar um novo database / conjunto de tabelas

O desenho atual utiliza **um SQLite analítico consolidado**, com uma tabela por Parquet cadastrado. Isso permite cruzar diferentes conjuntos de dados com `JOIN`, sem `ATTACH` de bancos arbitrários, conexão a outros sistemas ou alteração do backend para cada nova tabela. Se a origem for outro banco, exporte antes os conjuntos autorizados em Parquet. Uma base alternativa pode substituir o snapshot do catálogo ativo; múltiplos catálogos ativos e conexão direta a databases externos não fazem parte deste incremento.

1. Preserve o catálogo e o SQLite atual em backup protegido. Defina a finalidade, atualização, granularidade, chaves, colunas aprovadas, domínios, unidades e regras de cada nova tabela com o negócio e responsáveis de dados.
2. Gere Parquet com os tipos exatos, em ambiente autorizado. Identificadores GCPJ e CNJ são texto (preserve zeros e pontuação conforme o padrão aprovado). Use nomes SQL minúsculos, sem espaços ou acentos: `gcpj`, `tipo_pessoa` etc.
3. Coloque os arquivos em `applications/chatbot/data/` (ignorados pelo Git); o caminho é relativo a `applications/chatbot/`, não à raiz. O destino recomendado é `.runtime/analytics.sqlite3`. Não grave dados reais na pasta `examples`.
4. Abra `applications/chatbot/config/analytics_catalog.json`, incremente `version`, mantenha as tabelas que deseja cruzar e acrescente as novas entradas em `tables`. `synthetic` deve representar a natureza real do snapshot; não altere apenas para contornar a restrição de ambiente.
5. Cadastre `join_relationships`, `business_rules`, `filter_scenarios` e índices; veja os exemplos abaixo. Se usar a ferramenta de lista SQL, ajuste também `config/process_scope.json` com cada tabela autorizada e sua coluna TEXT de identificador. Tabelas não mapeadas não entram na lista restrita; o lote de workflow não usa esse mapeamento.
6. Da raiz execute:

```bash
python -m applications.chatbot.scripts.build_analytics_database
```

7. Leia o manifesto exibido (contagem de linhas e SHA-256 por origem). Em falha, corrija o arquivo/catálogo e rode novamente. O SQLite antigo não é substituído enquanto houver falha. Se tiver editado o catálogo, a base anterior ficará incompatível com ele até rebuild ou restauração do catálogo anterior. Em Windows, feche programas que mantenham o destino SQLite aberto.
8. Reinicie se houver mudança de `.env`; na tela selecione SQL, clique **Verificar novamente** e execute consultas de homologação. Valide contagens, amostras anonimizadas e totais contra fonte independente. Registre versão do catálogo, data, responsável e evidências. O catálogo é carregado a cada pergunta e alterações de metadados (inclusive regras/índices) requerem rebuild.

### 2.1 Contrato de colunas

| Tipo do catálogo | Origem Parquet | Observação |
|---|---|---|
| `TEXT` | string ou large_string | Identificadores, códigos e descrições; até 10.000 caracteres. |
| `INTEGER` | inteiro | 64 bits com sinal; não use string, float ou booleano. |
| `REAL` | float ou inteiro | Valores finitos; precisão binária. Para dinheiro prefira centavos inteiros. |
| `DATE` | date ou string | Data ISO `YYYY-MM-DD`, não timestamp; normalize explicitamente a origem. |

`nullable` é false por padrão, mesmo que o schema Parquet permita nulos; o build valida valores reais. `allowed_values` é opcional e diferencia maiúsculas/minúsculas; valores nulos só são aceitos com `nullable: true`. Chaves primárias não aceitam nulos; repetição da combinação é erro. Colunas extras não declaradas são ignoradas. Não altere tipos, nulos ou domínios só para silenciar falhas; valide a decisão com o responsável. Os limites de execução são `max_rows` (1–500, padrão 100), `timeout_seconds` (até 30, padrão 5), 30 tabelas e 100 colunas por tabela.

### 2.2 Exemplo completo de configuração

O arquivo `examples/analytics_multitable_catalog.json` é um exemplo **fictício**, com duas tabelas (`processos`, `eventos`), cardinalidade 1:N, índices, domínios e cenários para pessoa física/jurídica e carteira ativa. Para testá-lo localmente sem dados reais:

```bash
python -m applications.chatbot.scripts.generate_multitable_demo
```

O script gera os dois Parquets em `examples/`; não altera o catálogo ativo. Faça backup de `config/analytics_catalog.json`, copie o conteúdo do catálogo de exemplo para ele, rode o build e teste. Depois restaure o catálogo anterior. O exemplo cria um destino separado do demo original. Não use esses arquivos em ambiente publicado.

Para incluir uma tabela nova em um catálogo existente, acrescente em `tables` um objeto como:

```json
{
  "name": "eventos",
  "parquet": "data/eventos.parquet",
  "description": "Eventos processuais, com valor em centavos de real.",
  "grain": "Uma linha por evento, podendo haver vários por GCPJ.",
  "primary_key": ["evento_id"],
  "indexes": [["gcpj"], ["gcpj", "data_evento"]],
  "columns": [
    {"name":"evento_id","type":"TEXT","description":"Identificador único do evento"},
    {"name":"gcpj","type":"TEXT","description":"Chave de processo, formato idêntico à tabela processos"},
    {"name":"data_evento","type":"DATE","description":"Data ISO do evento"},
    {"name":"valor_centavos","type":"INTEGER","description":"Valor do evento em centavos","nullable":true}
  ]
}
```

## 3. Diagnóstico do build

Falhas administrativas são impressas em JSON no stderr e retornam código 1. Exemplo ilustrativo, sem dados reais:

```json
{
  "status": "falha",
  "codigo": "NULL_NOT_ALLOWED",
  "coluna": "tipo_pessoa",
  "esperado": "não nulo",
  "encontrado": "NoneType",
  "linha_dados": 17,
  "arquivo": "data/processos.parquet",
  "tabela": "processos",
  "correcao": "Trate os nulos na origem ou aprove nullable=true no catálogo.",
  "orientacao": "A publicação não foi concluída; a base anterior não foi substituída."
}
```

A linha é a posição física dos dados lidos (começa em 1), não número de planilha ou identificador. O build interrompe na primeira falha; corrija e repita. Não são exibidos valores de registros nem mensagens externas brutas. Erros do schema, anteriores à leitura de linhas, não possuem número de linha.

| Código | Significado e ação |
|---|---|
| `CATALOG_INVALID` | JSON ou contrato inválido. Use `campos.local` e `campos.tipo` para localizar a definição. |
| `FILE_NOT_FOUND`, `FILE_PERMISSION`, `IO_ERROR` | Confira caminho relativo, permissões e destino. |
| `DEPENDENCY_MISSING`, `PARQUET_READ_ERROR` | Instale PyArrow homologado ou regenere o Parquet íntegro. |
| `MISSING_OR_DUPLICATE_COLUMNS`, `MISSING_COLUMN` | Corrija nomes ausentes/duplicados na origem ou no catálogo aprovado. |
| `PARQUET_TYPE_MISMATCH` | Schema Parquet incompatível; veja tipo esperado/encontrado e faça conversão explícita. |
| `INVALID_TYPE`, `INVALID_TYPE_OR_RANGE`, `INVALID_DATE` | Tipo, intervalo, número não finito ou data inválida; corrija ETL. |
| `NULL_NOT_ALLOWED` | Trate os nulos ou aprove `nullable: true`. |
| `VALUE_NOT_ALLOWED` | Padronize código de negócio ou revise `allowed_values`. |
| `PRIMARY_KEY_DUPLICATE` | Revise unicidade e granularidade; não elimine duplicados sem justificativa. |
| `TEXT_TOO_LONG` | Revise tamanho e finalidade da coluna. |
| `SOURCE_CHANGED` | Imobilize o arquivo durante a importação. |
| `SQLITE_BUILD_ERROR`, `BUILD_ERROR` | Confira esquema, índices, espaço e permissões; acione suporte se persistir. |

## 4. Joins, métricas e consultas complexas

Cadastre a chave de cada relação no nível superior do catálogo. Chaves compostas usam arrays na mesma ordem. O catálogo valida nomes, quantidade e tipos das colunas, mas a cardinalidade e a integridade referencial devem ser confirmadas na origem; não são impostas como FOREIGN KEY pelo importador. O índice acelera pesquisas e JOINs, mas não garante unicidade.

```json
"join_relationships": [
  {
    "left_table": "processos", "left_columns": ["gcpj"],
    "right_table": "eventos", "right_columns": ["gcpj"],
    "cardinality": "1:N",
    "description": "Uma linha de processo pode ter vários eventos. Agregar eventos por gcpj antes de combinar valores de processo."
  }
]
```

As cardinalidades aceitas são `1:1`, `1:N`, `N:1`, `N:N`. Use `description` para explicar LEFT/INNER JOIN, chaves faltantes e vigência. `relationships` (texto livre) continua suportado. Em `business_rules`, descreva medidas e população, por exemplo: contar GCPJs distintos; não somar valor da causa repetido por evento; separar provisão de valor da causa; definir denominador do percentual e unidade monetária. Documente datas de referência, regras de status e nulos. A IA não deve inventar métricas ou relações que faltam no catálogo.

Pergunta de exemplo: “Quantos processos de pessoa física ativos tiveram eventos em 2026 e qual o total dos eventos em reais, por UF?” SQL de referência (não é previsão de resposta do modelo):

```sql
WITH eventos_2026 AS (
  SELECT gcpj, SUM(valor_centavos) AS total_centavos
  FROM eventos
  WHERE data_evento >= '2026-01-01' AND data_evento < '2027-01-01'
  GROUP BY gcpj
)
SELECT p.uf, COUNT(DISTINCT p.gcpj) AS processos,
       SUM(e.total_centavos)/100.0 AS valor_eventos_reais
FROM processos p JOIN eventos_2026 e ON p.gcpj=e.gcpj
WHERE p.tipo_pessoa='F' AND p.status='Ativo'
GROUP BY p.uf ORDER BY p.uf;
```

Outras consultas: rankings com `RANK()`, comparação entre períodos com CTEs, percentual com `NULLIF`, análise por produto/UF, filtros múltiplos, existência com `EXISTS`, subconsultas e agregações condicionais. Use `LEFT JOIN` para incluir processos sem eventos quando o objetivo exigir. Compare métricas antes/depois do JOIN; em 1:N ou N:N, verifique duplicação, linhas órfãs e denominador. O executor mantém autorização de tabelas/colunas e funções; `ATTACH`, DDL/DML, CTE recursiva e funções externas permanecem bloqueados. Não há garantia de responder qualquer pergunta arbitrária: só dados, funções e relações cadastrados, e o modelo pode gerar SQL correto sintaticamente, mas semanticamente inadequado. Cada pergunta é independente; explicite o contexto para uma continuação. Homologue perguntas representativas com SQL esperado e resultado calculado independentemente.

## 5. Configurar filtros de negócio por cenário

No nível superior de `analytics_catalog.json`, adicione `filter_scenarios`. Use uma regra por condição e dê nomes inequívocos. Exemplo:

```json
"filter_scenarios": [
  {"name":"pessoa_fisica","table":"processos","column":"tipo_pessoa","operator":"=","values":["F"],"terms":["pessoa física","pessoas físicas","PF"],"description":"Aplicar ao numerador/população de PF. Não restringir o denominador de um percentual sobre todos os processos."},
  {"name":"pessoa_juridica","table":"processos","column":"tipo_pessoa","operator":"=","values":["J"],"terms":["pessoa jurídica","pessoas jurídicas","PJ"],"description":"Aplicar quando a população solicitada for PJ."},
  {"name":"carteira_ativa","table":"processos","column":"status","operator":"=","values":["Ativo"],"terms":["ativos","carteira ativa"],"description":"Aplicar somente quando solicitado ou definido por regra de negócio aprovada."}
]
```

- `terms` são sinônimos, reconhecidos sem distinção de acento e maiúsculas/minúsculas; o reconhecimento é textual, não uma decisão sobre a população. `description` instrui o modelo quanto ao contexto, negações, exceções e denominadores. Todos os cenários são enviados como metadados; os identificados são destacados.
- Operadores: `=`, `!=`, `>`, `>=`, `<`, `<=` (um valor), `IN` e `NOT IN` (um ou mais), `IS NULL` e `IS NOT NULL` (lista vazia). Os valores devem respeitar tipo e domínio da coluna. Para filtros de período variável, descreva a coluna e regra em `business_rules`; a data será determinada pela pergunta. Para combinações de cenários, descreva AND/OR e exceções explicitamente.
- Não use filtros semânticos como autorização. Eles orientam a IA, não são inseridos obrigatoriamente no SQL nem garantem segregação por usuário. Para políticas obrigatórias de acesso, aplique na publicação/autorização da base ou mecanismo de escopo homologado. Não force PF em perguntas sobre percentuais de PF versus total geral; a IA precisa manter as duas populações.

Na resposta, **Filtros e critérios da consulta** mostra a interpretação proposta pela IA e os trechos extraídos do SQL executado (`WHERE`, `ON`, `USING`, `HAVING`, `WHEN`, `FILTER`, `LIMIT`, `OFFSET` e indicação de `NATURAL JOIN` quando encontrada). Cenários reconhecidos aparecem separadamente e não provam aplicação. A lista SQL ativa, se houver, mostra contagens de correspondência; a restrição é aplicada na materialização anterior à consulta e pode não aparecer no SQL. O SQL integral é a evidência definitiva: o extrator textual não é parser semântico, pode não resumir todos os critérios implícitos (por exemplo, `DISTINCT`, agregações, joins implícitos). Confira também unidades, período e denominador. A aba `Consulta` do Excel registra esses trechos e cenários.

## 6. Executar workflow em lote

1. Na rota principal `/chatbot`, clique `+` → **Executar workflow em lote**. Não confunda com **Adicionar Excel ou CSV**, que filtra somente SQL.
2. Anexe XLSX (primeira aba) ou CSV UTF-8 de até 5 MB, com uma única coluna chamada `gcpj` (ou outras colunas ignoradas). No XLSX, formate a coluna como texto antes de preencher; zeros à esquerda devem ser mantidos. Não use fórmulas, números Excel, notação científica ou IDs vazios. Veja `examples/workflow_gcpj_demo.csv` como estrutura fictícia; não envie esses IDs fictícios à Bridge real.
3. Digite um pedido de 2 a 8.000 caracteres. Exemplo: “Extraia data de ajuizamento, valor da causa, pedidos principais e referências documentais. Use campos data_ajuizamento, valor_causa, pedidos, fontes. Quando não localizado, retorne nulo.” Não inclua outros identificadores no prompt.
4. Envie. O backend valida a lista, remove duplicados, ordena IDs e aciona `BradescoBridgeClient.answer_question` para cada GCPJ único. O payload usa o workflow configurado na Bridge, `async_mode=false`, com o identificador exato e o pedido separado em JSON. O backend solicita `{"gcpj":"identificador","dados":{"campo":"valor"}}`. Se o workflow não suportar essa estrutura, marque para revisão e ajuste o prompt/contrato no ambiente corporativo. A Bridge não recebeu um novo endpoint ou credencial.
5. Acompanhe progresso e contagens. **Cancelar lote** impede novas chamadas após a chamada corrente; não aborta a requisição já enviada. Erros individuais não interrompem o restante. Não há retry automático de chamada ao workflow (evita duplicar custo/execução). Após falha temporária de consulta de progresso, use **Retomar lote** na mesma aba se o token tiver sido recebido. Se a resposta de criação não chegar ao cliente, confira com o suporte antes de reenviar.
6. Baixe `resultado_workflow_gcpj.xlsx` pela mensagem da conversa. A aba `Resultados` tem uma linha por GCPJ único, status, observação, campos extraídos em colunas dinâmicas (até 50 colunas principais) e resposta bruta para revisão quando aplicável. Se houver mais nomes distintos no lote, a aba `Campos adicionais` guarda os demais em formato GCPJ/campo/valor. A aba `Execucao` registra prompt, hash do arquivo e contagens. Os valores são texto literal (incluindo fórmulas), preservando identificadores e evitando execução de fórmulas; datas/valores para cálculos devem ser convertidos de forma consciente.

| Status | Interpretação |
|---|---|
| `respondido` | JSON aceito e GCPJ declarado igual ao solicitado; ainda não é validação factual dos autos. |
| `revisar` | Resposta sem formato/identificador consistente, campos inválidos ou texto reduzido; conferir fonte. Se GCPJ declarado divergir ou faltar em JSON, os campos são descartados. Texto não estruturado é mantido à parte para revisão, nunca tratado como extração validada. |
| `erro` | Falha individual de integração/estrutura; código sanitizado na observação. |
| `não processado` | Lote cancelado ou duração configurada excedida antes de iniciar a chamada. |

Limites: `CHATBOT_BATCH_MAX_IDS=100` (1–500) e `CHATBOT_BATCH_MAX_SECONDS=3600` (30–14400), no `.env` central. O limite de duração é verificado entre chamadas; o timeout externo é `BRADESCO_TIMEOUT_SECONDS`. Até 50 campos por resposta, texto de 32.767 caracteres por célula e 64.000 por linha extraída; truncamentos sinalizados. Um lote ativo por processo do servidor, quatro resultados concluídos retidos por até uma hora (expiração automática ou descarte ao atingir o limite). O token aleatório é enviado no corpo das requisições, não na URL, e funciona como capacidade de acesso junto ao gateway. O Excel e o token ficam em memória; o navegador mantém a cópia baixável até excluir a conversa ou fechar/recarregar a aba. Reiniciar o servidor perde trabalhos/resultados em memória. Use um worker ou roteamento aderente ao mesmo worker; para escala multiusuário/multiworker, homologar fila durável, autenticação por usuário, ACL e política de retenção. Não exponha o backend diretamente. O gateway deve aplicar autorização por carteira e o workflow deve validar acesso ao GCPJ; o echo do identificador não é prova de recuperação. Validação de LGPD, retenção e segregação com Segurança/Compliance/DPO é necessária antes da produção.

## 7. Renomear e ajustar cores

Na lista de conversas, clique no ícone de edição, digite o título (1–100 caracteres) e clique **Salvar** ou Enter. O título manual não é substituído pela primeira mensagem, e continua pesquisável. O histórico e os títulos permanecem temporários na aba, sem persistência localStorage.

Arquivo principal: `frontend/src/app/chatbot/experience/chat-experience-layout.scss`, no começo do seletor `app-chat-experience`:

```scss
--chat-user-message-bg: #CC092F;
--chat-composer-outer-bg: #F5F6F8;
```

A primeira variável controla `.from-user .message-body` (texto branco); a segunda controla exclusivamente `.composer-area`, a região externa que envolve menu e digitação. Os fundos de `.composer`, `.tool-menu`, textarea e inputs não foram alterados. A versão clássica tem as mesmas duas variáveis no bloco de estilos de `frontend/src/app/chatbot/chatbot-page.component.ts`. O workflow e a renomeação ficam na experiência principal; a clássica exibe os filtros SQL e cores, preservando seu fluxo documental.

## 8. Referência técnica e validação

| Arquivo | Função |
|---|---|
| `backend/analytics/diagnostics.py`, `database.py`, `parquet.py` | Diagnóstico, validação, publicação atômica, índices. |
| `backend/analytics/catalog.py`, `query_trace.py`, `service.py` | Contrato de joins/filtros, reconhecimento textual, evidência SQL, orquestração. |
| `prompts/analytics_sql.md` | Prompt de geração, regras, critérios de cruzamento e de filtro. |
| `backend/services/workflow_batch.py` | Jobs em memória, chamada por GCPJ, validação e Excel. |
| `backend/routers/processes.py` | Endpoints de criação, status, cancelamento e download do lote. |
| `frontend/src/app/chatbot/experience/` (raiz do projeto) | Histórico, renomeação, anexos, progresso, download, cores. |

Testes locais: da raiz `python -m pytest -q tests/test_chatbot_workflow_governance.py tests/test_chatbot_analytics.py tests/test_chatbot_process_list.py tests/test_chatbot_media_experience.py`. No ambiente corporativo, execute `npm test` e `npm run build` em `frontend/`, instale PyArrow pelo repositório aprovado, valide importação real, consultas com diferentes cardinalidades e cenários, reconexão, expiração/cancelamento, permissões e lote com GCPJs autorizados. Não há medição de latência, custo, precisão semântica ou desempenho em produção nesta entrega. Registre testes com perguntas/SQL e resultados de referência, erros de formato do workflow, proporção de revisão e alterações de schema/catalogo, sem registrar dados sensíveis.
