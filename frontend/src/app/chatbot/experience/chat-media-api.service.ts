/** Chamadas multimodais separadas para não alterar o serviço da página clássica. */
import { Injectable, inject } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { ApiConfiguration } from '../../core/config';
import type { MediaKind } from './chat-history';
export type MediaCapabilities = {diagram: boolean; image: boolean; transcription: boolean; providerError?: string};
@Injectable({providedIn:'root'})
export class ChatMediaApiService {
  private readonly http = inject(HttpClient);
  private readonly config = inject(ApiConfiguration);
  private get base(): string { return `${this.config.chatbotBaseUrl}/ai-ready/media`; }
  capabilities() {return this.http.get<MediaCapabilities>(`${this.base}/configuracao`);}
  generate(prompt:string, kind:MediaKind) {return this.http.post(`${this.base}/${kind==='diagram'?'diagrama':'imagem'}`, {prompt}, {responseType:'blob'});}
  transcribe(file:File) {const data = new FormData(); data.append('file',file,file.name); return this.http.post<{text:string}>(`${this.base}/transcrever`,data);}
}
