"""Testes de lista e exportação usando somente processos sintéticos."""
import io
import sqlite3

import pytest
from openpyxl import Workbook, load_workbook
from fastapi.testclient import TestClient
from applications.chatbot.backend.analytics.catalog import load_catalog
from applications.chatbot.backend.analytics.database import execute_query
from applications.chatbot.backend.analytics.process_scope import parse_process_list, scope_mapping
from applications.chatbot.backend.analytics.export import build_result_workbook
from applications.chatbot.backend.contracts.process import SqlQueryResult
from applications.chatbot.backend.errors import ServiceError
from applications.chatbot.backend.config import Settings
from applications.chatbot.backend.principal import create_app
from applications.chatbot.backend.services.chat_service import ChatService
from applications.chatbot.backend.version import API_PREFIX
from test_chatbot_analytics import FakeBridge

CSV = b'processo_id\nDEMO-0001\nDEMO-0002\nDEMO-0001\nDEMO-9999\n'
COUNT = 'SELECT COUNT(*) AS total FROM processos_judiciais'


def xlsx(value):
    workbook = Workbook()
    workbook.active.append(['processo_id'])
    workbook.active.append([value])
    buffer = io.BytesIO()
    workbook.save(buffer)
    workbook.close()
    return buffer.getvalue()


def test_csv_scope_counts_and_original_unchanged():
    scope = parse_process_list(CSV, 'lista.csv', 'processo_id')
    assert len(scope.ids) == 3 and scope.duplicates == 1
    catalog = load_catalog()
    result = execute_query(catalog, COUNT, scope, scope_mapping(catalog, scope.kind))
    assert result['linhas'] == [[2]]
    assert result['escopo']['encontrados'] == 2 and result['escopo']['nao_encontrados'] == 1
    assert execute_query(catalog, COUNT)['linhas'] == [[48]]


def test_xlsx_text_and_csv_separator():
    assert parse_process_list(xlsx('000123'), 'lista.xlsx', 'processo_id').ids == ('000123',)
    assert parse_process_list(b'gcpj;extra\n00001;ignorado\n', 'lista.csv', 'gcpj').ids == ('00001',)


@pytest.mark.parametrize('content,filename', [(xlsx(123), 'lista.xlsx'), (xlsx('=1+1'), 'lista.xlsx'), (b'processo_id\n1E10\n', 'lista.csv'), (b'outro\n123\n','lista.csv'), (b'processo_id\n', 'lista.csv'), (b'processo_id\n1\n', 'lista.xls'), (b'processo_id\n' + b'A\n'*5001,'lista.csv'), (b'processo_id\n\xff','lista.csv')])
def test_invalid_inputs(content, filename):
    with pytest.raises(ServiceError):
        parse_process_list(content, filename, 'processo_id')


def test_sql_cannot_escape_scope_and_missing_all_is_zero():
    catalog = load_catalog()
    scope = parse_process_list(b'processo_id\nDEMO-9999\n', 'lista.csv', 'processo_id')
    mapping = scope_mapping(catalog, scope.kind)
    assert execute_query(catalog, 'SELECT COUNT(*) FROM main.processos_judiciais', scope, mapping)['linhas'] == [[0]]
    with pytest.raises(sqlite3.Error):
        execute_query(catalog, 'SELECT * FROM analytics_manifest', scope, mapping)
    with pytest.raises(sqlite3.Error):
        execute_query(catalog, "SELECT load_extension('test') FROM processos_judiciais", scope, mapping)
    with pytest.raises(ServiceError):
        scope_mapping(catalog, 'gcpj')


def test_agent_scope_prompt_no_ids_no_corporate_fallback():
    scope = parse_process_list(CSV, 'lista.csv', 'processo_id')
    bridge = FakeBridge(sql='WITH x AS (SELECT * FROM processos_judiciais) SELECT COUNT(*) FROM x')
    service = ChatService(Settings(), bridge)
    result = service.ask('Quantos processos existem?', 'corporativo', scope)
    assert result.consulta.linhas == [[2]]
    assert result.consulta.escopo.encontrados == 2
    assert 'DEMO-0001' not in bridge.calls[0]
    assert '"scope_active": true' in bridge.calls[0]
    bridge.plan.update(route='corporate', sql=None)
    assert service.ask('resuma', 'auto', scope).origem == 'esclarecimento'
    assert len(bridge.calls) == 2


def test_export_literal_values_and_truncation():
    result = SqlQueryResult(sql='SELECT ...', interpretacao='Teste', versao_catalogo='demo', base_sintetica=True,
        colunas=['=HEADER', 'n', 'id'], linhas=[['=2+2', 24, '000001'], ['@literal', None, '12345678901234567890']], truncado=True, fontes={}, catalogo_sha256='hash')
    book = load_workbook(io.BytesIO(build_result_workbook(result)), data_only=False)
    assert book.sheetnames == ['Resultado', 'Consulta']
    assert book['Resultado']['A1'].data_type == 's' and book['Resultado']['A2'].data_type == 's'
    assert book['Resultado']['A2'].value == '=2+2'
    assert book['Resultado']['B2'].value == 24 and book['Resultado']['C2'].value == '000001'
    assert book['Resultado']['C3'].value == '12345678901234567890'
    assert any('limite de linhas' in str(row[1]) for row in book['Consulta'].values)
    book.close()


def test_endpoints_and_download():
    settings = Settings()
    app = create_app(settings)
    bridge = FakeBridge(sql=COUNT)
    app.state.bridge = bridge
    app.state.chat_service = ChatService(settings, bridge)
    base = f'{API_PREFIX}/ai-ready/chat'
    with TestClient(app) as client:
        files = {'file': ('lista.csv', CSV, 'text/csv')}
        pre = client.post(base + '/lista/validar', files=files, data={'tipo': 'processo_id'})
        assert pre.status_code == 200, pre.text
        assert pre.json()['enviados'] == 3
        response = client.post(base + '/lista', files=files, data={'tipo':'processo_id','pergunta':'Quantos processos?'})
        assert response.status_code == 200, response.text
        assert response.json()['consulta']['linhas'] == [[2]]
        export = client.post(base + '/exportar', json=response.json()['consulta'])
        assert export.status_code == 200, export.text
        assert export.headers['content-type'].startswith('application/vnd.openxmlformats')
        book = load_workbook(io.BytesIO(export.content))
        assert book['Resultado']['A2'].value == 2
        book.close()
        assert client.post(base + '/lista', files=files, data={'tipo':'cnj','pergunta':'Quantos processos?'}).status_code == 422


def test_scoped_join_and_unmapped_table(tmp_path, monkeypatch):
    from applications.chatbot.backend.analytics import catalog as cm
    from applications.chatbot.backend.analytics.database import build_database
    from applications.chatbot.scripts.generate_analytics_demo import demo_rows
    from applications.chatbot.backend.analytics.process_scope import scoped_catalog
    payload = load_catalog().model_dump()
    monkeypatch.setattr(cm, 'ROOT', tmp_path)
    payload['database'] = 'test.sqlite3'
    payload['tables'][0]['parquet'] = 'p.parquet'
    for name in ['eventos', 'outra']:
        payload['tables'].append({'name':name,'parquet':name+'.parquet','description':'Fictícia','grain':'Uma linha por evento','primary_key':['evento_id'],'columns':[{'name':'evento_id','type':'INTEGER','description':'Chave'},{'name':'processo_id','type':'TEXT','description':'FK'}]})
    for table in payload['tables']:
        (tmp_path/table['parquet']).write_bytes(b'fixture')
    catalog = cm.Catalog.model_validate(payload)
    def batches(path, table):
        yield demo_rows() if table.name == 'processos_judiciais' else [{'evento_id':1,'processo_id':'DEMO-0001'},{'evento_id':2,'processo_id':'DEMO-0005'}]
    build_database(catalog, batches)
    scope = parse_process_list(CSV,'lista.csv','processo_id')
    mapping = {'processos_judiciais':'processo_id','eventos':'processo_id'}
    assert execute_query(catalog,'SELECT COUNT(*) FROM processos_judiciais p JOIN eventos e ON p.processo_id=e.processo_id',scope,mapping)['linhas'] == [[1]]
    assert {t['name'] for t in scoped_catalog(catalog,mapping)['tables']} == set(mapping)
    with pytest.raises(sqlite3.Error):
        execute_query(catalog,'SELECT * FROM outra',scope,mapping)


def test_configuration_explains_missing_model():
    app = create_app(Settings(bradesco_text_model=''))
    with TestClient(app) as client:
        config = client.get(f'{API_PREFIX}/ai-ready/configuracao').json()
        assert config['chat_sql_configurado'] is False
        assert 'BRADESCO_TEXT_MODEL' in config['chat_sql_motivo']


def test_large_integer_keeps_exact_digits_before_browser():
    result = execute_query(load_catalog(), 'SELECT 1234567890123456789 FROM processos_judiciais LIMIT 1')
    assert result['linhas'] == [['1234567890123456789']]
