# Agente de consultas à base de dados (Text-to-SQL)

## 1. Objetivo e fluxo

O chat flutuante do Hub de inteligência processual passa a consultar uma base SQLite independente. Nenhum banco da auditoria, BJN ou Behavior é aberto por esta funcionalidade.

```text
Operação administrativa (offline):
Parquet(s) + catálogo JSON -> validação de esquema e chaves -> SQLite publicado + manifest SHA-256

Operação do chat (online):
Pergunta + modo -> text_generator (Bridge existente) -> plano JSON (rota, SQL, interpretação)
 -> autorização SQLite -> execução somente leitura -> resultado real + SQL + fontes -> interface
                         \-> Q&A corporativo, quando a rota for corporativa
                         \-> esclarecimento, quando o catálogo não responder à pergunta
```

O modelo gera SQL, não números. O backend formata os números diretamente a partir do cursor. Não há segunda chamada ao modelo com linhas da base. A interpretação proposta é uma hipótese da IA, não uma validação semântica independente.

### Modos no chat

- **Automático:** sem identificador preenchido, a IA decide entre base, esclarecimento e serviço corporativo. Com identificador GCPJ/CNJ/ConectaJur preenchido, preserva o encaminhamento corporativo existente.
- **Base de dados (SQL):** força a consulta ao catálogo; não envia o identificador contextual da interface. Não usa o serviço corporativo como fallback.
- **Assistente corporativo:** comportamento anterior, inclusive composição da referência.

Se a base não estiver disponível, os modos SQL ficam desabilitados e o seletor indica o modo corporativo quando configurado. Erros de geração e de execução SQL não são convertidos em respostas inventadas. Cada pergunta é independente: não há memória de consultas anteriores neste incremento.

## 2. Executar a demonstração

Pré-requisitos: ambiente Python 3.12 do ecossistema já instalado, frontend existente, `text_generator` e modelo autorizados na configuração `.env` central. Não é necessário código de workflow Q&A para o modo SQL. Use o mesmo procedimento de inicialização descrito no README da raiz. A base fictícia SQLite está incluída, portanto o runtime SQL não precisa de biblioteca nova.

1. Inicie o backend e frontend como antes.
2. Abra a aplicação Chatbot e o balão AI.
3. Selecione Automático ou Base de dados (SQL).
4. Pergunte `Quantos processos relacionados a catão de crédito existem?`.
5. Abra **SQL executado e fontes** para conferir a consulta, catálogo e hash da origem.

Resultado esperado da base fictícia: 24 processos de cartão de crédito, de 48 processos no total. A geração SQL real depende do modelo corporativo; o SQL abaixo foi executado localmente:

```sql
SELECT COUNT(DISTINCT processo_id) AS total
FROM processos_judiciais
WHERE produto = 'Cartão de crédito';
```

### Exemplo complexo

Pergunta: Qual o ranking de UFs por quantidade de processos ativos e qual o valor da causa total em reais por UF?

```sql
WITH por_uf AS (
  SELECT uf, COUNT(*) AS total,
         SUM(valor_causa_centavos)/100.0 AS valor_reais
  FROM processos_judiciais
  WHERE status = 'Ativo'
  GROUP BY uf
)
SELECT uf, total, valor_reais,
       RANK() OVER (ORDER BY total DESC) AS posicao
FROM por_uf ORDER BY posicao, uf;
```

Outras perguntas: evolução mensal de ajuizamentos, percentual por produto, comparação de valor médio por assunto, ranking e subconsultas; joins entre tabelas quando o catálogo documentar as chaves. O SQLite suporta CTEs não recursivas, agregações, subconsultas, joins e funções de janela. As funções permitidas estão em `database.py`. Não são suportados procedimentos, DDL/DML, funções externas, CTE recursiva ou sintaxe de outros dialetos SQL.

## 3. Organização dos arquivos

Todos os caminhos abaixo são relativos a `applications/chatbot/`, salvo indicação contrária.

| Caminho | Responsabilidade |
|---|---|
| `config/analytics_catalog.json` | Fonte de verdade das tabelas, domínios, regras, relacionamentos e limites. |
| `examples/processos_judiciais.parquet` | Arquivo fictício de exemplo. |
| `examples/processos_demo.sqlite3` | Snapshot fictício pronto para executar; gerado a partir das mesmas 48 linhas sintéticas. |
| `scripts/generate_analytics_demo.py` | Regenera o Parquet fictício com PyArrow. Não executar sobre dados reais. |
| `scripts/build_analytics_database.py` | Importador administrativo de todas as tabelas cadastradas. |
| `backend/analytics/catalog.py` | Validação e metadados autorizados ao modelo. |
| `backend/analytics/parquet.py` | Leitura Parquet em lotes e validação de tipos. |
| `backend/analytics/database.py` | Materialização atômica, checksums e executor SQL de leitura. |
| `backend/analytics/service.py` | Orquestração do modelo e resposta determinística. |
| `prompts/analytics_sql.md` | Instruções para roteamento e geração SQL. |
| `requirements-analytics.txt` | Dependência isolada para o importador, não para o runtime. |
| `../../tests/test_chatbot_analytics.py` | Testes da funcionalidade, inclusive importação real quando PyArrow está instalado. |

## 4. Substituir por seu Parquet

Na raiz do projeto, usando o ambiente virtual existente:

```shell
python -m pip install -r applications/chatbot/requirements-analytics.txt
```

Valide previamente a versão no Nexus aprovado. O ambiente de entrega não disponibilizou PyArrow; a instalação e a leitura real do Parquet precisam ser confirmadas no ambiente de destino. O arquivo sintético foi criado como fixture Parquet PLAIN sem compressão; seu banco foi gerado das mesmas linhas sintéticas, não por uma leitura PyArrow validada nesta entrega.

1. Faça backup do catálogo e da base anterior, fora do código versionado.
2. Coloque o arquivo **anonimizado/aprovado** em `applications/chatbot/data/processos.parquet` (diretório ignorado pelo Git). Não coloque dados de produção em `examples/`.
3. Edite `config/analytics_catalog.json`: altere `version`, `database` para `.runtime/analytics.sqlite3`, o caminho `parquet` para `data/processos.parquet` e os campos de metadados. `synthetic` deve refletir a natureza dos dados; a demonstração só funciona no ambiente local. Não altere para false com a finalidade de contornar controle de acesso.
4. Execute da raiz:

```shell
python -m applications.chatbot.scripts.build_analytics_database
```

O importador verifica tipos, nulos, domínios, chaves primárias e checksum. Cria uma base temporária no mesmo diretório e publica somente após sucesso. Pare o backend antes da publicação, especialmente no Windows, onde arquivos abertos podem impedir substituição. Em falha, a base anterior é preservada. A versão do catálogo precisa corresponder à versão publicada; se o arquivo Parquet mudar, execute novamente o importador. Não há atualização automática dos dados de origem durante as consultas.

5. Execute os testes e valide consultas conhecidas com o responsável pelos dados. Reinicie o backend ou atualize a configuração na interface.

## 5. Catálogo: como adicionar tabelas

Cada entrada em `tables` corresponde a uma tabela. Use nomes minúsculos ASCII com letras, números e underscore; caminhos relativos à pasta do chatbot. Inclua granularidade, chave primária, descrição de cada coluna, tipo, aceitação de nulo e domínio quando conhecido. Tipos permitidos: TEXT, INTEGER, REAL e DATE (ISO, armazenado como texto). Valores monetários preferencialmente em centavos inteiros. Colunas existentes no Parquet, mas ausentes do catálogo, não são importadas.

Exemplo para adicionar `eventos_processuais` (exige criar seu próprio arquivo correspondente; não faz parte da base demo):

```json
{
  "name": "eventos_processuais",
  "parquet": "data/eventos_processuais.parquet",
  "description": "Eventos judiciais registrados por processo.",
  "grain": "Uma linha por evento; vários eventos podem pertencer ao mesmo processo.",
  "primary_key": ["evento_id"],
  "columns": [
    {"name":"evento_id","type":"INTEGER","description":"Chave única do evento."},
    {"name":"processo_id","type":"TEXT","description":"Chave do processo na tabela processos_judiciais."},
    {"name":"data_evento","type":"DATE","description":"Data do evento em formato ISO."},
    {"name":"tipo_evento","type":"TEXT","description":"Categoria do evento."}
  ]
}
```

Adicione em `relationships`: `eventos_processuais.processo_id N:1 processos_judiciais.processo_id; usar COUNT(DISTINCT processos_judiciais.processo_id) para contar processos após join.` Relacionamentos são orientações semânticas para a IA, não constraints de chave estrangeira; valide integridade referencial no processo de preparação dos dados. Atualize `version`, publique novamente e teste a cardinalidade. Não é necessário modificar o código do agente para uma tabela de tipos suportados.

## 6. API e segurança

Endpoint ativo: `POST /services/chatbot/api/v3/ai-ready/chat`.

```json
{"pergunta":"Quantos processos de cartão de crédito existem?","modo":"auto"}
```

O campo `modo` é opcional e mantém `corporativo` como padrão para consumidores HTTP antigos. A interface envia explicitamente `auto` por padrão quando SQL está disponível. A resposta adiciona `origem`, `consulta` (SQL, interpretação, colunas, linhas, truncamento, versão e hashes). A API antiga da raiz não foi alterada: use a rota montada do chatbot.

Controles: conexão `mode=ro`, `query_only`, `trusted_schema=OFF`, authorizer do compilador SQLite com allowlist de tabelas, colunas e funções; bloqueio de múltiplas instruções, alterações, anexos e leitura de metadados internos. Limites configuráveis: 100 linhas (máximo 500), 5 segundos padrão de execução SQLite, 12 mil caracteres de SQL e 256 KB de resultado. O limite de tempo SQL não inclui geração via Bridge e não constitui isolamento forte de recursos. Consultas com cálculos intermediários grandes exigem testes de carga e limites de processo na produção. Logs registram rota, hash do SQL, catálogo, número de linhas e truncamento; não gravam pergunta, valores, credenciais ou SQL literal.

**Antes de dados reais:** aprovação do Jurídico/Compliance/DPO, validação de metadados e dados permitidos no modelo corporativo, controle de acesso por usuário/escopo e auditoria conforme política interna, segregação física de bases ou camada de autorização por linha quando necessário. A funcionalidade usa o gateway do chatbot existente; não implementa autorização granular por usuário/coluna/linha além do catálogo global. Não publique uma tabela com dados pessoais sob a premissa de que a IA vai ocultá-los. O catálogo inteiro é enviado ao modelo, juntamente com a pergunta; nunca inclua segredos ou dados pessoais nas descrições. O prompt não substitui a autorização SQL nem valida a correção semântica da consulta. A data do snapshot depende da atualização operacional do Parquet.

## 7. Testes e operação

```shell
python -m pytest -q tests/test_chatbot_analytics.py tests/test_chat_service.py
```

Os testes usam um substituto controlado do modelo; não medem qualidade do modelo real. O teste Parquet completo é condicionado ao PyArrow. Acompanhe taxa de planos inválidos, erros SQL, divergências semânticas contra perguntas de referência, latência de geração/execução, alterações do catálogo e falhas de importação. Defina metas e critérios de aceitação com o time antes de produção; nenhum threshold de qualidade do modelo foi medido. Revalide após mudança de modelo, prompt, catálogo ou dados. Para testes de segurança e acesso, inclua tentativas de escrita, consulta a tabelas não aprovadas, prompt injection e consultas caras. Para regressão semântica, utilize perguntas e SQL de referência aprovados pelos donos dos dados.

### Ficha técnica (incremento)

- Modelo: deployment definido no `.env` corporativo, sem modelo novo treinado.
- Dados: catálogo aprovado e pergunta; linhas retornadas apenas localmente ao usuário autenticado.
- Uso pretendido: consulta analítica exploratória a dados estruturados aprovados, não decisão jurídica ou crédito automatizado.
- Métricas do modelo: não medidas (API corporativa indisponível no ambiente da entrega).
- Limitações: sem conversação multi-turno na base, autorização granular e validação semântica independente; SQLite local não é um data warehouse distribuído.
- Validação técnica: 11/12/2026, testes automatizados locais com stub; responsável técnico de homologação a designar pelo time.

## Extensão: lista de processos e Excel

Consulte [PROCESS_LIST_EXPORT.md](PROCESS_LIST_EXPORT.md) para o passo a passo de upload, mapeamento de IDs e exportação.

## Atualização 17/12/2026

O [guia operacional de databases, joins, filtros e workflow](GUIA_DATABASES_E_WORKFLOW.md) complementa este documento com diagnóstico JSON detalhado, `join_relationships`, `indexes`, `filter_scenarios`, exemplo de duas tabelas, critérios para evitar duplicações e evidência de filtros do SQL executado. O catálogo antigo permanece compatível quando não usa os novos campos opcionais.
