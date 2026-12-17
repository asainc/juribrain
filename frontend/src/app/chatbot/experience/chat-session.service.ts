/** Histórico isolado em memória da aba; não grava dados jurídicos em localStorage. */
import { Injectable, computed, signal } from '@angular/core';
import { ChatMode } from '../core/contracts';
import { ExperienceMessage, Thread, newThread, threadTitle } from './chat-history';

@Injectable({providedIn:'root'})
export class ChatSessionService {
  readonly threads = signal<Thread[]>([]);
  readonly selectedId = signal('');
  readonly current = computed(() => this.threads().find(t => t.id === this.selectedId()));
  readonly busy = signal(false);
  readonly error = signal('');
  private counter = 0;
  /** IDs locais não são identificadores processuais nem credenciais. */
  id(): string { return `${Date.now()}-${++this.counter}`; }
  create(mode: ChatMode): void {
    const thread = newThread(this.id(), mode);
    this.threads.update(items => [thread, ...items]);
    this.selectedId.set(thread.id);
    this.error.set('');
  }
  patch(id: string, change: Partial<Thread>): void {
    this.threads.update(items => items.map(t => t.id === id ? {...t, ...change} : t));
  }
  append(id: string, message: ExperienceMessage): void {
    this.threads.update(items => items.map(t => t.id === id ? {...t, updatedAt:Date.now(), title: !t.customTitle && t.messages.length === 0 && message.role === 'user' ? threadTitle(message.content) : t.title, messages:[...t.messages, message]} : t));
  }
  select(id: string): void { if (!this.busy() && this.threads().some(t=>t.id===id)) { this.selectedId.set(id); this.error.set(''); } }
  remove(id: string): Thread | undefined {
    if (this.busy()) return undefined;
    const thread = this.threads().find(t => t.id === id);
    if (!thread) return undefined;
    for (const message of thread.messages) {
      if (message.image) URL.revokeObjectURL(message.image.url);
      if (message.batchFile) URL.revokeObjectURL(message.batchFile.url);
    }
    if (thread.audio) URL.revokeObjectURL(thread.audio.url);
    this.threads.update(items=>items.filter(t=>t.id!==id));
    if (this.selectedId() === id) this.selectedId.set(this.threads()[0]?.id ?? '');
    return thread;
  }
}
