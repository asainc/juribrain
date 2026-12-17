# Guia — extração híbrida por GCPJ

Revisão: 17/12/2026. Responsável técnico: equipe mantenedora (designação pendente).

## Objetivo e execução

Na rota `/chatbot` (nova experiência), clique `+` → **Executar workflow em lote**. Não use **Adicionar Excel ou CSV**, que é a ferramenta de filtro SQL. Configure o `.env` central com `BRADESCO_QA_WORKFLOW_CODE` (também aceita `BRADESC_QA_WORKFLOW_CODE`), autenticação e ambiente/URL corporativos. Se os dois nomes estiverem preenchidos na mesma camada de configuração, o nome canônico prevalece. Reinicie o backend após alterar a configuração. Para interpretar prompts complexos, configure também `BRADESCO_TEXT_MODEL`. O planejador usa `text_generator` apenas uma vez, sem receber IDs ou registros da lista.

1. Anexe CSV UTF-8 ou XLSX (primeira aba, até 5 MB) com uma coluna `GCPJ` ou `Número GCPJ`. Outras colunas são ignoradas. Preserve IDs longos/zeros iniciais como texto. Números Excel inteiros de até 15 dígitos são aceitos no lote; máscaras simples como `000000` são reconstruídas. Zeros já perdidos e dígitos arredondados não são recuperáveis. Fórmulas, números fracionários e notação científica em texto são rejeitados. IDs duplicados são removidos, mantendo a ordem da primeira ocorrência.
2. Digite, por exemplo: `Campos: data de ajuizamento; valor da causa; assunto; pedidos e fundamentos da petição inicial`. Use ponto e vírgula entre campos; cada item vira uma coluna de valor. Listas simples em linguagem natural também são aceitas (`Extraia data de ajuizamento, valor da causa e assunto`). Para instruções complexas, o planejador define até 30 campos e preserva condições em instruções específicas. Se o plano não puder ser gerado, o lote informa o motivo; use a sintaxe `Campos:` com uma instrução completa por campo. Para evitar ambiguidades em listas complexas, prefira a sintaxe explícita.
3. Envie e acompanhe as fases `planejando`, `extraindo`, `gerando_excel`, `concluido`. Cada campo é consultado no SQLite somente se compatível com uma regra de leitura; se ausente, ambíguo, nulo ou não mapeado, chama `BradescoBridgeClient.answer_question`, que envia ao `agente_informacional` do `gpt_bradesco.py` o payload `workflow_code`, `question`, `async_mode=false`. O GCPJ da linha é explicitado na pergunta em linguagem natural, sem usar o identificador fixo da caixa do chat. Não é enviado nenhum dado encontrado no SQLite ao agente.
4. A Bridge é chamada separadamente por campo faltante para cada GCPJ. Exemplo fictício de pergunta: `Para o GCPJ DEMO-0001, extraia exclusivamente a informação: assunto. Consulte apenas esse GCPJ...`. O JSON preferido é `{"gcpj":"DEMO-0001","valor":"Exemplo fictício","fonte":"Documento fictício"}`. O texto simples também é aceito e exportado, mas marcado para revisão; divergência explícita de identificador descarta o valor. O echo do GCPJ não comprova recuperação correta dos autos. Não há garantia de que a Bridge conheça todos os campos, fontes ou GCPJs.
5. Baixe `resultado_workflow_gcpj.xlsx`. A única aba `Resultados` contém GCPJ, status geral e, para cada parâmetro, valor, fonte, status e observação. As colunas não mudam entre GCPJs; inclusive campos sem valor continuam presentes. Valores numéricos seguros são células numéricas, identificadores e textos são literais (sem fórmulas executáveis). O hash do arquivo e o modo de planejamento constam nas propriedades do workbook.

## Reutilizar informações do SQLite

O SQLite analítico é o mesmo publicado pelo `build_analytics_database`, com tabelas declaradas em `applications/chatbot/config/analytics_catalog.json`. Ele precisa estar sincronizado com o catálogo (manifesto). O lote não consulta bancos externos não cadastrados e não gera SQL arbitrário. Configurar:

- `applications/chatbot/config/process_scope.json`: em `gcpj`, mapear o nome da tabela para a coluna de identificação do tipo TEXT. Colunas literalmente chamadas `gcpj` e do tipo TEXT são reconhecidas automaticamente; um mapeamento explícito prevalece. Exemplo fictício: `{"gcpj":{"processos":"gcpj","eventos":"numero_gcpj"}}`. Preserve os demais tipos já existentes no arquivo.
- `applications/chatbot/config/batch_local_fields.json`: aliases aprovados, tabela e coluna. Por padrão o arquivo está vazio para não presumir o schema real. O nome exato da coluna, com underscores ou espaços e sem distinção de acentos, já é reconhecido. Para nomes de negócio diferentes, cadastre aliases. Exemplo meramente ilustrativo (use somente após confirmar o catálogo real):

```json
{
  "fields": [
    {"aliases": ["data de ajuizamento"], "table": "processos", "column": "data_ajuizamento"},
    {"aliases": ["valor da causa"], "table": "processos", "column": "valor_causa_centavos", "transform": "centavos_para_reais"},
    {"aliases": ["tipo de pessoa"], "table": "processos", "column": "tipo_pessoa"}
  ]
}
```

As transformações permitidas são `identity` (padrão) e `centavos_para_reais` para colunas numéricas. Não use aliases para equiparar conceitos diferentes. Se um código precisa ser traduzido (ex.: F para Pessoa Física), cadastre a coluna de descrição correspondente ou solicite ao workflow; esta versão não inventa conversão. Se o prompt exige informação de determinado documento, período ou cálculo, o planejador deve marcar o campo como não elegível para leitura local; revise a adequação das fontes. A decisão do planejador é semântica e não substitui validação do usuário. Para uso crítico, prefira listas explícitas e aliases homologados. O lookup usa `WHERE gcpj COLLATE BINARY = ?` com parâmetro, conexão somente leitura e timeout. Se há vários valores distintos para o mesmo GCPJ, se qualquer valor é nulo/ambíguo, ou se fontes configuradas divergem, recorre ao workflow. Não presume que o primeiro registro de uma relação 1:N é o correto, nem implementa JOIN/agregações arbitrárias nesse lote; consultas analíticas complexas permanecem no modo SQL.

## Status e diagnóstico

| Status por campo | Significado |
|---|---|
| respondido | Valor local inequívoco, ou resposta estruturada com identificador declarado coincidente. |
| revisar | Texto sem confirmação, estrutura ambígua, divergência explícita, ou texto reduzido. Verifique a fonte. |
| não localizado | Workflow informou ausência. |
| erro | Falha técnica; a observação indica código sanitizado e orientação. |
| não processado | Cancelamento ou limite de duração antes da chamada. |

O status geral é `respondido` quando todos os campos foram respondidos, `erro` quando todos falharam, `não processado` quando todos foram ignorados por cancelamento/prazo, e `revisar` nos demais casos. A interface mostra número de campos locais, chamadas ao workflow e fase. Para erro de configuração, confira o nome da variável, autenticação, ambiente e se o chatbot comum responde uma pergunta com GCPJ autorizado. Se o lote some no polling, confirme `BACKEND_WORKERS=1` (ou roteamento aderente ao mesmo worker). Se o SQLite não é utilizado, confira mapeamento, alias, manifesto, unidade, tipo TEXT, valor exato e versão da base. Uma configuração local inválida desativa o reaproveitamento e informa que o SQLite está indisponível; não realiza leitura de tabela não aprovada. Não envie dados reais ao ambiente de desenvolvimento.

## Limites, custo e segurança

- `CHATBOT_BATCH_MAX_IDS=100` (1–500), `CHATBOT_BATCH_MAX_SECONDS=3600` (30–14400), `BRADESCO_TIMEOUT_SECONDS` no `.env`. Prazo e cancelamento são verificados entre chamadas; uma chamada síncrona em andamento pode terminar após o prazo. Não há retry automático para evitar custo duplicado. Textos de resultado limitados a 16.000 caracteres por célula, com indicação de truncamento.
- Um lote ativo por processo, até quatro resultados concluídos em memória por até uma hora. Reiniciar o backend perde o lote; a aba do navegador pode retomar o polling se possui o token. Use um worker até homologar fila durável e controle por usuário. Não há persistência compartilhada entre workers.
- Cada acerto local evita uma chamada Q&A, mas chamadas por campo podem consumir mais tokens do que uma única pergunta agrupada por GCPJ. O contador não mede tokens ou valores monetários. O planejador também pode consumir tokens. Nenhuma economia real foi medida nesta entrega.
- Gateway e Bridge precisam aplicar autorização por usuário/carteira; o token aleatório do lote não substitui ACL corporativa. Homologar autorização, retenção e proteção de dados com Segurança, Jurídico/Compliance/DPO antes de produção. Não registrar GCPJs, prompts, resultados, credenciais nem respostas externas brutas em logs.

## Código e testes

`backend/services/batch_extraction.py`: plano de campos e leitura SQLite; `backend/services/workflow_batch.py`: execução, parsing, estados e Excel; `backend/services/bradesco_bridge.py`: integração Q&A existente; `backend/analytics/process_scope.py`: upload; `backend/routers/processes.py`: endpoints; `frontend/src/app/chatbot/experience/`: interface. A partir da raiz, execute `python -m pytest -q tests/test_chatbot_batch_hybrid.py tests/test_chatbot_workflow_governance.py tests/test_chatbot_process_list.py tests/test_chatbot_analytics.py tests/test_chat_service.py tests/test_gpt_bradesco_qa.py`. Testes com dados sintéticos e transporte simulado; não substituem a homologação real da Bridge.
