# Lista de processos e exportação Excel — 2026-12-13

## Objetivo e execução

Esta extensão atua somente no chatbot. O arquivo enviado delimita a carteira publicada a partir dos Parquets. Não é uma segunda base de conhecimento e não busca documentos individuais no Q&A corporativo. Cada pergunta é independente, mas usa a lista ativa enquanto a tela permanecer aberta. Não há memória de perguntas anteriores.

1. Use a versão completa do projeto, o ambiente virtual e a configuração corporativa existentes. Verifique `BRADESCO_TEXT_MODEL` no `.env` e, para a demonstração sintética, `APP_ENV=local` (somente desenvolvimento local). O Excel usa `openpyxl==3.1.5` já presente no lock. Não são necessárias dependências adicionais para esta extensão.
2. Inicie backend e frontend conforme o README original. Abra o chatbot. Se SQL estiver desabilitado, leia o motivo exibido e use **Verificar novamente** após corrigir a configuração. Reinicie o backend quando alterar `.env`.
3. Abra **Consultar lista de processos (Excel ou CSV)**. Escolha `processo_id` e envie `examples/lista_processos_demo.csv` (caminho relativo a `applications/chatbot`). A primeira linha deve ser o cabeçalho do tipo escolhido. Para Excel, use a primeira aba, coluna no formato Texto. Não use fórmulas nem notação científica. CSV UTF-8 com vírgula, ponto e vírgula ou tabulação. Os valores devem corresponder exatamente à coluna publicada, inclusive zeros à esquerda, pontuação e letras maiúsculas/minúsculas. Espaços nas extremidades do arquivo são removidos. Outros campos não são importados. `.xls` não é suportado.
4. O arquivo de exemplo tem 5 registros, 4 identificadores distintos e 1 repetido. Pergunte **Quantos processos existem nesta lista?**. A consulta `SELECT COUNT(*) FROM processos_judiciais` retorna 3, com 3 encontrados e 1 não encontrado. Pergunte também **Liste os processos, produtos e valores da causa em reais** ou **Qual é a distribuição por produto?**.
5. Clique **Baixar Excel (.xlsx)** sob o resultado. A planilha Resultado contém as mesmas linhas exibidas, inclusive respostas escalares. A aba Consulta contém SQL, versão e hash do catálogo, hashes das fontes, resumo da lista e indicação de resultado parcial. Não reexecuta a consulta. A exportação é do snapshot recebido do navegador, não certificação de autenticidade. Se a resposta foi limitada pelo catálogo, refine a pergunta para obter menos linhas; a exportação não contém linhas omitidas. A planilha não interpreta fórmulas vindas do resultado.
6. Clique **Remover lista** antes de consultar a carteira inteira ou retornar ao assistente corporativo. Uma tentativa de upload inválida bloqueia envio até corrigir ou cancelar explicitamente. O arquivo selecionado é mantido no navegador e reenviado em cada pergunta, sem persistência da lista pela aplicação. O multipart pode utilizar arquivo temporário do framework durante a requisição; é fechado ao final da leitura. Resultados exibidos permanecem no histórico da tela até limpar ou sair.

## Configuração de identificadores reais ou outras tabelas

O arquivo `config/process_scope.json` mapeia tipos de identificador para tabelas e colunas já cadastradas em `config/analytics_catalog.json`. A demonstração usa apenas `processo_id`. Para GCPJ, CNJ ou ConectaJur, é necessário publicar a coluna correspondente como `TEXT` e configurar o mapeamento. Exemplo hipotético (somente se as tabelas e colunas existirem):

```json
{
  "processo_id": {"processos_judiciais": "processo_id"},
  "gcpj": {"processos_judiciais": "gcpj", "eventos_processuais": "gcpj"},
  "cnj": {"processos_judiciais": "numero_cnj"},
  "conectajur": {"processos_judiciais": "numero_conectajur"}
}
```

Com GCPJ, use cabeçalho `gcpj`, ainda que a coluna no catálogo tenha nome diferente (o mapeamento faz a associação). Com CNJ, cabeçalho `cnj`; com ConectaJur, `conectajur`. Colunas devem ser texto desde a origem Parquet. A comparação é exata; se os números CNJ estiverem sem pontuação no banco, use o mesmo padrão no arquivo. Se for necessário mudar os dados/colunas, reconstrua SQLite pelo pipeline descrito em `ANALYTICS_SQL.md`. Alterar somente o mapeamento não exige reconstruir. O identificador de cada tabela precisa representar a mesma entidade processual; valide chaves, unicidade, granularidade e joins. Tabelas não mapeadas ficam indisponíveis para perguntas com lista. Para tabelas filhas sem o identificador escolhido, enriqueça o Parquet com a chave antes de publicar ou desenvolva estratégia de relacionamento validada.

## Decisões técnicas e limites

- A lista não é concatenada ao prompt. O modelo recebe a pergunta e metadados das tabelas mapeadas. A aplicação não envia automaticamente IDs ou linhas ao modelo; a pergunta digitada continua sendo enviada ao modelo corporativo. Não inclua informações pessoais ou sigilosas no texto da pergunta.
- A carteira publicada é aberta somente para leitura. Com parâmetros SQLite, os registros correspondentes são copiados para um banco em memória separado por requisição; só esse banco recebe o SQL gerado. Não há fallback para carteira inteira/Q&A. O total de encontrados considera a união de IDs encontrados nas tabelas mapeadas, independentemente do filtro da pergunta. O número encontrado não equivale necessariamente ao total de linhas do resultado.
- Limites de implementação: 5 MB, 5.000 linhas de dados, 100 colunas por arquivo, XLSX descompactado de até 30 MB; cópia em memória até 100.000 linhas ou 64 MiB estimados de valores (não é limite rígido de RAM); timeout de materialização do catálogo e timeout separado da consulta. A base requer SQLite com JSON1 (`json_each`), verificado no teste local. Para grande volume, homologar índices, carga concorrente e limites do gateway; não há benchmark corporativo. Os limites podem ser revistos no módulo `process_scope.py` após testes de capacidade.
- Identificadores numéricos em células Excel são recusados para impedir perda de zeros ou precisão; salvar como texto antes de inserir os dados. Campos de texto na exportação são literais, não fórmulas. Inteiros longos são representados em texto para evitar arredondamento do Excel/navegador.
- O gateway existente não fornece autorização granular por usuário/linha. A lista é filtro de negócio, não controle de acesso. Usar somente dados fictícios ou anonimizados/aprovados em desenvolvimento. Homologar autorização, limites de requisições e carga concorrente, privacidade, retenção e exportação com responsáveis de Segurança, Jurídico, Compliance e DPO antes de uso real. Responsável técnico pela homologação: equipe mantenedora, a definir.

## Arquivos principais

| Arquivo | Responsabilidade |
|---|---|
| `backend/analytics/process_scope.py` | Validação CSV/XLSX, mapeamento e escopo isolado |
| `backend/analytics/export.py` | Excel do resultado exibido, sem fórmulas |
| `backend/analytics/database.py` | Executor SQL com autorização |
| `backend/routers/processes.py` | Endpoints de validação, consulta e exportação |
| `config/process_scope.json` | Mapeamento de identificadores |
| `examples/lista_processos_demo.csv` | Lista sintética de teste |
| `../../tests/test_chatbot_process_list.py` | Testes automatizados |

Execute na raiz `python -m pytest -q tests/test_chatbot_analytics.py tests/test_chatbot_process_list.py`. Testes com Bridge simulada e SQLite real; não foram feitas chamadas reais ao banco corporativo. PyArrow e build Angular completo permanecem pendentes no ambiente de destino. Os testes TypeScript exercitam sintaxe e integração estática, não a renderização do template Angular.
