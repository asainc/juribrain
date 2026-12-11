"""Adaptador de leitura Parquet, usado somente pela importação administrativa."""
from .catalog import Table


def parquet_batches(path, table: Table):
    """Lê em lotes e exige nomes e tipos compatíveis com o catálogo aprovado."""
    try:
        import pyarrow as pa
        import pyarrow.parquet as pq
    except ImportError:
        raise RuntimeError('Instale applications/chatbot/requirements-analytics.txt para importar Parquet.') from None
    source = pq.ParquetFile(path)
    names = [column.name for column in table.columns]
    if len(source.schema_arrow.names) != len(set(source.schema_arrow.names)) or not set(names) <= set(source.schema_arrow.names):
        raise ValueError(f'Colunas ausentes ou duplicadas: {table.name}')
    checks = {'TEXT': lambda t: pa.types.is_string(t) or pa.types.is_large_string(t),
              'DATE': lambda t: pa.types.is_date(t) or pa.types.is_string(t),
              'INTEGER': pa.types.is_integer,
              'REAL': lambda t: pa.types.is_floating(t) or pa.types.is_integer(t)}
    for column in table.columns:
        if not checks[column.type](source.schema_arrow.field(column.name).type):
            raise ValueError(f'Tipo Parquet incompatível: {table.name}.{column.name}')
    # Colunas não declaradas nunca são importadas, ainda que existam no arquivo.
    for batch in source.iter_batches(batch_size=10000, columns=names):
        yield batch.to_pylist()
