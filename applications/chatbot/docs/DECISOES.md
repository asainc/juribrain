# Registro de decisões técnicas

## 2026-10-01 — Remoção do domínio financeiro

**Decisão:** remover rotas, serviços, contratos, telas, testes, dados e dependências ligados à antiga auditoria de pagamentos e ao motor financeiro.

**Motivo:** o novo objetivo do produto é inteligência documental para processos cíveis. Manter o domínio anterior aumentaria acoplamento, superfície de manutenção e risco de executar funcionalidades fora do novo escopo.

## 2026-10-01 — Separação entre análise documental e Q&A

**Decisão:** resumo e consolidação dos PDFs continuam em `gpt_bradesco.text_generator`. O chatbot usa exclusivamente `gpt_bradesco.agente_informacional(payload)` e exibe o campo `answer` devolvido pela API corporativa.

**Motivo:** os dois serviços possuem contratos distintos. A pergunta do usuário deve chegar ao workflow Q&A sem ser transformada em um prompt local, preservando o contrato demonstrado da API.

**Rastreabilidade:** `BRADESCO_QA_WORKFLOW_CODE` é parametrizado; o valor padrão corresponde ao workflow fornecido no exemplo. O endpoint Q&A informado foi confirmado apenas em DEV, portanto outros ambientes exigem `BRADESCO_QA_URL` validado.

## 2026-10-01 — Contexto documental temporário

**Decisão:** manter texto extraído dos PDFs somente em memória, com TTL e limite de workspaces.

**Motivo:** reduzir persistência desnecessária de conteúdo potencialmente sensível. Para produção distribuída, a estratégia deve ser revisada com Segurança, Arquitetura, Jurídico/Compliance e DPO antes de adotar um armazenamento compartilhado.

## 2026-10-01 — Timeline com fonte

**Decisão:** cada evento de timeline deve manter documento e página sempre que o modelo conseguir identificá-los.

**Motivo:** permitir conferência humana rápida e reduzir dependência de uma síntese sem rastreabilidade.

## 2026-12-17 — Governança analítica e lote

- Uma base consolidada para joins, pois anexar SQLite arbitrários quebraria a superfície de autorização. Cardinalidade é metadado aprovado, não constraint referencial.
- Evidência SQL textual e cenário reconhecido são apresentados separadamente; a interpretação da IA não é certificação semântica. Regras obrigatórias de acesso não dependem do prompt.
- Diagnóstico administrativo sem valores, preservando snapshot; falha rápida para não publicar base parcial.
- Lote sequencial em memória, token aleatório e gateway existente, sem logs de prompts ou IDs e sem retries externos automáticos. Homologar ACL por usuário, multiworker e retenção antes de publicar.
- Títulos temporários e conteúdo de Excel tratado como texto literal. Responsável de homologação: a definir.

## 17/12/2026 — Correção do lote híbrido

Responsável técnico: equipe mantenedora (designação pendente). Definir campos uma vez para evitar divergência entre linhas; uma chamada por campo faltante para isolar erro e reduzir exigência de JSON do workflow; aceitar texto com revisão, nunca tratar como evidência validada. SQL determinístico, somente leitura e por GCPJ exato, com aliases explícitos e fallback em conflito; não presumir schema ou unidade de produção. Preservar uma aba de saída e trilha por campo. Limites e trade-offs em `GUIA_LOTE_HIBRIDO.md`.
