/** Acesso HTTP único às funcionalidades documentais e ao chat do AI Ready. */
import { HttpClient } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { ApiConfiguration } from '../../core/config';
import { AiReadyConfiguration, ChatMode, ChatResponse, Health, ProcessWorkspaceResponse, DocketSearchResponse, DocketAnswer, ProcessListType, ProcessListPreview, SqlQueryResult, WorkflowBatchStart, WorkflowBatchStatus } from './contracts';

@Injectable({providedIn: 'root'})
export class AiReadyApiService {
  private readonly http = inject(HttpClient);
  private readonly config = inject(ApiConfiguration);

  health() {
    return this.http.get<Health>(`${this.config.chatbotBaseUrl}/saude`);
  }

  configuration() {
    return this.http.get<AiReadyConfiguration>(`${this.config.chatbotBaseUrl}/ai-ready/configuracao`);
  }

  analyze(files: File[], tipoProcesso: 'civel' | 'trabalhista' = 'civel') {
    const data = new FormData();
    files.forEach(file => data.append('files', file, file.name));
    data.append('tipo_processo', tipoProcesso);
    return this.http.post<ProcessWorkspaceResponse>(`${this.config.chatbotBaseUrl}/ai-ready/analisar`, data);
  }

  chat(pergunta: string, modo: ChatMode = 'auto') {
    return this.http.post<ChatResponse>(`${this.config.chatbotBaseUrl}/ai-ready/chat`, {pergunta, modo});
  }

  // Reenvia o arquivo a cada pergunta: nenhum token de lista nem estado persistente no servidor.
  validateProcessList(file: File, tipo: ProcessListType) {
    const data = new FormData();
    data.append('file', file, file.name);
    data.append('tipo', tipo);
    return this.http.post<ProcessListPreview>(`${this.config.chatbotBaseUrl}/ai-ready/chat/lista/validar`, data);
  }

  chatWithList(pergunta: string, file: File, tipo: ProcessListType) {
    const data = new FormData();
    data.append('file', file, file.name);
    data.append('tipo', tipo);
    data.append('pergunta', pergunta);
    return this.http.post<ChatResponse>(`${this.config.chatbotBaseUrl}/ai-ready/chat/lista`, data);
  }

  // O token de lote permanece em memória e vai no corpo; nenhum GCPJ na URL.
  startWorkflowBatch(file: File, prompt: string) {
    const data = new FormData();
    data.append('file', file, file.name);
    data.append('prompt', prompt);
    return this.http.post<WorkflowBatchStart>(`${this.config.chatbotBaseUrl}/ai-ready/chat/lote`, data);
  }

  workflowBatchStatus(token: string) {
    return this.http.post<WorkflowBatchStatus>(`${this.config.chatbotBaseUrl}/ai-ready/chat/lote/status`, {token});
  }

  cancelWorkflowBatch(token: string) {
    return this.http.post<WorkflowBatchStatus>(`${this.config.chatbotBaseUrl}/ai-ready/chat/lote/cancelar`, {token});
  }

  downloadWorkflowBatch(token: string) {
    return this.http.post(`${this.config.chatbotBaseUrl}/ai-ready/chat/lote/baixar`, {token}, {responseType:'blob'});
  }

  exportResult(result: SqlQueryResult) {
    return this.http.post(`${this.config.chatbotBaseUrl}/ai-ready/chat/exportar`, result, {responseType: 'blob'});
  }

  search(workspaceId: string, question: string) {
    return this.http.get<DocketSearchResponse>(
      `${this.config.chatbotBaseUrl}/ai-ready/${encodeURIComponent(workspaceId)}/buscar`,
      {params: {q: question}},
    );
  }

  askDocuments(workspaceId: string, question: string) {
    return this.http.post<DocketAnswer>(`${this.config.chatbotBaseUrl}/ai-ready/perguntar-autos`,
      {workspace_id: workspaceId, pergunta: question});
  }

  discard(workspaceId: string) {
    return this.http.delete<void>(`${this.config.chatbotBaseUrl}/ai-ready/${encodeURIComponent(workspaceId)}`);
  }
}
