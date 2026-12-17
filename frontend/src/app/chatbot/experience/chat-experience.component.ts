/** Nova experiência experimental: usa os mesmos contratos do hub clássico. */
import { CommonModule } from '@angular/common';
import { Component, ElementRef, ViewChild, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';
import { firstValueFrom } from 'rxjs';
import { AiReadyApiService } from '../core/ai-ready-api.service';
import { AiReadyConfiguration, ChatMode, SqlQueryResult, WorkflowBatchStatus } from '../core/contracts';
import { CHAT_REFERENCE_OPTIONS, buildContextualChatPrompt } from '../core/chat-context';
import { ChatSessionService } from './chat-session.service';
import { ChatMediaApiService, MediaCapabilities } from './chat-media-api.service';
import { ChatIconComponent } from './chat-icon.component';
import { ExperienceMessage, Thread, matchesThread } from './chat-history';

@Component({selector:'app-chat-experience', standalone:true, imports:[CommonModule, FormsModule, RouterLink, ChatIconComponent], templateUrl:'./chat-experience.component.html', styleUrl:'./chat-experience.component.scss'})
export class ChatExperienceComponent {
  private readonly api = inject(AiReadyApiService);
  private readonly media = inject(ChatMediaApiService);
  readonly session = inject(ChatSessionService);
  readonly current = this.session.current;
  readonly config = signal<AiReadyConfiguration | null>(null);
  readonly mediaConfig = signal<MediaCapabilities>({diagram:false,image:false,transcription:false});
  readonly checking = signal(false);
  readonly configError = signal('');
  readonly sidebarOpen = signal(typeof window === 'undefined' || window.innerWidth > 760);
  readonly sidebarWidth = signal(280);
  readonly searchOpen = signal(false);
  readonly search = signal('');
  readonly menuOpen = signal(false);
  readonly menuPosition = signal({left:16,bottom:80});
  readonly chartIds = signal<string[]>([]);
  readonly exporting = signal(false);
  readonly batchProgress = signal<WorkflowBatchStatus | null>(null);
  readonly batchToken = signal('');
  readonly batchCancelling = signal(false);
  readonly renameId = signal('');
  readonly renameDraft = signal('');
  readonly references = CHAT_REFERENCE_OPTIONS;
  readonly suggestions = [{icon:'chat', label:'Resumir uma petição', prompt:'Faça um resumo da petição inicial.'},{icon:'table',label:'Consultar processos',prompt:'Quantos processos relacionados a cartão de crédito existem?'},{icon:'file',label:'Analisar documentos',prompt:'Quais são os principais fatos e decisões nos documentos?'},{icon:'image',label:'Criar um diagrama',prompt:'Crie um diagrama ilustrativo das etapas de análise de um processo.'}];
  readonly filtered = computed(()=>this.session.threads().filter(t=>matchesThread(t,this.search())).sort((a,b)=>b.updatedAt-a.updatedAt));
  @ViewChild('messageScroll') private messageScroll?: ElementRef<HTMLElement>;
  @ViewChild('searchField') private searchField?: ElementRef<HTMLInputElement>;

  constructor() { if (!this.current()) this.session.create('auto'); void this.refresh(); }

  async refresh(): Promise<void> {
    if (this.checking()) return;
    this.checking.set(true); this.configError.set('');
    try {
      const [health, config] = await Promise.all([firstValueFrom(this.api.health()),firstValueFrom(this.api.configuration())]);
      if (health.status !== 'ok' || health.versao_api !== '3.0.0') throw new Error('Versão da API incompatível.');
      this.config.set(config);
      const t = this.current();
      if (t && !t.messages.length && t.mode==='auto' && !config.chat_sql_configurado && config.chat_qa_configurado) this.patch({mode:'corporativo'});
    } catch {this.config.set(null);this.configError.set('Não foi possível verificar a API do chatbot.');}
    try {this.mediaConfig.set(await firstValueFrom(this.media.capabilities()));}
    catch {this.mediaConfig.set({diagram:false,image:false,transcription:false});}
    finally {this.checking.set(false);}
  }
  patch(change:Partial<Thread>):void { const t=this.current(); if(t) this.session.patch(t.id,change); }
  create():void {if(this.session.busy())return;this.session.create(this.config()?.chat_sql_configurado?'auto':'corporativo');this.search.set('');this.menuOpen.set(false);this.mobileClose();}
  select(id:string):void {if(this.session.busy())return;this.session.select(id);this.menuOpen.set(false);this.mobileClose();this.scroll();}
  /** Renomeia somente o título local, inclusive antes da primeira mensagem. */
  beginRename(thread:Thread):void {if(this.session.busy())return;this.renameId.set(thread.id);this.renameDraft.set(thread.title);}
  saveRename():void {
    const title=this.renameDraft().trim().replace(/\s+/g,' ');
    if(!title||title.length>100){this.session.error.set('Informe um título de 1 a 100 caracteres.');return;}
    this.session.patch(this.renameId(),{title,customTitle:true});this.renameId.set('');this.renameDraft.set('');this.session.error.set('');
  }
  cancelRename():void {this.renameId.set('');this.renameDraft.set('');}
  async remove(id:string):Promise<void> {
    if(this.session.busy() || !window.confirm('Excluir esta conversa e suas referências da sessão?'))return;
    const t=this.session.remove(id);
    if(t?.batchPending){try{await firstValueFrom(this.api.cancelWorkflowBatch(t.batchPending.token));}catch{/* Lote pode ter expirado. */}}
    if(t?.workspace) await this.discard(t.workspace.workspace_id);
    if(!this.current())this.create();
  }
  async clearHistory():Promise<void> {
    if(this.session.busy() || !window.confirm('Excluir todo o histórico e liberar os anexos desta sessão?'))return;
    const threads=this.session.threads();
    for(const t of threads)this.session.remove(t.id);
    this.create();
    for(const t of threads){if(t.batchPending){try{await firstValueFrom(this.api.cancelWorkflowBatch(t.batchPending.token));}catch{/* Lote pode ter expirado. */}}if(t.workspace)await this.discard(t.workspace.workspace_id);}
  }
  private mobileClose():void {if(window.innerWidth<=760)this.sidebarOpen.set(false);}
  toggleSearch():void {this.sidebarOpen.set(true);this.searchOpen.update(v=>!v);if(this.searchOpen())setTimeout(()=>this.searchField?.nativeElement.focus());else this.search.set('');}
  resize(event:PointerEvent):void {
    if(window.innerWidth<=760)return;
    event.preventDefault(); const handle=event.currentTarget as HTMLElement; const start=event.clientX, width=this.sidebarWidth();
    handle.setPointerCapture(event.pointerId);
    const move=(e:PointerEvent)=>this.setWidth(width+e.clientX-start);
    const stop=()=>{handle.removeEventListener('pointermove',move);handle.removeEventListener('pointerup',stop);handle.removeEventListener('pointercancel',stop);handle.removeEventListener('lostpointercapture',stop);};
    handle.addEventListener('pointermove',move);handle.addEventListener('pointerup',stop);handle.addEventListener('pointercancel',stop);handle.addEventListener('lostpointercapture',stop);
  }
  setWidth(value:number):void {this.sidebarWidth.set(Math.min(460,Math.max(220,Math.min(value,window.innerWidth-340))));}
  resizeKey(event:KeyboardEvent):void {if(event.key==='ArrowLeft'||event.key==='ArrowRight'){event.preventDefault();this.setWidth(this.sidebarWidth()+(event.key==='ArrowLeft'?-16:16));}}
  suggest(item:{icon:string;prompt:string}):void {this.patch({draft:item.prompt,task:item.icon==='image'?'diagram':'chat',...(item.icon==='image'?{batchInput:undefined}:{})});}
  toggleMenu(event:MouseEvent):void {
    if(this.menuOpen()){this.menuOpen.set(false);return;}
    const button=event.currentTarget as HTMLElement, rect=button.getBoundingClientRect();
    this.menuPosition.set({left:Math.max(8,Math.min(rect.left,window.innerWidth-330)),bottom:Math.max(8,window.innerHeight-rect.top+8)});
    this.menuOpen.set(true);
  }
  setTask(task:Thread['task']):void {this.patch({task,batchInput:undefined});this.menuOpen.set(false);this.session.error.set('');}
  setMode(mode:ChatMode):void {this.patch({mode});this.session.error.set('');}
  private scroll():void {setTimeout(()=>{const el=this.messageScroll?.nativeElement;if(el)el.scrollTop=el.scrollHeight;});}
  private message(error:unknown, fallback:string):string {
    // Usa mensagens sanitizadas do backend, sem imprimir payloads ou credenciais.
    const e=error as {error?:{message?:unknown}};return typeof e?.error?.message==='string'?e.error.message:fallback;
  }
  private append(t:Thread, message:Omit<ExperienceMessage,'id'>):void {this.session.append(t.id,{...message,id:this.session.id()});this.scroll();}
  private async discard(id:string):Promise<void> {try{await firstValueFrom(this.api.discard(id));}catch{this.session.error.set('Não foi possível liberar o contexto remoto imediatamente. Ele expira conforme a configuração do servidor.');}}
  private selectedFiles(event:Event):File[]{const input=event.target as HTMLInputElement;const files=Array.from(input.files??[]);input.value='';this.menuOpen.set(false);return files;}

  async uploadList(event:Event):Promise<void> {
    const file=this.selectedFiles(event)[0],t=this.current();if(!file||!t||this.session.busy())return;
    if(t.batchInput){this.session.error.set('Remova a planilha do workflow antes de ativar uma lista SQL.');return;}
    if(t.pdfs.length){this.session.error.set('Remova os PDFs antes de ativar uma lista SQL.');return;}
    if(!/\.(csv|xlsx)$/i.test(file.name)||!file.size||file.size>5*1024*1024){this.session.error.set('Selecione um CSV ou XLSX de até 5 MB.');return;}
    this.session.busy.set(true);this.session.error.set('');
    try {const preview=await firstValueFrom(this.api.validateProcessList(file,t.listType));this.session.patch(t.id,{list:{file,preview},mode:'dados',task:'chat'});}
    catch(e){this.session.error.set(this.message(e,'Lista não ativada. Confira o cabeçalho e o mapeamento.'));}
    finally{this.session.busy.set(false);}
  }
  /** Seleciona a planilha do workflow, sem ativar a consulta SQL. */
  uploadBatch(event:Event):void {
    const file=this.selectedFiles(event)[0],t=this.current();if(!file||!t||this.session.busy()||t.batchPending)return;
    if(t.list||t.pdfs.length||t.audio){this.session.error.set('Remova os outros anexos antes de executar um workflow em lote.');return;}
    if(!/\.(xlsx|csv)$/i.test(file.name)||!file.size||file.size>5*1024*1024){this.session.error.set('Selecione uma planilha XLSX ou CSV de até 5 MB.');return;}
    this.patch({batchInput:file,task:'chat',mode:'corporativo'});this.session.error.set('');
  }
  removeBatch():void {if(!this.session.busy()&&!this.current()?.batchPending){this.patch({batchInput:undefined});this.session.error.set('');}}
  async cancelBatch():Promise<void> {
    const token=this.batchToken();if(!token||this.batchCancelling())return;
    this.batchCancelling.set(true);
    try{await firstValueFrom(this.api.cancelWorkflowBatch(token));}
    catch(e){this.session.error.set(this.message(e,'Não foi possível solicitar o cancelamento.'));this.batchCancelling.set(false);}
  }
  private async runBatch(t:Thread, question:string):Promise<void> {
    const file=t.batchInput;if(!file)return;
    this.session.busy.set(true);this.session.error.set('');this.batchProgress.set(null);this.batchCancelling.set(false);
    this.session.patch(t.id,{draft:''});this.append(t,{role:'user',content:question,reference:'Workflow em lote: '+file.name});
    try {
      const started=await firstValueFrom(this.api.startWorkflowBatch(file,question));
      this.session.patch(t.id,{batchPending:{token:started.token,question}});
      await this.collectBatch(t,started.token,started);
    }catch(e){
      if(!this.session.threads().find(x=>x.id===t.id)?.batchPending)this.session.patch(t.id,{draft:question});
      this.session.error.set(this.message(e,'Não foi possível iniciar ou recuperar o lote. Se iniciado, não reenvie sem conferir.'));
    }finally{this.finishBatch();}
  }
  /** Permite recuperar progresso e resultado após falha temporária de rede na mesma aba. */
  async resumeBatch(t:Thread):Promise<void>{
    const pending=t.batchPending;if(!pending||this.session.busy())return;
    this.session.busy.set(true);this.session.error.set('');this.batchProgress.set(null);this.batchCancelling.set(false);
    try{await this.collectBatch(t,pending.token,await firstValueFrom(this.api.workflowBatchStatus(pending.token)));}
    catch(e){
      const status=(e as {status?:number})?.status;
      if(status===404){this.session.patch(t.id,{batchPending:undefined,draft:pending.question});}
      this.session.error.set(this.message(e,'Não foi possível recuperar o lote. Confira a conexão ou a expiração.'));
    }finally{this.finishBatch();}
  }
  private async collectBatch(t:Thread, token:string, initial:WorkflowBatchStatus):Promise<void>{
    this.batchToken.set(token);let status=initial;this.batchProgress.set(status);
    // Consultas curtas de progresso evitam uma requisição HTTP aberta durante todas as chamadas à Bridge.
    let consecutiveFailures=0;
    while(status.status==='processando'){
      await new Promise<void>(resolve=>setTimeout(resolve,1500));
      try{status=await firstValueFrom(this.api.workflowBatchStatus(token));this.batchProgress.set(status);consecutiveFailures=0;}
      catch(e){if(++consecutiveFailures>=5)throw e;}
    }
    if(status.status==='falhou'){
      this.session.patch(t.id,{batchPending:undefined});
      throw new Error('O servidor não conseguiu gerar o Excel do lote.');
    }
    const blob=await firstValueFrom(this.api.downloadWorkflowBatch(token));
    if(!blob.size||!blob.type.includes('spreadsheetml'))throw new Error('Excel não retornado.');
    this.append(t,{role:'assistant',content:`Lote finalizado: ${status.total} GCPJs únicos, ${status.respondidos} respondidos, ${status.revisar} para revisão, ${status.erros} com erro e ${status.nao_processados} não processados. ${status.duplicados} duplicados removidos.`,batchFile:{url:URL.createObjectURL(blob),name:'resultado_workflow_gcpj.xlsx'},warning:'Confira a planilha e as fontes. O GCPJ declarado pelo agente não comprova recuperação correta dos autos.'});
    this.session.patch(t.id,{batchInput:undefined,batchPending:undefined});
  }
  private finishBatch():void{this.batchToken.set('');this.batchProgress.set(null);this.batchCancelling.set(false);this.session.busy.set(false);this.scroll();}
  removeList():void {if(!this.session.busy()){this.patch({list:undefined});this.session.error.set('');}}
  async uploadPdfs(event:Event):Promise<void> {
    const files=this.selectedFiles(event), t=this.current(), config=this.config();if(!files.length||!t||this.session.busy())return;
    if(t.batchInput){this.session.error.set('Remova a planilha do workflow antes de anexar PDFs.');return;}
    if(t.list){this.session.error.set('Remova a lista SQL antes de anexar PDFs.');return;}
    if(!config){this.session.error.set('Verifique a API antes de anexar PDFs.');return;}
    const combined=[...t.pdfs,...files.filter(f=>!t.pdfs.some(x=>x.name===f.name&&x.size===f.size&&x.lastModified===f.lastModified))];
    if(combined.length>config.limite_arquivos||combined.some(f=>!/\.pdf$/i.test(f.name)||!f.size||f.size>config.limite_mb_por_arquivo*1024*1024)||combined.reduce((n,f)=>n+f.size,0)>config.limite_total_mb*1024*1024){this.session.error.set('PDFs inválidos ou acima dos limites informados pela API.');return;}
    await this.replacePdfs(t,combined);
  }
  removePdf(t:Thread,file:File):void {void this.replacePdfs(t,t.pdfs.filter(x=>x!==file));}
  async replacePdfs(t:Thread, pdfs:File[], area=t.area):Promise<void> {
    if(this.session.busy())return;this.session.busy.set(true);this.session.error.set('');
    this.session.patch(t.id,{pdfs,area,workspace:undefined,task:'chat'});
    try{if(t.workspace)await this.discard(t.workspace.workspace_id);}finally{this.session.busy.set(false);}
  }
  uploadAudio(event:Event):void {
    const file=this.selectedFiles(event)[0],t=this.current();if(!file||!t||this.session.busy())return;
    if(t.batchInput){this.session.error.set('Remova a planilha do workflow antes de anexar áudio.');return;}
    if(!/\.(mp3|wav|m4a|ogg|webm|flac|aac|mp4)$/i.test(file.name)||!file.size||file.size>20*1024*1024){this.session.error.set('Escolha um áudio compatível de até 20 MB.');return;}
    if(t.audio)URL.revokeObjectURL(t.audio.url);
    this.patch({audio:{file,url:URL.createObjectURL(file)}});this.session.error.set('');
  }
  removeAudio():void {const t=this.current();if(t?.audio&&!this.session.busy()){URL.revokeObjectURL(t.audio.url);this.patch({audio:undefined});}}
  async transcribe():Promise<void> {
    const t=this.current();if(!t?.audio||!this.mediaConfig().transcription||this.session.busy())return;
    this.session.busy.set(true);this.session.error.set('');this.append(t,{role:'user',content:'Transcrever áudio: '+t.audio.file.name});
    try{const result=await firstValueFrom(this.media.transcribe(t.audio.file));this.append(t,{role:'assistant',content:result.text,warning:'Transcrição automática: confira o áudio original antes de utilizar.'});}
    catch(e){this.session.error.set(this.message(e,'Não foi possível transcrever o áudio.'));this.append(t,{role:'assistant',content:'A transcrição não foi concluída.'});}
    finally{this.session.busy.set(false);}
  }
  canSend(t:Thread):boolean {
    if(this.session.busy()||t.batchPending||!t.draft.trim())return false;
    if(t.batchInput)return !!this.config()?.chat_qa_configurado&&t.draft.trim().length>=2&&t.draft.length<=8000;
    if(t.task==='diagram')return this.mediaConfig().diagram&&t.draft.trim().length>=3&&t.draft.length<=2000;
    if(t.task==='image')return this.mediaConfig().image&&t.draft.trim().length>=3&&t.draft.length<=2000;
    const c=this.config();if(!c||t.draft.trim().length<2)return false;
    if(t.pdfs.length)return c.geracao_texto_configurada&&t.draft.length<=1600;
    if(t.draft.length>8000)return false;
    if(t.list||t.mode==='dados')return !!c.chat_sql_configurado;
    if(t.mode==='corporativo'||(t.mode==='auto'&&t.referenceValue.trim()))return c.chat_qa_configurado;
    return !!c.chat_sql_configurado;
  }
  async send():Promise<void> {
    const t=this.current();if(!t||!this.canSend(t))return;
    const question=t.draft.trim();if(t.batchInput){await this.runBatch(t,question);return;}let prompt=question;const ref=t.task==='chat'&&!t.list&&!t.pdfs.length&&t.mode!=='dados'?t.referenceValue.trim():'';
    try{if(t.task==='chat'&&!t.pdfs.length)prompt=buildContextualChatPrompt(question,t.referenceType,ref);}catch(e){this.session.error.set(e instanceof Error?e.message:'Referência inválida.');return;}
    const reference= t.task!=='chat'?undefined:t.list?`Lista: ${t.list.file.name} (${t.list.preview.enviados} IDs)`:t.pdfs.length?`PDFs: ${t.pdfs.map(f=>f.name).join(', ')}`:ref?`${this.references.find(r=>r.value===t.referenceType)?.label}: ${ref}`:undefined;
    this.session.error.set('');this.session.busy.set(true);this.session.patch(t.id,{draft:'',task:'chat'});this.append(t,{role:'user',content:question,reference});
    try {
      if(t.task!=='chat'){
        const blob=await firstValueFrom(this.media.generate(question,t.task));
        const expected=t.task==='diagram'?'image/svg+xml':'image/png';if(blob.type!==expected)throw new Error('Formato de imagem inesperado.');
        this.append(t,{role:'assistant',content:t.task==='diagram'?'Diagrama ilustrativo gerado.':'Imagem gerada pelo provedor corporativo.',image:{url:URL.createObjectURL(blob),name:t.task==='diagram'?'diagrama.svg':'imagem.png',alt:question},warning:'Conteúdo gerado por IA. Não constitui evidência documental.'});
      } else if(t.pdfs.length){
        let workspace=t.workspace;
        if(!workspace){workspace=await firstValueFrom(this.api.analyze(t.pdfs,t.area));this.session.patch(t.id,{workspace});}
        const response=await firstValueFrom(this.api.askDocuments(workspace.workspace_id,question));
        this.append(t,{role:'assistant',content:response.resposta,warning:response.aviso,sources:response.fontes});
      }else{
        const mode:ChatMode=t.list?'dados':t.mode==='auto'&&ref?'corporativo':t.mode;
        const response=await firstValueFrom(t.list?this.api.chatWithList(prompt,t.list.file,t.list.preview.tipo):this.api.chat(prompt,mode));
        const messageId=this.session.id();
        this.session.append(t.id,{id:messageId,role:'assistant',content:response.resposta,result:response.consulta??undefined,warning:response.aviso});
        if(response.consulta&&/gr[aá]fico|visualiza[cç][aã]o/i.test(question)&&this.chartData(response.consulta).length)this.chartIds.update(ids=>[...ids,messageId]);
      }
    }catch(e){this.session.error.set(this.message(e,'Não foi possível concluir a solicitação. Confira a configuração e tente novamente.'));this.append(t,{role:'assistant',content:'Não foi possível concluir a solicitação.'});}
    finally{this.session.busy.set(false);this.scroll();}
  }
  async analyzePdfs():Promise<void>{
    const t=this.current();if(!t?.pdfs.length||!this.config()?.geracao_texto_configurada||this.session.busy())return;
    this.session.busy.set(true);this.session.error.set('');this.append(t,{role:'user',content:'Analisar documentos do processo',reference:t.pdfs.map(f=>f.name).join(', ')});
    try{const result=t.workspace??await firstValueFrom(this.api.analyze(t.pdfs,t.area));this.session.patch(t.id,{workspace:result});this.append(t,{role:'assistant',content:result.processo.resumo,warning:result.aviso});}
    catch(e){this.session.error.set(this.message(e,'Não foi possível analisar os documentos.'));this.append(t,{role:'assistant',content:'A análise não foi concluída.'});}
    finally{this.session.busy.set(false);}
  }
  async illustrate(message:ExperienceMessage):Promise<void> {
    const t=this.current();if(!t||this.session.busy()||!this.mediaConfig().diagram||message.image||message.content.length>1800)return;
    // A ilustração é uma ação explícita; não transmite automaticamente o resultado da consulta à IA.
    this.session.busy.set(true);this.session.error.set('');this.menuOpen.set(false);
    try{const blob=await firstValueFrom(this.media.generate('Ilustre esta resposta sem acrescentar fatos: '+message.content,'diagram'));
      if(blob.type!=='image/svg+xml')throw new Error('Formato inválido.');
      const latest=this.session.threads().find(x=>x.id===t.id);
      if(latest)this.session.patch(t.id,{messages:latest.messages.map(m=>m.id===message.id?{...m,image:{url:URL.createObjectURL(blob),name:'diagrama_resposta.svg',alt:'Diagrama ilustrativo da resposta'}}:m)});
    }catch(e){this.session.error.set(this.message(e,'Não foi possível ilustrar a resposta.'));}finally{this.session.busy.set(false);}
  }
  async export(result:SqlQueryResult):Promise<void>{
    if(this.exporting())return;this.exporting.set(true);
    try{const blob=await firstValueFrom(this.api.exportResult(result));const url=URL.createObjectURL(blob);this.download(url,'resultado_consulta.xlsx');setTimeout(()=>URL.revokeObjectURL(url),1000);}
    catch(e){this.session.error.set(this.message(e,'Não foi possível exportar o Excel.'));}finally{this.exporting.set(false);}
  }
  download(url:string,name:string):void{const link=document.createElement('a');link.href=url;link.download=name;document.body.appendChild(link);link.click();link.remove();}
  async copy(text:string):Promise<void>{try{await navigator.clipboard.writeText(text);}catch{this.session.error.set('Não foi possível copiar. Selecione o texto manualmente.');}}
  keydown(event:KeyboardEvent):void{if(event.key==='Enter'&&!event.shiftKey&&!event.isComposing){event.preventDefault();void this.send();}}
  /** Exibe gráfico somente para dados tabulares adequados; não calcula valores com a IA. */
  chartData(result:SqlQueryResult):{label:string;value:number;percent:number}[]{
    if(result.colunas.length!==2||!result.linhas.length||result.linhas.length>20||!result.linhas.every(r=>r.length===2&&typeof r[1]==='number'&&Number.isFinite(r[1])&&r[1]>=0))return [];
    const max=Math.max(...result.linhas.map(r=>Number(r[1])),1);
    return result.linhas.map(r=>({label:String(r[0]??'Não informado'),value:Number(r[1]),percent:Number(r[1])/max*100}));
  }
  toggleChart(id:string):void{this.chartIds.update(ids=>ids.includes(id)?ids.filter(x=>x!==id):[...ids,id]);}
}
