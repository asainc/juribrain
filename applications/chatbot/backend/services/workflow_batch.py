"""Execução em lote da Bridge com isolamento por GCPJ e exportação auditável."""
from __future__ import annotations

import io
import json
import logging
import math
import re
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
from .batch_extraction import ExtractionField, LocalBatchLookup, json_candidate, normalized, plan_fields

logger = logging.getLogger('ai_ready')
MAX_ANSWER = 16000
TTL_SECONDS = 3600
MAX_COMPLETED = 4


def workflow_question(gcpj: str, field: ExtractionField) -> str:
    """Usa o mesmo formato natural do chat comum para facilitar a busca do agente."""
    return (f'Para o GCPJ {gcpj}, extraia exclusivamente a informação: {field.request}. '
            f'Consulte apenas esse GCPJ. Se não localizar, responda null. '
            'Não invente valores. Preferencialmente retorne JSON com as chaves gcpj, valor e fonte; '
            'se não puder gerar JSON, responda em texto direto e indique a fonte quando disponível.')


def _safe_text(value):
    """Mantém conteúdo literal no Excel e sinaliza eventual truncamento."""
    text = ILLEGAL_CHARACTERS_RE.sub('�', value)
    return text if len(text) <= MAX_ANSWER else text[:MAX_ANSWER - 22] + ' [texto truncado]'


@dataclass(frozen=True)
class FieldResult:
    value: object = None
    source: str = ''
    status: str = 'não localizado'
    note: str = ''


def _cell_value(value):
    """Preserva números utilizáveis sem perder precisão de identificadores longos."""
    if value is None:
        return None
    if (type(value) is int and abs(value) < 10**15) or (type(value) is float and math.isfinite(value)):
        return value
    if isinstance(value, str):
        return _safe_text(value)
    return _safe_text(json.dumps(value, ensure_ascii=False, allow_nan=False))


def parse_field_answer(gcpj: str, field: ExtractionField, answer: str) -> FieldResult:
    """A resposta simples não é descartada; divergência explícita de GCPJ é bloqueada."""
    raw = answer.strip()
    try:
        if len(raw) > 250000:
            raise ValueError('Resposta extensa.')
        payload = json_candidate(raw)
    except (ValueError, RecursionError):
        payload = raw
    if isinstance(payload, dict):
        lower = {str(k).lower(): v for k, v in payload.items()}
        declared = lower.get('gcpj')
        if declared is not None and str(declared).strip() != gcpj:
            return FieldResult(status='revisar', source='Bridge', note='GCPJ declarado divergente; resposta descartada.')
        source = 'Bridge'
        if lower.get('fonte') is not None:
            source += ': ' + str(_cell_value(lower['fonte']))
        if 'valor' in lower:
            value = lower['valor']
        elif isinstance(lower.get('dados'), dict):
            data = lower['dados']
            exact = [v for k, v in data.items() if normalized(str(k)) == normalized(field.name)]
            if len(exact) == 1:
                value = exact[0]
            elif len(data) == 1:
                value = next(iter(data.values()))
            else:
                return FieldResult(_safe_text(raw), source, 'revisar', 'Resposta com múltiplos campos; confira o campo solicitado.')
        else:
            exact = [v for k, v in payload.items() if normalized(str(k)) == normalized(field.name)]
            if len(exact) != 1:
                return FieldResult(_safe_text(raw), source, 'revisar', 'JSON sem campo de valor reconhecido.')
            value = exact[0]
        if value is None or value == '':
            return FieldResult(source=source, note='Workflow não informou valor.')
        verified = declared is not None
        cell_value = _cell_value(value)
        shortened = isinstance(value, str) and cell_value != value
        return FieldResult(cell_value, _safe_text(source), 'respondido' if verified and not shortened else 'revisar',
                           'GCPJ declarado coincide; confira a fonte.' if verified and not shortened else 'GCPJ não declarado ou texto reduzido; confira a fonte.')
    if payload is None or (isinstance(payload, str) and normalized(payload.strip(' .')) in {'null', 'nulo', 'nao localizado', 'nao encontrada', 'nao encontrado', 'nao consta', 'sem informacao'}):
        return FieldResult(source='Bridge', note='Workflow sinalizou ausência.')
    # Resposta textual pode ser útil, mas a associação é apenas à chamada, não aos autos.
    # Bloqueia identificador explicitamente rotulado quando o formato é inequívoco.
    explicit = re.findall(r'\bGCPJ\s*[:#=]?\s*([0-9][A-Za-z0-9._/-]*|DEMO-[A-Za-z0-9._/-]+)', raw, re.I)
    if any(value.rstrip('.') != gcpj for value in explicit):
        return FieldResult(source='Bridge', status='revisar', note='GCPJ divergente no texto; resposta descartada.')
    return FieldResult(_cell_value(payload), 'Bridge', 'revisar', 'Resposta sem confirmação estruturada do GCPJ; confira os autos.')


def build_workbook(rows: list[dict], fields: list[ExtractionField], scope: ProcessScope, plan_mode: str) -> bytes:
    """Consolida todos os campos na mesma aba, inclusive falhas e campos sem valor."""
    workbook = Workbook()
    try:
        sheet = workbook.active
        sheet.title = 'Resultados'
        workbook.properties.description = f'Plano: {plan_mode}; SHA-256 da lista: {scope.digest}; duplicados removidos: {scope.duplicates}. As fontes da Bridge exigem conferência.'
        headers = ['GCPJ', 'Status geral']
        for field in fields:
            headers.extend([field.name, f'Fonte: {field.name}', f'Status: {field.name}', f'Observação: {field.name}'])
        sheet.append(headers)
        for cell in sheet[1]:
            cell.data_type = 's'
            cell.fill = PatternFill('solid', fgColor='CC092F')
            cell.font = Font(color='FFFFFF', bold=True)
            cell.alignment = Alignment(wrap_text=True, vertical='center')
        for row_index, row in enumerate(rows, 2):
            values = [row['gcpj'], row['status']]
            for field in fields:
                result = row['fields'][field.name]
                values.extend([result.value, result.source, result.status, result.note])
            for j, value in enumerate(values, 1):
                cell = sheet.cell(row_index, j)
                if isinstance(value, str):
                    cell.value = _safe_text(value)
                    cell.data_type = 's'  # Bloqueia fórmulas, inclusive respostas iniciadas por =.
                else:
                    cell.value = value
                cell.alignment = Alignment(vertical='top', wrap_text=True)
            sheet.row_dimensions[row_index].height = 34
        sheet.row_dimensions[1].height = 35
        for j in range(1, len(headers) + 1):
            sheet.column_dimensions[get_column_letter(j)].width = 24 if j <= 2 else 42
        sheet.freeze_panes = 'C2'
        sheet.auto_filter.ref = sheet.dimensions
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
    phase: str = 'planejando'
    fields_total: int = 0
    fields_done: int = 0
    local_hits: int = 0
    bridge_calls: int = 0
    message: str = ''
    workbook: bytes | None = None
    finished_at: float | None = None
    cancel: Event = field(default_factory=Event)
    expiry_timer: Timer | None = None

    def snapshot(self):
        return {'total': self.total, 'duplicados': self.duplicates, 'processados': self.processed,
                'respondidos': self.answered, 'revisar': self.review, 'erros': self.failed,
                'nao_processados': self.skipped, 'status': self.status, 'fase': self.phase,
                'campos_total': self.fields_total, 'campos_processados': self.fields_done,
                'campos_sqlite': self.local_hits, 'chamadas_workflow': self.bridge_calls, 'mensagem': self.message}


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

    def start(self, scope: ProcessScope, prompt: str, bridge, max_ids: int, max_seconds: int, environment: str = 'local'):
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
            self._executor.submit(self._run, token, job, scope, prompt.strip(), bridge, max_seconds, environment)
            logger.info('workflow_batch_started total=%s duplicates=%s', job.total, job.duplicates)
            return {'token': token, **job.snapshot()}

    def _run(self, token, job, scope, prompt, bridge, max_seconds, environment):
        """Executa um campo por chamada, usando SQLite antes do workflow quando seguro."""
        rows = []
        start = monotonic()
        lookup = None
        try:
            fields, plan_mode = plan_fields(prompt, bridge)
            lookup = LocalBatchLookup(environment)
            with self._lock:
                job.fields_total = len(fields) * len(scope.ids)
                job.phase = 'extraindo'
                job.message = lookup.reason
            for gcpj in scope.ids:
                results = {}
                for field in fields:
                    if job.cancel.is_set() or monotonic() - start >= max_seconds:
                        result = FieldResult(status='não processado', note='Cancelamento ou limite de duração.')
                    else:
                        local = lookup.get(gcpj, field)
                        if local is not None:
                            value, source = local
                            converted = _cell_value(value)
                            reduced = isinstance(value, str) and converted != value
                            result = FieldResult(converted, source, 'revisar' if reduced else 'respondido', 'Texto local reduzido; confira a base.' if reduced else 'Valor obtido da base local publicada.')
                            with self._lock:
                                job.local_hits += 1
                        else:
                            with self._lock:
                                job.bridge_calls += 1
                            try:
                                answer = bridge.answer_question(workflow_question(gcpj, field))
                                result = parse_field_answer(gcpj, field, answer)
                            except Exception as error:
                                code = getattr(error, 'code', '')
                                safe_code = code if isinstance(code, str) and code.startswith('bradesco_') and code.replace('_', '').isalnum() and len(code) <= 80 else 'BRIDGE_ERROR'
                                # Somente a mensagem sanitizada da facade é confiável.
                                from .bradesco_bridge import BradescoBridgeError
                                detail = error.message if isinstance(error, BradescoBridgeError) else 'Confira configuração, acesso e disponibilidade do workflow.'
                                result = FieldResult(source='Bridge', status='erro', note=f'{safe_code}: {detail}')
                                logger.warning('workflow_batch_field_failed code=%s type=%s', safe_code, type(error).__name__)
                    results[field.name] = result
                    with self._lock:
                        job.fields_done += 1
                statuses = [r.status for r in results.values()]
                if all(s == 'respondido' for s in statuses):
                    status = 'respondido'
                elif all(s == 'não processado' for s in statuses):
                    status = 'não processado'
                elif all(s == 'erro' for s in statuses):
                    status = 'erro'
                else:
                    status = 'revisar'
                rows.append({'gcpj': gcpj, 'status': status, 'fields': results})
                with self._lock:
                    job.processed += 1
                    attr = {'respondido': 'answered', 'revisar': 'review', 'erro': 'failed', 'não processado': 'skipped'}[status]
                    setattr(job, attr, getattr(job, attr) + 1)
            with self._lock:
                job.phase = 'gerando_excel'
            workbook = build_workbook(rows, fields, scope, plan_mode)
            with self._lock:
                job.workbook = workbook
                job.status = 'concluido'
                job.phase = 'concluido'
        except Exception as error:
            logger.error('workflow_batch_failed type=%s', type(error).__name__)
            with self._lock:
                job.status = 'falhou'
                job.phase = 'falhou'
                job.message = error.message if isinstance(error, ServiceError) else 'Falha interna ao gerar o lote. Consulte os logs do backend.'
        finally:
            if lookup is not None:
                lookup.close()
            with self._lock:
                job.finished_at = monotonic()
                if token in self._jobs:
                    job.expiry_timer = Timer(TTL_SECONDS, self._expire, args=(token,))
                    job.expiry_timer.daemon = True
                    job.expiry_timer.start()
                logger.info('workflow_batch_finished status=%s processed=%s answered=%s review=%s failed=%s skipped=%s sqlite=%s calls=%s', job.status, job.processed, job.answered, job.review, job.failed, job.skipped, job.local_hits, job.bridge_calls)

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
