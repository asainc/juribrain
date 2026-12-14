"""Testes da nova experiência, sem enviar dados nem acessar IA real."""
from io import BytesIO
from types import SimpleNamespace
from xml.etree import ElementTree

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from applications.chatbot.backend.config import Settings
from applications.chatbot.backend.errors import ServiceError
from applications.chatbot.backend.principal import create_app
from applications.chatbot.backend.services import chat_media
from applications.chatbot.backend.version import API_PREFIX


class FakeBridge:
    configured = True

    def generate_text(self, payload, *, max_tokens):
        assert max_tokens == 1000
        return '{"title":"Fluxo de revisão","steps":["Ler documentos","Conferir evidências"]}'


def test_diagram_is_safe_xml():
    data = chat_media.diagram_svg({'title': '<script>alert(1)</script>', 'steps': ['<image href="https://example.invalid"/>', 'Revisão & validação']})
    root = ElementTree.fromstring(data)
    assert root.tag.endswith('svg')
    assert all(node.tag.split('}')[-1] not in ('script','image','foreignObject') for node in root.iter())
    assert '&lt;script&gt;' in data.decode()
    assert 'Revisão &amp; validação' in data.decode()


@pytest.mark.parametrize('spec', [None, {}, {'title':'t','steps':['x']}, {'title':'t','steps':['a'*161,'b']}, {'title':'t','steps':[1,2]}])
def test_invalid_diagram(spec):
    with pytest.raises(ServiceError):
        chat_media.diagram_svg(spec)


def test_capability_and_diagram_endpoint(monkeypatch):
    monkeypatch.setattr(chat_media, 'provider', lambda: None)
    app = create_app(Settings())
    app.state.bridge = FakeBridge()
    with TestClient(app) as client:
        url = f'{API_PREFIX}/ai-ready/media'
        assert client.get(url+'/configuracao').json() == {'diagram':True,'image':False,'transcription':False}
        response = client.post(url+'/diagrama',json={'prompt':'Ilustre as etapas'})
        assert response.status_code == 200 and response.headers['content-type'].startswith('image/svg+xml')
        assert response.headers['cache-control'] == 'no-store'
        assert b'Fluxo de revis' in response.content
        assert client.post(url+'/imagem',json={'prompt':'Imagem de exemplo'}).status_code == 503
        assert client.post(url+'/transcrever',files={'file':('teste.wav',b'RIFFfake','audio/wav')}).status_code == 503
        assert client.post(url+'/diagrama',json={'prompt':'a'}).status_code == 422


def test_configured_provider_transcription_and_raster(monkeypatch):
    output = BytesIO(); Image.new('RGB',(10,10),'white').save(output,format='PNG')
    stub = SimpleNamespace(generate_image=lambda prompt:output.getvalue(),transcribe_audio=lambda data,mime:'Transcrição de exemplo')
    monkeypatch.setattr(chat_media,'provider',lambda:stub)
    assert chat_media.capabilities(FakeBridge()) == {'diagram':True,'image':True,'transcription':True}
    app = create_app(Settings())
    with TestClient(app) as client:
        url=f'{API_PREFIX}/ai-ready/media'
        result=client.post(url+'/imagem',json={'prompt':'Imagem de exemplo'})
        assert result.status_code==200 and Image.open(BytesIO(result.content)).size==(10,10)
        result=client.post(url+'/transcrever',files={'file':('teste.wav',b'RIFFfake','audio/wav')})
        assert result.json()=={'text':'Transcrição de exemplo'}
        assert client.post(url+'/transcrever',files={'file':('teste.txt',b'fake','text/plain')}).status_code==422


def test_invalid_provider_output(monkeypatch):
    monkeypatch.setattr(chat_media,'provider',lambda:SimpleNamespace(generate_image=lambda prompt:b'<svg>bad</svg>',transcribe_audio=lambda data,mime:''))
    with pytest.raises(ServiceError): chat_media.generate_image('teste')
    with pytest.raises(ServiceError): chat_media.transcribe_audio(b'fake','audio/wav')


def test_media_gateway_protected(monkeypatch):
    from pydantic import SecretStr
    monkeypatch.setattr(chat_media,'provider',lambda:None)
    app=create_app(Settings(environment='homol',gateway_token=SecretStr('x'*32)))
    with TestClient(app) as client:
        assert client.get(f'{API_PREFIX}/ai-ready/media/configuracao').status_code==403
