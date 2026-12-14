"""Importação controlada e execução SQL em uma base isolada do ecossistema."""
from __future__ import annotations

import hashlib
import json
import logging
import math
import sqlite3
import tempfile
from datetime import date
from pathlib import Path
from time import monotonic

from .catalog import Catalog, Column, safe_path

logger = logging.getLogger('ai_ready')
FUNCTIONS = frozenset('count sum avg min max total round abs coalesce ifnull nullif lower upper trim ltrim rtrim length substr substring replace instr like glob date datetime time strftime julianday unixepoch cast typeof printf format group_concat concat concat_ws row_number rank dense_rank percent_rank cume_dist ntile lag lead first_value last_value nth_value iif unicode char'.split())


def file_hash(path: Path) -> str:
    """Calcula checksum em blocos, sem carregar o arquivo inteiro em memória."""
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def normalize(value, column: Column):
    """Rejeita tipos incompatíveis e valores não previstos, sem conversão silenciosa."""
    if value is None:
        if not column.nullable:
            raise ValueError(f'Nulo não permitido: {column.name}')
        return None
    if column.type == 'DATE':
        if type(value) is date:
            value = value.isoformat()
        if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
            raise ValueError(f'Data inválida: {column.name}')
    elif column.type == 'TEXT' and not isinstance(value, str):
        raise ValueError(f'Texto inválido: {column.name}')
    elif column.type == 'INTEGER' and type(value) is not int:
        raise ValueError(f'Inteiro inválido: {column.name}')
    elif column.type == 'REAL' and (type(value) not in (int, float) or not math.isfinite(value)):
        raise ValueError(f'Número inválido: {column.name}')
    if isinstance(value, str) and len(value) > 10000:
        raise ValueError(f'Texto excede limite: {column.name}')
    if column.allowed_values and value not in column.allowed_values:
        raise ValueError(f'Valor fora do domínio: {column.name}')
    return value


def build_database(catalog: Catalog, read_batches=None) -> dict:
    """Materializa Parquet em SQLite; troca a base somente após validação integral.

    A função de leitura injetável permite testar o importador sem dependência externa.
    """
    if read_batches is None:
        from .parquet import parquet_batches
        read_batches = parquet_batches
    target = safe_path(catalog.database, '.sqlite3')
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, suffix='.sqlite3', delete=False) as temporary:
        staging = Path(temporary.name)
    manifest = {'catalog_sha256': catalog.digest(), 'tables': {}}
    try:
        with sqlite3.connect(staging) as connection:
            for table in catalog.tables:
                source = safe_path(table.parquet, '.parquet')
                checksum = file_hash(source)
                definitions = [f'"{c.name}" {"TEXT" if c.type == "DATE" else c.type}' + ('' if c.nullable else ' NOT NULL') for c in table.columns]
                keys = ', '.join(f'"{key}"' for key in table.primary_key)
                connection.execute(f'CREATE TABLE "{table.name}" ({", ".join(definitions)}, PRIMARY KEY ({keys}))')
                placeholders = ','.join('?' for _ in table.columns)
                count = 0
                for batch in read_batches(source, table):
                    rows = [tuple(normalize(row[c.name], c) for c in table.columns) for row in batch]
                    connection.executemany(f'INSERT INTO "{table.name}" VALUES ({placeholders})', rows)
                    count += len(rows)
                if file_hash(source) != checksum:
                    raise ValueError('Parquet alterado durante a importação.')
                manifest['tables'][table.name] = {'rows': count, 'sha256': checksum}
            connection.execute('CREATE TABLE analytics_manifest (payload TEXT NOT NULL)')
            connection.execute('INSERT INTO analytics_manifest VALUES (?)', (json.dumps(manifest),))
        connection.close()
        staging.replace(target)
        logger.info('analytics_import_completed tables=%s catalog=%s', len(catalog.tables), catalog.digest())
        return manifest
    finally:
        if 'connection' in locals():
            connection.close()
        staging.unlink(missing_ok=True)


def open_database(catalog: Catalog):
    """Abre somente a base publicada; valida a compatibilidade com o catálogo."""
    target = safe_path(catalog.database, '.sqlite3')
    connection = sqlite3.connect(target.as_uri() + '?mode=ro', uri=True)
    try:
        connection.execute('PRAGMA query_only=ON')
        connection.execute('PRAGMA trusted_schema=OFF')
        connection.execute('PRAGMA temp_store=MEMORY')
        manifest = json.loads(connection.execute('SELECT payload FROM analytics_manifest').fetchone()[0])
        if manifest['catalog_sha256'] != catalog.digest():
            raise ValueError('Catálogo mudou; reconstrua a base.')
        return connection, manifest
    except Exception:
        connection.close()
        raise


def execute_query(catalog: Catalog, sql: str, scope=None, mapping=None) -> dict:
    """Autoriza apenas leitura de colunas cadastradas e funções explicitamente liberadas.

    A proteção usa o compilador SQLite (não uma lista de palavras proibidas).
    """
    import re
    if len(sql) > 12000 or not re.match(r'\s*(SELECT|WITH)\b', sql, re.I):
        raise ValueError('Somente uma instrução SELECT ou WITH é permitida.')
    connection, manifest = open_database(catalog)
    summary = None
    if scope is not None:
        from .process_scope import materialize_scope
        source = connection
        try:
            connection, summary = materialize_scope(source, catalog, scope, mapping)
        finally:
            source.close()
    allowed = {table.name: {column.name for column in table.columns} for table in catalog.tables
               if scope is None or table.name in mapping}
    accessed = set()

    def authorize(action, first, second, database, trigger):
        # COUNT(*) pode gerar leitura de coluna vazia; somente em tabelas aprovadas.
        if action == sqlite3.SQLITE_SELECT:
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_READ and first in allowed and ((database == 'main' and second in allowed[first]) or (database in ('main', None) and second == '')):
            accessed.add(first)
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_FUNCTION and (second or '').lower() in FUNCTIONS:
            return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY

    start = monotonic()
    try:
        connection.set_authorizer(authorize)
        connection.set_progress_handler(lambda: int(monotonic() - start > catalog.timeout_seconds), 1000)
        connection.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 1_000_000)
        connection.setlimit(sqlite3.SQLITE_LIMIT_SQL_LENGTH, 12000)
        connection.setlimit(sqlite3.SQLITE_LIMIT_COLUMN, 100)
        cursor = connection.execute(sql)
        if not accessed or cursor.description is None:
            raise ValueError('A consulta precisa ler pelo menos uma tabela aprovada.')
        columns = [item[0] for item in cursor.description]
        rows = cursor.fetchmany(catalog.max_rows + 1)
        truncated = len(rows) > catalog.max_rows
        result = [list(row) for row in rows[:catalog.max_rows]]
        # Não envia valores binários, não finitos ou resultados de texto excessivos.
        if any(type(value) not in (str, int, float, type(None)) or (isinstance(value, float) and not math.isfinite(value)) or (isinstance(value, str) and len(value) > 10000) for row in result for value in row):
            raise ValueError('Resultado excede os limites de representação.')
        # Inteiros longos não devem perder precisão ao atravessar JSON/JavaScript/Excel.
        result = [[str(value) if type(value) is int and abs(value) >= 10**15 else value for value in row] for row in result]
        if len(json.dumps(result, ensure_ascii=False).encode()) > 256000:
            raise ValueError('Resultado excede o limite de resposta; refine a consulta.')
        return {'colunas': columns, 'linhas': result, 'truncado': truncated,
                'fontes': {name: manifest['tables'][name]['sha256'] for name in sorted(accessed)},
                'catalogo_sha256': manifest['catalog_sha256'], 'escopo': summary}
    finally:
        connection.close()
