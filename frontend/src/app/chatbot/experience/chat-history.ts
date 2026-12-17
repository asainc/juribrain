/** Tipos e pesquisa pura: normaliza identificadores sem alterar os dados originais. */
import type { ChatMode, ProcessListPreview, ProcessListType, ProcessWorkspaceResponse, SqlQueryResult, DocketSearchHit } from '../core/contracts';
import type { ChatReferenceType } from '../core/chat-context';

export type MediaKind = 'diagram' | 'image';
export type ChatImage = {url: string; name: string; alt: string};
export type ExperienceMessage = {
  id: string; role: 'user' | 'assistant'; content: string; reference?: string;
  batchFile?: {url:string; name:string}; result?: SqlQueryResult; warning?: string; sources?: DocketSearchHit[]; image?: ChatImage;
};
export type Thread = {
  id: string; title: string; customTitle?: boolean; updatedAt: number; messages: ExperienceMessage[]; draft: string;
  mode: ChatMode; referenceType: ChatReferenceType; referenceValue: string; listType: ProcessListType;
  list?: {file: File; preview: ProcessListPreview}; pdfs: File[]; area: 'civel' | 'trabalhista';
  batchInput?: File; batchPending?: {token:string; question:string}; workspace?: ProcessWorkspaceResponse; audio?: {file: File; url: string}; task: 'chat' | MediaKind;
};

/** Mantém a formatação original para exibição e permite pesquisar CNJ sem pontuação. */
export function matchesThread(thread: Pick<Thread, 'title' | 'referenceValue' | 'messages'>, query: string): boolean {
  const normalize = (text: string) => text.normalize('NFD').replace(/\p{M}/gu, '').toLocaleLowerCase('pt-BR');
  const needle = normalize(query.trim());
  if (!needle) return true;
  const fields = [thread.title, thread.referenceValue, ...thread.messages.flatMap(m => [m.content, m.reference ?? '', ...((m.result?.linhas ?? []).flat().map(v => String(v ?? '')))])];
  const compact = (value: string) => value.replace(/[.\-/:_\s]/g, '');
  // Não concatena campos ou mensagens, para não criar identificadores artificiais.
  return fields.some(value => {
    const text = normalize(value);
    if (text.includes(needle)) return true;
    const id = compact(needle);
    return /\d/.test(id) && /^[a-z0-9]+$/.test(id) && text.split(/[^a-z0-9.\-/:_]+/).some(token => compact(token).includes(id));
  });
}

export function newThread(id: string, mode: ChatMode, now = Date.now()): Thread {
  return {id, title: 'Nova conversa', updatedAt: now, messages: [], draft: '', mode, referenceType: 'gcpj', referenceValue: '', listType: 'processo_id', pdfs: [], area: 'civel', task: 'chat'};
}

/** Usa a primeira pergunta como título sem uma chamada adicional à IA. */
export function threadTitle(question: string): string {
  return question.trim().replace(/\s+/g, ' ').slice(0, 70) || 'Nova conversa';
}
