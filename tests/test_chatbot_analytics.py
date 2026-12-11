"""Regressões da camada analítica do chatbot; nenhuma chamada corporativa real."""
import json
import sqlite3
from pathlib import Path

import pytest
from applications.chatbot.backend.analytics import catalog as catalog_module
from applications.chatbot.backend.analytics.catalog import load_catalog
from applications.chatbot.backend.analytics.database import build_database, execute_query
from applications.chatbot.backend.config import Settings
from applications.chatbot.backend.errors import ServiceError
from applications.chatbot.backend.services.chat_service import ChatService
from applications.chatbot.scripts.generate_analytics_demo import demo_rows

COUNT = "SELECT COUNT(DISTINCT processo_id) AS total FROM processos_judiciais WHERE produto = 'Cartão de crédito'"
COMPLEX = '''WITH por_uf AS (
    SELECT uf, COUNT(*) AS total, SUM(valor_causa_centavos)/100.0 AS valor_reais
    FROM processos_judiciais WHERE status='Ativo' GROUP BY uf
) SELECT uf,total,valor_reais, RANK() OVER (ORDER BY total DESC) AS posicao
FROM por_uf ORDER BY posicao, uf'''


class FakeBridge:
    configured = True
    qa_configured = True

    def __init__(self, route='data', sql=COUNT):
        self.plan = dict(route=route, sql=sql, explanation='Contagem de processos distintos.')
        self.calls = []

    def generate_text(self, prompt, *, max_tokens):
        self.calls.append(prompt)
        return json.dumps(self.plan)

    def answer_question(self, question):
        self.calls.append(question)
        return 'Q&A original'


def test_demo_count_and_complex_query():
    catalog = load_catalog()
    assert execute_query(catalog, COUNT)['linhas'] == [[24]]
    assert execute_query(catalog, 'SELECT COUNT(*) FROM processos_judiciais')['linhas'] == [[48]]
    result = execute_query(catalog, COMPLEX)
    assert len(result['linhas']) == 4
    assert sum(row[1] for row in result['linhas']) == 38
    assert result['fontes']['processos_judiciais']


@pytest.mark.parametrize('sql', [
    'DELETE FROM processos_judiciais', 'SELECT * FROM sqlite_master',
    'SELECT payload FROM analytics_manifest', 'SELECT nonexistent FROM processos_judiciais',
    "SELECT load_extension('test') FROM processos_judiciais", 'SELECT 1',
    'SELECT * FROM processos_judiciais; DROP TABLE processos_judiciais',
    'WITH x AS (SELECT 1) DELETE FROM processos_judiciais',
    "ATTACH DATABASE 'test' AS other", 'PRAGMA table_info(processos_judiciais)',
    'WITH RECURSIVE x(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM x) SELECT * FROM x',
    "SELECT * FROM pragma_table_info('processos_judiciais')",
])
def test_rejects_unsafe_queries(sql):
    with pytest.raises((ValueError, sqlite3.Error)):
        execute_query(load_catalog(), sql)
    assert execute_query(load_catalog(), COUNT)['linhas'] == [[24]]


def test_chat_auto_executes_and_returns_actual_value_without_rows_sent_to_model():
    bridge = FakeBridge()
    service = ChatService(Settings(), bridge)
    result = service.ask('Quantos processos de catão de crédito existem?', 'auto')
    assert result.origem == 'sql' and result.consulta.linhas == [[24]]
    assert result.consulta.base_sintetica and result.resposta == 'Resultado: 24.'
    assert len(bridge.calls) == 1 and 'DEMO-0001' not in bridge.calls[0]
    assert 'catão de crédito' in bridge.calls[0]


def test_corporate_legacy_and_auto():
    bridge = FakeBridge('corporate', None)
    service = ChatService(Settings(), bridge)
    assert service.ask('Resumo do processo 123').resposta == 'Q&A original'
    assert bridge.calls == ['Resumo do processo 123']
    assert service.ask('Explique uma petição', 'auto').origem == 'corporativo'
    assert bridge.calls[-1] == 'Explique uma petição'
    assert service.ask('Explique uma petição', 'dados').origem == 'esclarecimento'


def test_no_fallback_on_sql_error():
    bridge = FakeBridge(sql='DROP TABLE processos_judiciais')
    with pytest.raises(ServiceError) as error:
        ChatService(Settings(), bridge).ask('pergunta', 'auto')
    assert error.value.code == 'ANALYTICS_QUERY_REJECTED' and len(bridge.calls) == 1


def test_import_validation_atomicity_and_multiple_tables(tmp_path, monkeypatch):
    original = load_catalog().model_dump()
    monkeypatch.setattr(catalog_module, 'ROOT', tmp_path)
    original['database'] = 'test.sqlite3'
    original['tables'][0]['parquet'] = 'test.parquet'
    (tmp_path / 'test.parquet').write_bytes(b'fixture')
    original['tables'].append({'name': 'eventos', 'parquet': 'events.parquet', 'description': 'Eventos fictícios',
        'grain': 'Uma linha por evento', 'primary_key': ['evento_id'], 'columns': [
            {'name': 'evento_id', 'type': 'INTEGER', 'description': 'Chave'},
            {'name': 'processo_id', 'type': 'TEXT', 'description': 'FK'}]})
    (tmp_path / 'events.parquet').write_bytes(b'fixture2')
    catalog = catalog_module.Catalog.model_validate(original)
    def batches(path, table):
        yield demo_rows() if table.name == 'processos_judiciais' else [{'evento_id': 1, 'processo_id': 'DEMO-0001'}, {'evento_id': 2, 'processo_id': 'DEMO-0001'}]
    build_database(catalog, batches)
    assert execute_query(catalog, 'SELECT COUNT(DISTINCT p.processo_id) FROM processos_judiciais p JOIN eventos e ON p.processo_id=e.processo_id')['linhas'] == [[1]]
    before = (tmp_path / 'test.sqlite3').read_bytes()
    with pytest.raises(sqlite3.IntegrityError):
        build_database(catalog, lambda path, table: [demo_rows() + demo_rows()])
    assert (tmp_path / 'test.sqlite3').read_bytes() == before
    with pytest.raises(ValueError, match='Catálogo mudou'):
        execute_query(catalog.model_copy(update={'version': 'new'}), 'SELECT COUNT(*) FROM processos_judiciais')
    limited = catalog.model_copy(update={'max_rows': 1})
    build_database(limited, batches)
    assert execute_query(limited, 'SELECT processo_id FROM processos_judiciais ORDER BY processo_id')['truncado']


def test_parquet_round_trip_when_dependency_installed(tmp_path, monkeypatch):
    pytest.importorskip('pyarrow')
    import shutil
    from applications.chatbot.backend.analytics.catalog import ROOT
    catalog = load_catalog().model_dump()
    (tmp_path / 'examples').mkdir()
    shutil.copyfile(ROOT / 'examples/processos_judiciais.parquet', tmp_path / 'examples/processos_judiciais.parquet')
    monkeypatch.setattr(catalog_module, 'ROOT', tmp_path)
    model = catalog_module.Catalog.model_validate(catalog)
    build_database(model)
    assert execute_query(model, COUNT)['linhas'] == [[24]]
    assert execute_query(model, 'SELECT * FROM processos_judiciais ORDER BY processo_id')['linhas'] == [list(row.values()) for row in demo_rows()]


def test_chat_http_contract_and_configuration():
    """Exercita o endpoint real do subproduto com a Bridge substituída."""
    from fastapi.testclient import TestClient
    from applications.chatbot.backend.principal import create_app
    from applications.chatbot.backend.version import API_PREFIX
    settings = Settings()
    app = create_app(settings)
    bridge = FakeBridge()
    app.state.bridge = bridge
    app.state.chat_service = ChatService(settings, bridge)
    with TestClient(app) as client:
        config = client.get(f'{API_PREFIX}/ai-ready/configuracao')
        assert config.status_code == 200 and config.json()['chat_sql_configurado'] is True
        response = client.post(f'{API_PREFIX}/ai-ready/chat', json={'pergunta': 'Quantos processos de cartão?', 'modo': 'auto'})
        assert response.status_code == 200, response.text
        assert response.json()['consulta']['linhas'] == [[24]]
        old = client.post(f'{API_PREFIX}/ai-ready/chat', json={'pergunta': 'Resumo do processo'})
        assert old.status_code == 200 and old.json()['resposta'] == 'Q&A original'
        assert client.post(f'{API_PREFIX}/ai-ready/chat', json={'pergunta': 'Teste', 'modo': 'invalido'}).status_code == 422
