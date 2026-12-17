"""Regressões das novas funcionalidades; dados exclusivamente sintéticos e Bridge simulada."""
import io
import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from applications.chatbot.backend.analytics import catalog as catalog_module
from applications.chatbot.backend.analytics.catalog import Catalog, load_catalog
from applications.chatbot.backend.analytics.database import build_database, execute_query
from applications.chatbot.backend.analytics.diagnostics import BuildError
from applications.chatbot.backend.analytics.query_trace import trace_filters, matching_scenarios
from applications.chatbot.backend.services.workflow_batch import _parse_answer
from applications.chatbot.backend.services.chat_service import ChatService
from applications.chatbot.backend.config import Settings
from applications.chatbot.backend.principal import create_app


def sample_catalog(tmp_path, monkeypatch):
    """Dois arquivos sintéticos: clientes e eventos com relação 1:N."""
    monkeypatch.setattr(catalog_module, 'ROOT', tmp_path)
    for name in ('processos', 'eventos'):
        (tmp_path / f'{name}.parquet').write_bytes(b'fixture')
    return Catalog.model_validate({
        'version':'test-v1', 'synthetic':True, 'database':'test.sqlite3', 'tables':[
            {'name':'processos', 'parquet':'processos.parquet', 'description':'Processos fictícios', 'grain':'Uma linha por processo', 'primary_key':['gcpj'], 'columns':[
                {'name':'gcpj','type':'TEXT','description':'Identificador'}, {'name':'tipo_pessoa','type':'TEXT','description':'Tipo de pessoa','allowed_values':['F','J']}]},
            {'name':'eventos','parquet':'eventos.parquet','description':'Eventos fictícios','grain':'Uma linha por evento','primary_key':['evento_id'],'indexes':[['gcpj']], 'columns':[
                {'name':'evento_id','type':'INTEGER','description':'Evento'}, {'name':'gcpj','type':'TEXT','description':'Identificador'}, {'name':'valor','type':'INTEGER','description':'Valor'}]}],
        'join_relationships':[{'left_table':'processos','left_columns':['gcpj'],'right_table':'eventos','right_columns':['gcpj'],'cardinality':'1:N','description':'Agregue eventos antes de combinar métricas de processos.'}],
        'filter_scenarios':[{'name':'pessoa_fisica','table':'processos','column':'tipo_pessoa','operator':'=','values':['F'],'terms':['pessoa física','pessoas físicas'],'description':'Para pessoa física; não aplicar automaticamente a denominadores gerais.'}]})


def valid_rows(path, table):
    yield ([{'gcpj':'0001','tipo_pessoa':'F'}, {'gcpj':'0002','tipo_pessoa':'J'}] if table.name=='processos' else
           [{'evento_id':1,'gcpj':'0001','valor':10}, {'evento_id':2,'gcpj':'0001','valor':20}, {'evento_id':3,'gcpj':'0002','valor':40}])


@pytest.mark.parametrize('invalid,code', [({'gcpj':'0003','tipo_pessoa':None},'NULL_NOT_ALLOWED'), ({'gcpj':'0003','tipo_pessoa':'X'},'VALUE_NOT_ALLOWED'), ({'gcpj':3,'tipo_pessoa':'F'},'INVALID_TYPE'), ({'gcpj':'0001','tipo_pessoa':'F'},'PRIMARY_KEY_DUPLICATE')])
def test_build_diagnostic_and_previous_snapshot(tmp_path, monkeypatch, invalid, code):
    catalog = sample_catalog(tmp_path, monkeypatch)
    build_database(catalog, valid_rows)
    previous = (tmp_path/'test.sqlite3').read_bytes()
    def batches(path, table):
        yield from valid_rows(path, table)
        if table.name=='processos':
            yield [invalid]
    with pytest.raises(BuildError) as error:
        build_database(catalog, batches)
    detail = error.value.details
    assert detail['codigo']==code and detail['arquivo']=='processos.parquet' and detail['linha_dados']==3
    assert detail['coluna'] and detail['correcao']
    assert '0003' not in json.dumps(detail)
    assert (tmp_path/'test.sqlite3').read_bytes()==previous


def test_multi_join_cte_and_filter_trace(tmp_path, monkeypatch):
    catalog=sample_catalog(tmp_path, monkeypatch)
    build_database(catalog, valid_rows)
    sql="WITH e AS (SELECT gcpj,SUM(valor) AS total FROM eventos GROUP BY gcpj HAVING SUM(valor)>0) SELECT COUNT(DISTINCT p.gcpj), SUM(e.total) FROM processos p JOIN e ON p.gcpj=e.gcpj WHERE p.tipo_pessoa='F'"
    assert execute_query(catalog,sql)['linhas']==[[1,30]]
    clauses=trace_filters(sql)
    assert clauses==['HAVING SUM(valor)>0','ON p.gcpj=e.gcpj',"WHERE p.tipo_pessoa='F'"]
    assert matching_scenarios('Qual total de PESSOAS FÍSICAS?',catalog.prompt_metadata())[0]['name']=='pessoa_fisica'
    assert not matching_scenarios('Qual total geral?',catalog.prompt_metadata())
    assert trace_filters("SELECT 'WHERE fake' FROM processos -- HAVING fake\nWHERE gcpj='0001'")==["WHERE gcpj='0001'"]
    class Fake:
        configured=True
        qa_configured=True
        def generate_text(self, prompt, *, max_tokens):
            assert 'join_relationships' in prompt and 'matched_filter_scenarios' in prompt
            return json.dumps({'route':'data','sql':sql,'explanation':'Filtra pessoa física.'})
    from applications.chatbot.backend.analytics import service
    monkeypatch.setattr(service, 'load_catalog', lambda:catalog)
    result=ChatService(Settings(),Fake()).ask('Valor das pessoas físicas?', 'dados').consulta
    assert result.filtros_sql==clauses and 'tipo_pessoa' in result.cenarios_considerados[0]


class WorkflowBridge:
    configured=True
    qa_configured=True
    def __init__(self): self.calls=[]
    def answer_question(self, question):
        payload=json.loads(question.split('\n',1)[1]); gcpj=payload['gcpj']; self.calls.append(payload)
        if gcpj=='0002': raise RuntimeError('conteúdo interno não deve sair')
        if gcpj=='0003': return json.dumps({'gcpj':'OUTRO','dados':{'campo':'não exportar'}})
        return json.dumps({'gcpj':gcpj,'dados':{'valor':'=1+1','resumo':'Exemplo fictício'}})


def test_workflow_http_and_export():
    app=create_app(Settings()); bridge=WorkflowBridge(); app.state.chat_service=ChatService(Settings(),bridge)
    with TestClient(app) as client:
        base='/api/v3/ai-ready/chat/lote'
        invalid=client.post(base,files={'file':('lista.csv',b'wrong\n0001\n','text/csv')},data={'prompt':'Extrair valor'})
        assert invalid.status_code==422 and not bridge.calls
        response=client.post(base,files={'file':('lista.csv',b'gcpj\n0001\n0002\n0003\n0001\n','text/csv')},data={'prompt':'Extrair valor'})
        assert response.status_code==202,response.text
        token=response.json()['token']
        assert client.post(base+'/status',json={'token':'x'*43}).status_code==404
        for _ in range(100):
            status=client.post(base+'/status',json={'token':token}).json()
            if status['status']!='processando': break
            time.sleep(.02)
        assert status['status']=='concluido' and status['total']==3 and status['duplicados']==1
        assert (status['respondidos'],status['erros'],status['revisar'])==(1,1,1)
        result=client.post(base+'/baixar',json={'token':token})
        assert result.status_code==200
        workbook=load_workbook(io.BytesIO(result.content)); sheet=workbook['Resultados']
        values=list(sheet.values); assert [r[0] for r in values[1:]]==['0001','0002','0003']
        assert sheet['A2'].data_type=='s' and sheet.cell(2,4).data_type=='s' and sheet.cell(2,4).value=='=1+1'
        assert 'não exportar' not in str(values) and 'conteúdo interno' not in str(values)
        assert len(bridge.calls)==3 and all(c['pedido']=='Extrair valor' for c in bridge.calls)
        workbook.close()


def test_workflow_invalid_json_marked_for_review():
    result=_parse_answer('0001','Texto sem JSON')
    assert result['status']=='revisar' and not result['dados']
