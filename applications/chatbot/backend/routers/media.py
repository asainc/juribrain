"""Rotas adicionais: independentes dos contratos anteriores do chatbot."""
from fastapi import APIRouter, File, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool
from applications.chatbot.backend.services import chat_media

router = APIRouter(prefix='/ai-ready/media', tags=['Mídia do chatbot'])


class MediaPrompt(BaseModel):
    prompt: str = Field(min_length=3, max_length=2000)


@router.get('/configuracao')
def configuration(request: Request):
    return chat_media.capabilities(request.app.state.bridge)


@router.post('/diagrama')
def diagram(body: MediaPrompt, request: Request):
    return Response(chat_media.create_diagram(request.app.state.bridge, body.prompt), media_type='image/svg+xml', headers={'X-Content-Type-Options': 'nosniff', 'Content-Security-Policy': "default-src 'none'; sandbox"})


@router.post('/imagem')
def image(body: MediaPrompt):
    return Response(chat_media.generate_image(body.prompt), media_type='image/png', headers={'X-Content-Type-Options': 'nosniff'})


@router.post('/transcrever')
async def transcription(file: UploadFile = File(...)):
    try:
        data = await file.read(chat_media.MAX_AUDIO_BYTES + 1)
        return {'text': await run_in_threadpool(chat_media.transcribe_audio, data, file.content_type or '')}
    finally:
        await file.close()
