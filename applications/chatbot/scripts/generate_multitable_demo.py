"""Gera somente Parquets fictícios para o catálogo de exemplo; não publica a base."""
from pathlib import Path


def main():
    """Preserva o catálogo ativo e usa tipos explicitamente definidos."""
    import pyarrow as pa
    import pyarrow.parquet as pq
    directory = Path(__file__).resolve().parents[1] / 'examples'
    processes = pa.table({'gcpj': pa.array(['DEMO-0001','DEMO-0002','DEMO-0003'], type=pa.string()),
                          'tipo_pessoa':['F','J','F'], 'status':['Ativo','Ativo','Encerrado'], 'uf':['SP','RJ','SP']})
    events = pa.table({'evento_id':['EV-1','EV-2','EV-3','EV-4'], 'gcpj':['DEMO-0001','DEMO-0001','DEMO-0002','DEMO-0003'],
                       'data_evento':['2026-01-01','2026-05-01','2026-04-01','2025-01-01'],
                       'valor_centavos':pa.array([1000,2000,4000,None],type=pa.int64())})
    pq.write_table(processes, directory/'multitable_processos.parquet')
    pq.write_table(events, directory/'multitable_eventos.parquet')
    print('Parquets fictícios gerados. Consulte GUIA_DATABASES_E_WORKFLOW.md para ativar o catálogo de exemplo.')


if __name__ == '__main__':
    main()
