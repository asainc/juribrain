"""Rotas do workspace processual AI Ready."""
from __future__ import annotations

from fastapi import APIRouter, File, Form, Query, Request, UploadFile
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool
from applications.chatbot.backend.analytics.process_scope import MAX_BYTES, parse_process_list, scope_mapping
from applications.chatbot.backend.analytics.export import build_result_workbook
from applications.chatbot.backend.contracts.process import SqlQueryResult
from applications.chatbot.backend.contracts.base import Contract
from pydantic import Field
from applications.chatbot.backend.errors import ServiceError

from applications.chatbot.backend.contracts import AiReadyConfiguration, ChatRequest, ChatResponse, ProcessWorkspaceResponse, DocketSearchResponse, DocketQuestionRequest, DocketAnswer

router = APIRouter(prefix="/ai-ready", tags=["AI Ready"])


def _service(request: Request):
    return request.app.state.process_intelligence


def _chat_service(request: Request):
    return request.app.state.chat_service


@router.get("/configuracao", response_model=AiReadyConfiguration)
def configuration(request: Request) -> AiReadyConfiguration:
    """Informa limites da interface sem expor segredos ou endpoints corporativos."""
    settings = request.app.state.settings
    reason = _chat_service(request).analytics.availability_reason()
    return AiReadyConfiguration(
        geracao_texto_configurada=request.app.state.bridge.configured,
        chat_qa_configurado=request.app.state.bridge.qa_configured,
        chat_sql_configurado=reason is None,
        chat_sql_motivo=reason,
        limite_gcpjs_lote=settings.batch_max_ids,
        limite_arquivos=settings.max_upload_files,
        limite_mb_por_arquivo=settings.max_upload_bytes // (1024 * 1024),
        limite_total_mb=settings.max_total_upload_bytes // (1024 * 1024),
    )


@router.post("/analisar", response_model=ProcessWorkspaceResponse)
async def analyze(request: Request, files: list[UploadFile] = File(...), tipo_processo: str = Form("civel")) -> ProcessWorkspaceResponse:
    """Cria um workspace temporário a partir de PDFs de um processo cível."""
    return await _service(request).analyze_uploads(files, tipo_processo=tipo_processo)


@router.post("/chat", response_model=ChatResponse)
def chat(body: ChatRequest, request: Request) -> ChatResponse:
    """Encaminha ao agente corporativo a pergunta digitada no chatbot."""
    return _chat_service(request).ask(body.pergunta, body.modo)


async def _read_process_list(file: UploadFile, tipo: str, *, batch: bool = False):
    """Lê uma quantidade limitada de bytes e fecha o upload em todos os caminhos."""
    try:
        content = await file.read(MAX_BYTES + 1)
        return await run_in_threadpool(parse_process_list, content, file.filename or '', tipo, batch=batch)
    finally:
        await file.close()


@router.post("/chat/lista/validar")
async def validate_list(request: Request, file: UploadFile = File(...), tipo: str = Form(...)):
    """Pré-valida o arquivo e o mapeamento sem guardar dados no servidor."""
    scope = await _read_process_list(file, tipo)
    analytics = _chat_service(request).analytics
    try:
        catalog = await run_in_threadpool(analytics._ready_catalog)
    except Exception:
        raise ServiceError('Base SQL indisponível. Confira o catálogo, o banco e o modelo.', 503, code='ANALYTICS_UNAVAILABLE') from None
    await run_in_threadpool(scope_mapping, catalog, tipo)
    return scope.summary()


@router.post("/chat/lista", response_model=ChatResponse)
async def chat_with_list(request: Request, file: UploadFile = File(...), tipo: str = Form(...), pergunta: str = Form(..., min_length=2, max_length=8000)):
    """Consulta somente linhas da lista, revalidando o arquivo em cada pergunta."""
    scope = await _read_process_list(file, tipo)
    return await run_in_threadpool(_chat_service(request).ask, pergunta, 'dados', scope)


class BatchToken(Contract):
    """Capacidade aleatória enviada no corpo, evitando exposição em URLs e logs."""
    token: str = Field(min_length=43, max_length=43, pattern=r'^[A-Za-z0-9_-]{43}$')


@router.post("/chat/lote", status_code=202)
async def start_batch(request: Request, file: UploadFile = File(...), prompt: str = Form(..., min_length=2, max_length=8000)):
    """Valida os GCPJs antes de iniciar a execução, sem depender de base SQL."""
    scope = await _read_process_list(file, 'gcpj', batch=True)
    settings = request.app.state.settings
    return await run_in_threadpool(request.app.state.workflow_batches.start, scope, prompt, _chat_service(request).bridge, settings.batch_max_ids, settings.batch_max_seconds, settings.environment)


@router.post("/chat/lote/status")
def batch_status(body: BatchToken, request: Request):
    return request.app.state.workflow_batches.status(body.token)


@router.post("/chat/lote/cancelar")
def cancel_batch(body: BatchToken, request: Request):
    return request.app.state.workflow_batches.cancel(body.token)


@router.post("/chat/lote/baixar")
def download_batch(body: BatchToken, request: Request):
    return Response(request.app.state.workflow_batches.download(body.token), media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', headers={'Content-Disposition': 'attachment; filename="resultado_workflow_gcpj.xlsx"', 'Cache-Control': 'no-store'})


@router.post("/chat/exportar")
def export_result(body: SqlQueryResult):
    """Exporta as linhas da resposta exibida; não aceita instruções para executar SQL."""
    return Response(build_result_workbook(body), media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', headers={'Content-Disposition': 'attachment; filename="resultado_consulta.xlsx"', 'Cache-Control': 'no-store'})


@router.delete("/{workspace_id}", status_code=204)
def discard(workspace_id: str, request: Request) -> None:
    """Permite remover imediatamente o contexto documental mantido em memória."""
    _service(request).discard(workspace_id)


@router.get("/{workspace_id}/buscar", response_model=DocketSearchResponse)
def search_documents(
    workspace_id: str, request: Request, q: str = Query(min_length=2, max_length=1600)
) -> DocketSearchResponse:
    """Busca auditável em páginas textuais do workspace temporário."""
    return _service(request).search(workspace_id, q)


@router.post("/perguntar-autos", response_model=DocketAnswer)
def ask_documents(body: DocketQuestionRequest, request: Request) -> DocketAnswer:
    """Responde com contexto textual restrito a páginas recuperadas dos PDFs."""
    return _service(request).ask_documents(body.workspace_id, body.pergunta)
