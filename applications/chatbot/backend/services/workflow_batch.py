"""Execução em lote da Bridge com isolamento por GCPJ e exportação auditável."""
from __future__ import annotations

import io
import json
import logging
import secrets
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from threading import RLock, Event, Timer
from time import monotonic

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from ..analytics.process_scope import ProcessScope
from ..errors import ServiceError

logger = logging.getLogger('ai_ready')
MAX_FIELDS = 50
MAX_ANSWER = 32767
MAX_ROW_TEXT = 64000
TTL_SECONDS = 3600
MAX_COMPLETED = 4


def workflow_question(gcpj: str, prompt: str) -> str:
    """Cria uma chamada independente, com o identificador fixo fora do pedido."""
    return ('Execute exclusivamente a consulta do gcpj indicado no JSON abaixo. '
            'Não use outro processo, mesmo que o pedido contenha outro identificador. '
            'Não invente informações; sinalize ausência com null. '
            'Responda somente JSON no formato {"gcpj":"identificador exato",'
            '"dados":{"nome_do_campo":"valor"}}. Use nomes de campos consistentes com o pedido. '
            'Inclua referências de origem se disponíveis e não alegue confirmação sem evidência.\n'
            + json.dumps({'gcpj': gcpj, 'pedido': prompt}, ensure_ascii=False))


def _safe_text(value):
    """Mantém conteúdo como texto literal; sinaliza eventual redução de comprimento."""
    text = ILLEGAL_CHARACTERS_RE.sub('�', value)
    return text if len(text) <= MAX_ANSWER else text[:MAX_ANSWER - 22] + ' [texto truncado]'


def _parse_answer(gcpj: str, answer: str) -> dict:
    """Valida o identificador declarado e preserva respostas não estruturadas para revisão."""
    row = {'gcpj': gcpj, 'status': 'revisar', 'observacao': '', 'dados': {}, 'resposta': ''}
    raw = answer.strip()
    candidate = raw[7:-3].strip() if raw.startswith('```json') and raw.endswith('```') else raw
    try:
        if len(raw) > 250000:
            raise ValueError('Resposta acima do limite de leitura.')
        payload = json.loads(candidate, parse_constant=lambda _: (_ for _ in ()).throw(ValueError('Número não finito')))
    except (ValueError, RecursionError):
        row.update(observacao='Resposta sem JSON válido; GCPJ não confirmado. Confira a resposta bruta.', resposta=_safe_text(raw))
        return row
    if not isinstance(payload, dict) or payload.get('gcpj') != gcpj:
        row['observacao'] = 'GCPJ ausente ou diferente do solicitado. Dados não exportados.'
        return row
    data = payload.get('dados')
    if not isinstance(data, dict) or not data or len(data) > MAX_FIELDS or any(not key.strip() or len(key) > 120 or ILLEGAL_CHARACTERS_RE.search(key) for key in data):
        row.update(observacao='Estrutura de campos inválida; revise a resposta bruta.', resposta=_safe_text(raw))
        return row
    fields = {}
    reduced = False
    remaining = MAX_ROW_TEXT
    for key, value in data.items():
        if value is None:
            fields[key] = None
        else:
            # Identificadores longos, valores e expressões nunca viram fórmulas Excel.
            text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, allow_nan=False)
            available = min(MAX_ANSWER, remaining)
            if len(text) > available:
                text_to_store = (text[:max(0, available - 18)] + ' [texto truncado]') if available >= 18 else ''
            else:
                text_to_store = text
            fields[key] = _safe_text(text_to_store)
            remaining = max(0, remaining - len(fields[key]))
            reduced |= fields[key] != text
    row.update(status='revisar' if reduced else 'respondido', dados=fields,
               observacao='Texto reduzido ou caracteres incompatíveis substituídos; confira a fonte.' if reduced else 'GCPJ declarado coincide; conteúdo não verificado nos autos.')
    return row


def build_workbook(rows: list[dict], prompt: str, scope: ProcessScope) -> bytes:
    """Cria uma linha por identificador único e colunas dinâmicas por campo extraído."""
    workbook = Workbook()
    try:
        sheet = workbook.active
        sheet.title = 'Resultados'
        meta = workbook.create_sheet('Execucao')
        # Limita largura da tabela; campos extras vão para outra aba em formato longo.
        keys = list(dict.fromkeys(key for row in rows for key in row['dados']))[:MAX_FIELDS]
        headers = ['GCPJ', 'Status', 'Observação', *[f'Dado: {key}' for key in keys], 'Resposta bruta para revisão']
        def fill(target, values):
            for i, row in enumerate(values, 1):
                for j, value in enumerate(row, 1):
                    cell = target.cell(i, j)
                    if isinstance(value, str):
                        cell.value = _safe_text(value)
                        cell.data_type = 's'
                    else:
                        cell.value = value
                    cell.alignment = Alignment(vertical='top', wrap_text=True)
                    if i == 1:
                        cell.fill = PatternFill('solid', fgColor='CC092F')
                        cell.font = Font(color='FFFFFF', bold=True)
                target.row_dimensions[i].height = 30 if i > 1 else 24
            for j in range(1, len(values[0]) + 1):
                target.column_dimensions[get_column_letter(j)].width = 24 if j < 3 else 48
            target.freeze_panes = 'B2'
        output = [headers]
        additional = [['GCPJ', 'Campo', 'Valor']]
        for row in rows:
            additional.extend([row['gcpj'], key, value] for key, value in row['dados'].items() if key not in keys)
            output.append([row['gcpj'], row['status'], row['observacao'], *[row['dados'].get(key) for key in keys], row['resposta']])
        fill(sheet, output)
        sheet.auto_filter.ref = sheet.dimensions
        if len(additional) > 1:
            extra_sheet = workbook.create_sheet('Campos adicionais')
            fill(extra_sheet, additional)
            extra_sheet.auto_filter.ref = extra_sheet.dimensions
        fill(meta, [['Campo', 'Valor'], ['Prompt', prompt], ['SHA-256 arquivo', scope.digest],
                    ['GCPJs únicos', len(scope.ids)], ['Duplicados removidos', scope.duplicates],
                    ['Regra', 'Uma chamada por GCPJ único; sem tentativa automática adicional.'],
                    ['Validação', 'O identificador declarado pelo workflow foi comparado; não é prova de recuperação dos autos. Revise as fontes.'],
                    ['Status', 'respondido: JSON válido; revisar: conteúdo ou formato requer conferência; erro: falha técnica; não processado: cancelado ou limite de tempo.']])
        buffer = io.BytesIO()
        workbook.save(buffer)
        return buffer.getvalue()
    finally:
        workbook.close()


@dataclass
class BatchJob:
    """Estado mínimo em memória, acessível por capacidade aleatória não persistida."""
    total: int
    duplicates: int
    processed: int = 0
    answered: int = 0
    review: int = 0
    failed: int = 0
    skipped: int = 0
    status: str = 'processando'
    workbook: bytes | None = None
    finished_at: float | None = None
    cancel: Event = field(default_factory=Event)
    expiry_timer: Timer | None = None

    def snapshot(self):
        return {'total': self.total, 'duplicados': self.duplicates, 'processados': self.processed,
                'respondidos': self.answered, 'revisar': self.review, 'erros': self.failed,
                'nao_processados': self.skipped, 'status': self.status}


class WorkflowBatchStore:
    """Um lote ativo por processo: limita concorrência e mantém o XLSX fora do disco."""

    def __init__(self):
        self._jobs: dict[str, BatchJob] = {}
        self._lock = RLock()
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='chatbot-batch')

    def _purge(self):
        now = monotonic()
        for token, job in list(self._jobs.items()):
            if job.finished_at is not None and now - job.finished_at >= TTL_SECONDS:
                self._drop(token)

    def _drop(self, token):
        job = self._jobs.pop(token, None)
        if job and job.expiry_timer:
            job.expiry_timer.cancel()

    def _expire(self, token):
        with self._lock:
            self._drop(token)

    def start(self, scope: ProcessScope, prompt: str, bridge, max_ids: int, max_seconds: int):
        """Rejeita lote inválido antes de qualquer chamada corporativa."""
        if not bridge.qa_configured:
            raise ServiceError('Configure BRADESCO_QA_WORKFLOW_CODE antes de executar o lote.', 503, code='BATCH_NOT_CONFIGURED')
        if not 2 <= len(prompt.strip()) <= 8000 or not 1 <= len(scope.ids) <= max_ids or scope.kind != 'gcpj':
            raise ServiceError(f'Informe um prompt de 2 a 8.000 caracteres e até {max_ids} GCPJs únicos.', 422, code='BATCH_INVALID')
        with self._lock:
            self._purge()
            if any(job.finished_at is None for job in self._jobs.values()):
                raise ServiceError('Já existe um lote em execução neste servidor. Tente novamente após sua conclusão.', 429, code='BATCH_BUSY')
            completed = sorted(self._jobs, key=lambda token: self._jobs[token].finished_at or 0)
            while len(completed) >= MAX_COMPLETED:
                self._drop(completed.pop(0))
            token = secrets.token_urlsafe(32)
            job = BatchJob(len(scope.ids), scope.duplicates)
            self._jobs[token] = job
            self._executor.submit(self._run, token, job, scope, prompt.strip(), bridge, max_seconds)
            logger.info('workflow_batch_started total=%s duplicates=%s', job.total, job.duplicates)
            return {'token': token, **job.snapshot()}

    def _run(self, token, job, scope, prompt, bridge, max_seconds):
        """Continua após falhas individuais; não substitui um identificador por outro."""
        rows = []
        start = monotonic()
        try:
            for gcpj in scope.ids:
                if job.cancel.is_set() or monotonic() - start >= max_seconds:
                    row = {'gcpj': gcpj, 'status': 'não processado', 'observacao': 'Cancelamento ou limite de duração.', 'dados': {}, 'resposta': ''}
                else:
                    try:
                        answer = bridge.answer_question(workflow_question(gcpj, prompt))
                        row = _parse_answer(gcpj, answer)
                    except Exception as error:
                        # Não propaga mensagem externa, conteúdo da pergunta ou identificador.
                        code = getattr(error, 'code', '')
                        safe_code = code if isinstance(code, str) and code.startswith('bradesco_') and code.replace('_', '').isalnum() and len(code) <= 80 else 'BRIDGE_ERROR'
                        row = {'gcpj': gcpj, 'status': 'erro', 'observacao': f'Falha na chamada/estrutura do workflow ({safe_code}).', 'dados': {}, 'resposta': ''}
                        logger.warning('workflow_batch_item_failed type=%s', type(error).__name__)
                rows.append(row)
                with self._lock:
                    job.processed += 1
                    attr = {'respondido': 'answered', 'revisar': 'review', 'erro': 'failed', 'não processado': 'skipped'}[row['status']]
                    setattr(job, attr, getattr(job, attr) + 1)
            workbook = build_workbook(rows, prompt, scope)
            with self._lock:
                job.workbook = workbook
                job.status = 'concluido'
        except Exception as error:
            logger.error('workflow_batch_failed type=%s', type(error).__name__)
            with self._lock:
                job.status = 'falhou'
        finally:
            with self._lock:
                job.finished_at = monotonic()
                if token in self._jobs:
                    job.expiry_timer = Timer(TTL_SECONDS, self._expire, args=(token,))
                    job.expiry_timer.daemon = True
                    job.expiry_timer.start()
                logger.info('workflow_batch_finished status=%s processed=%s answered=%s review=%s failed=%s skipped=%s', job.status, job.processed, job.answered, job.review, job.failed, job.skipped)

    def _get(self, token):
        self._purge()
        job = self._jobs.get(token)
        if job is None:
            raise ServiceError('Lote indisponível ou expirado. Envie a planilha novamente.', 404, code='BATCH_NOT_FOUND')
        return job

    def status(self, token):
        with self._lock:
            return self._get(token).snapshot()

    def cancel(self, token):
        with self._lock:
            job = self._get(token)
            job.cancel.set()
            return job.snapshot()

    def download(self, token):
        with self._lock:
            job = self._get(token)
            if job.workbook is None:
                raise ServiceError('O Excel ainda não está disponível.', 409, code='BATCH_NOT_READY')
            return job.workbook

    def close(self):
        """Sinaliza parada e libera resultados; uma chamada externa já iniciada pode terminar."""
        with self._lock:
            for job in self._jobs.values():
                job.cancel.set()
            for token in list(self._jobs):
                self._drop(token)
        self._executor.shutdown(wait=False, cancel_futures=True)
