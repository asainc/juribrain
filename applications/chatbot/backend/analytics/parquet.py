"""Adaptador de leitura Parquet, usado somente pela importação administrativa."""
from .catalog import Table
from .diagnostics import BuildError


def parquet_batches(path, table: Table):
    """Lê em lotes e exige nomes e tipos compatíveis com o catálogo aprovado."""
    try:
        import pyarrow as pa
        import pyarrow.parquet as pq
    except ImportError:
        raise BuildError('DEPENDENCY_MISSING', 'Instale applications/chatbot/requirements-analytics.txt.') from None
    source = pq.ParquetFile(path)
    names = [column.name for column in table.columns]
    if len(source.schema_arrow.names) != len(set(source.schema_arrow.names)) or not set(names) <= set(source.schema_arrow.names):
        raise BuildError('MISSING_OR_DUPLICATE_COLUMNS', 'Alinhe os nomes do Parquet ao catálogo e remova nomes repetidos.', column=', '.join(sorted(set(names) - set(source.schema_arrow.names))) or None)
    checks = {'TEXT': lambda t: pa.types.is_string(t) or pa.types.is_large_string(t),
              'DATE': lambda t: pa.types.is_date(t) or pa.types.is_string(t),
              'INTEGER': pa.types.is_integer,
              'REAL': lambda t: pa.types.is_floating(t) or pa.types.is_integer(t)}
    for column in table.columns:
        if not checks[column.type](source.schema_arrow.field(column.name).type):
            raise BuildError('PARQUET_TYPE_MISMATCH', 'Converta a coluna na origem ou revise o tipo aprovado no catálogo.', column=column.name, expected=column.type, actual=str(source.schema_arrow.field(column.name).type)[:160])
    # Colunas não declaradas nunca são importadas, ainda que existam no arquivo.
    for batch in source.iter_batches(batch_size=10000, columns=names):
        yield batch.to_pylist()
