/** Contratos HTTP do AI Ready. Mantidos explícitos para facilitar revisão e manutenção. */
export type Party = {
  nome: string;
  papel: string;
};

export type TimelineEvent = {
  data: string | null;
  titulo: string;
  descricao: string;
  categoria: 'ajuizamento' | 'citacao' | 'manifestacao' | 'prova' | 'audiencia' | 'decisao' | 'recurso' | 'cumprimento' | 'outro';
  documento: string;
  pagina: number | null;
  confianca: 'alta' | 'media' | 'baixa';
};

export type DocumentSummary = {
  identificador: string;
  nome: string;
  paginas: number;
  paginas_utilizaveis: number;
  tamanho_bytes: number;
  qualidade_textual: 'boa' | 'parcial' | 'insuficiente';
  alertas: string[];
};

export type ProcessOverview = {
  numero_processo: string | null;
  classe_processual: string | null;
  tribunal: string | null;
  unidade_judicial: string | null;
  fase_processual: string | null;
  assunto_principal: string | null;
  valor_causa: string | null;
  ultima_data_relevante: string | null;
  partes: Party[];
  resumo: string;
  pedidos: string[];
  fatos_controvertidos: string[];
  pontos_atencao: string[];
  proximas_acoes_sugeridas: string[];
};

export type ProcessWorkspaceResponse = {
  workspace_id: string;
  gerado_em: string;
  processo: ProcessOverview;
  linha_tempo: TimelineEvent[];
  tipo_processo: 'civel' | 'trabalhista';
  agenda_documental: DocketAgendaItem[];
  provas_e_lacunas: DocketEvidenceItem[];
  documentos: DocumentSummary[];
  aviso: string;
};

export type ChatMessage = {
  role: 'user' | 'assistant';
  content: string;
};

export type ProcessListType = 'processo_id' | 'gcpj' | 'cnj' | 'conectajur';
export type ProcessListPreview = {tipo: ProcessListType; enviados: number; duplicados: number; arquivo_sha256: string};
export type ProcessScopeSummary = ProcessListPreview & {encontrados: number; nao_encontrados: number};
export type SqlQueryResult = {
  sql: string; interpretacao: string; versao_catalogo: string; base_sintetica: boolean;
  colunas: string[]; linhas: (string | number | null)[][]; truncado: boolean;
  fontes: Record<string, string>; catalogo_sha256: string; escopo?: ProcessScopeSummary | null;
  filtros_sql?: string[]; cenarios_considerados?: string[];
};
export type ChatMode = 'auto' | 'dados' | 'corporativo';

export type ChatResponse = {
  resposta: string;
  aviso: string;
  origem?: 'corporativo' | 'sql' | 'esclarecimento';
  consulta?: SqlQueryResult | null;
};

export type AiReadyConfiguration = {
  provedor: 'bradesco_iagen';
  geracao_texto_configurada: boolean;
  limite_gcpjs_lote?: number;
  chat_qa_configurado: boolean;
  chat_sql_configurado?: boolean;
  chat_sql_motivo?: string | null;
  limite_arquivos: number;
  limite_mb_por_arquivo: number;
  limite_total_mb: number;
};

export type Health = {
  status: string;
  versao_api: string;
};


export type EvidenceReference = {documento: string; pagina: number; trecho: string};
export type DocketAgendaItem = {
  tipo: 'audiencia' | 'prazo_mencionado' | 'intimacao' | 'pericia' | 'outro';
  titulo: string; data_mencionada: string | null; descricao: string;
  fonte: EvidenceReference; status_verificacao: 'conferir_nos_autos';
};
export type DocketEvidenceItem = {
  tipo: 'prova' | 'divergencia' | 'lacuna'; titulo: string; descricao: string; fonte: EvidenceReference;
};
export type DocketSearchHit = {documento: string; pagina: number; trecho: string; pontuacao: number};
export type DocketSearchResponse = {resultados: DocketSearchHit[]; aviso: string};
export type DocketAnswer = {resposta: string; fontes: DocketSearchHit[]; aviso: string};

/** Progresso sem identificadores nem conteúdo do lote. */
export type WorkflowBatchStatus = {total:number; duplicados:number; processados:number; respondidos:number; revisar:number; erros:number; nao_processados:number; status:'processando'|'concluido'|'falhou'};
export type WorkflowBatchStart = WorkflowBatchStatus & {token:string};
