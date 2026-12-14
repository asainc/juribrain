"""Mídia do novo chat: diagramas seguros e adaptador multimodal opcional."""
from __future__ import annotations

import importlib
import json
import re
from html import escape
from textwrap import wrap
from typing import Any
from io import BytesIO

from backend.central_environment import read_environment_file
from applications.chatbot.backend.errors import ServiceError
import os

MAX_AUDIO_BYTES = 20 * 1024 * 1024
MAX_IMAGE_BYTES = 8 * 1024 * 1024
AUDIO_TYPES = {'audio/mpeg', 'audio/mp3', 'audio/wav', 'audio/x-wav', 'audio/mp4', 'audio/x-m4a', 'audio/ogg', 'audio/webm', 'audio/flac', 'audio/aac'}


def provider() -> Any | None:
    """Carrega somente módulo instalado e configurado pelo administrador, não pelo usuário."""
    name = os.environ.get('CHATBOT_MEDIA_PROVIDER_MODULE', read_environment_file().get('CHATBOT_MEDIA_PROVIDER_MODULE', '')).strip()
    if not name:
        return None
    if not re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*', name):
        raise ServiceError('Configuração do provedor de mídia inválida.', 503, code='MEDIA_PROVIDER_INVALID')
    try:
        return importlib.import_module(name)
    except Exception:
        raise ServiceError('Provedor de mídia indisponível. Consulte o suporte.', 503, code='MEDIA_PROVIDER_INVALID') from None


def capabilities(bridge: Any) -> dict[str, bool | str]:
    """Distingue recursos de fato configurados, sem testar credenciais externas."""
    try:
        module = provider()
    except ServiceError as error:
        return {'diagram': bool(bridge.configured), 'image': False, 'transcription': False, 'providerError': error.message}
    return {'diagram': bool(bridge.configured), 'image': callable(getattr(module, 'generate_image', None)),
            'transcription': callable(getattr(module, 'transcribe_audio', None))}


def diagram_svg(spec: Any) -> bytes:
    """Renderiza apenas texto validado, sem HTML, URLs, scripts ou SVG do modelo."""
    if not isinstance(spec, dict) or not isinstance(spec.get('title'), str) or not isinstance(spec.get('steps'), list):
        raise ServiceError('A IA não retornou uma estrutura de diagrama válida.', 502, code='DIAGRAM_INVALID')
    steps = spec['steps']
    if not 2 <= len(steps) <= 6 or not all(isinstance(item, str) and 1 <= len(item.strip()) <= 160 for item in steps) or not 1 <= len(spec['title'].strip()) <= 100:
        raise ServiceError('A IA retornou um diagrama fora dos limites.', 502, code='DIAGRAM_INVALID')
    def wrapped(value: str, width: int) -> list[str]:
        # Remove caracteres inválidos em XML, inclusive surrogates retornados por JSON.
        clean = ''.join(c if (0x20 <= ord(c) <= 0xD7FF or 0xE000 <= ord(c) <= 0xFFFD or 0x10000 <= ord(c) <= 0x10FFFF) else ' ' for c in value)
        return wrap(clean, width) or [' ']

    def lines(values: list[str], x: int, y: int, size: int, color: str) -> str:
        return ''.join(f'<text x="{x}" y="{y + i * (size + 6)}" font-size="{size}" fill="{color}">{escape(line)}</text>' for i, line in enumerate(values))

    title = wrapped(spec['title'], 44)
    wrapped_steps = [wrapped(step, 59) for step in steps]
    card_heights = [max(88, 25 + 22 * len(step)) for step in wrapped_steps]
    top = 68 + (len(title)-1)*30
    height = top + sum(card_heights) + 18 * (len(steps)-1) + 24
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="760" height="{height}" viewBox="0 0 760 {height}" font-family="monospace"><rect width="760" height="{height}" rx="16" fill="#f3f5f7"/>', lines(title, 34, 40, 24, '#253440')]
    y = top
    for index, (step, card_height) in enumerate(zip(wrapped_steps, card_heights)):
        center = y + card_height // 2
        parts.append(f'<rect x="34" y="{y}" width="692" height="{card_height}" rx="12" fill="white" stroke="#d9e0e7"/><circle cx="68" cy="{center}" r="19" fill="#bd2142"/><text x="68" y="{center+6}" text-anchor="middle" font-size="17" fill="white">{index+1}</text>')
        parts.append(lines(step, 101, y + 27, 16, '#253440'))
        if index < len(steps)-1:
            parts.append(f'<path d="M380 {y+card_height}v18m-5 -5 5 5 5 -5" fill="none" stroke="#bd2142" stroke-width="2"/>')
        y += card_height + 18
    parts.append('</svg>')
    return ''.join(parts).encode('utf-8')


def create_diagram(bridge: Any, prompt: str) -> bytes:
    """Usa a integração de texto existente para criar um diagrama original."""
    if not bridge.configured:
        raise ServiceError('Gerador de texto não configurado.', 503, code='DIAGRAM_UNAVAILABLE')
    output = bridge.generate_text('Crie um diagrama ilustrativo em português. Não invente fatos, números ou normas. Retorne exclusivamente JSON com title (até 100 caracteres) e steps (2 a 6 strings, até 160 caracteres cada). Pedido: ' + json.dumps(prompt, ensure_ascii=False), max_tokens=1000)
    try:
        clean = output.strip()
        fenced = re.fullmatch(r'```(?:json)?\s*(.*?)\s*```', clean, re.DOTALL | re.IGNORECASE)
        return diagram_svg(json.loads(fenced.group(1) if fenced else clean))
    except (ValueError, TypeError):
        raise ServiceError('Não foi possível interpretar o diagrama. Reformule o pedido.', 502, code='DIAGRAM_INVALID') from None


def generate_image(prompt: str) -> bytes:
    """Valida e recodifica o raster, descartando metadados e formatos ativos."""
    function = getattr(provider(), 'generate_image', None)
    if not callable(function):
        raise ServiceError('Geração de imagens livres exige provedor corporativo configurado.', 503, code='IMAGE_UNAVAILABLE')
    try:
        from PIL import Image
        data = function(prompt)
        if not isinstance(data, bytes) or not 0 < len(data) <= MAX_IMAGE_BYTES:
            raise ValueError('invalid bytes')
        with Image.open(BytesIO(data)) as img:
            if img.format not in {'PNG', 'JPEG', 'WEBP'} or img.width * img.height > 4_000_000 or getattr(img, 'n_frames', 1) != 1:
                raise ValueError('invalid image')
            img.load()
            result = BytesIO()
            img.convert('RGB').save(result, format='PNG')
            if result.tell() > MAX_IMAGE_BYTES:
                raise ValueError('invalid output size')
            return result.getvalue()
    except Exception:
        raise ServiceError('Não foi possível gerar ou validar a imagem.', 502, code='IMAGE_FAILED') from None


def transcribe_audio(data: bytes, mime: str) -> str:
    """O adaptador aprovado recebe somente os bytes e o tipo declarado; sem persistência local."""
    if mime not in AUDIO_TYPES or not 0 < len(data) <= MAX_AUDIO_BYTES:
        raise ServiceError('Áudio inválido ou acima de 20 MB.', 422, code='AUDIO_INVALID')
    function = getattr(provider(), 'transcribe_audio', None)
    if not callable(function):
        raise ServiceError('Transcrição exige provedor corporativo configurado.', 503, code='AUDIO_UNAVAILABLE')
    try:
        result = function(data, mime)
        if not isinstance(result, str) or not 0 < len(result.strip()) <= 40_000:
            raise ValueError('invalid transcript')
        return result.strip()
    except Exception:
        raise ServiceError('Não foi possível transcrever o áudio.', 502, code='AUDIO_FAILED') from None
