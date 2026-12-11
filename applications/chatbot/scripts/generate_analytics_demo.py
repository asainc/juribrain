"""Gera dados sintéticos determinísticos, sem números CNJ ou dados pessoais."""
from datetime import date, timedelta
from applications.chatbot.backend.analytics.catalog import ROOT


def demo_rows():
    """Cria 48 processos com distribuição previsível para testes de regressão."""
    products = ['Cartão de crédito', 'Cartão de crédito', 'Empréstimo pessoal', 'Conta corrente', 'Financiamento', 'Cartão de crédito']
    subjects = ['Cobrança indevida', 'Fraude', 'Revisão contratual', 'Negativação']
    return [dict(processo_id=f'DEMO-{i+1:04d}', produto=products[i % 6], assunto=subjects[i % 4],
                 status='Encerrado' if i % 5 == 0 else 'Ativo', uf=['SP', 'RJ', 'MG', 'PR'][(i // 3) % 4],
                 data_ajuizamento=(date(2024, 1, 1) + timedelta(days=i * 21)).isoformat(),
                 valor_causa_centavos=100000 + i * 37500) for i in range(48)]


def main():
    """Escreve o Parquet de exemplo usando a biblioteca padrão do importador."""
    import pyarrow as pa
    import pyarrow.parquet as pq
    path = ROOT / 'examples' / 'processos_judiciais.parquet'
    pq.write_table(pa.Table.from_pylist(demo_rows()), path)
    print('Parquet sintético criado. Execute o importador para atualizar o banco.')


if __name__ == '__main__':
    main()
