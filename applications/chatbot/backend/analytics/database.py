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
from .diagnostics import BuildError, DuplicateKeyError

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
    def invalid(code, correction, expected=None):
        return BuildError(code, correction, column=column.name, expected=expected,
                          actual=type(value).__name__)

    if value is None:
        if not column.nullable:
            raise invalid('NULL_NOT_ALLOWED', 'Trate os nulos na origem ou aprove nullable=true no catálogo.', 'não nulo')
        return None
    if column.type == 'DATE':
        if type(value) is date:
            value = value.isoformat()
        try:
            valid = isinstance(value, str) and date.fromisoformat(value).isoformat() == value
        except ValueError:
            valid = False
        if not valid:
            raise invalid('INVALID_DATE', 'Converta a coluna para date ou texto ISO YYYY-MM-DD.', 'DATE')
    elif column.type == 'TEXT' and not isinstance(value, str):
        raise invalid('INVALID_TYPE', 'Converta a coluna na origem para texto, preservando zeros.', 'TEXT')
    elif column.type == 'INTEGER' and (type(value) is not int or not -(2**63) <= value < 2**63):
        raise invalid('INVALID_TYPE_OR_RANGE', 'Use inteiro de 64 bits; revise o tipo e o intervalo.', 'INTEGER')
    elif column.type == 'REAL' and (type(value) not in (int, float) or not math.isfinite(value)):
        raise invalid('INVALID_TYPE_OR_RANGE', 'Use número finito; trate NaN e infinito.', 'REAL')
    if isinstance(value, str) and len(value) > 10000:
        raise invalid('TEXT_TOO_LONG', 'Revise o conteúdo ou limite aprovado de 10.000 caracteres.', 'até 10000 caracteres')
    if column.allowed_values and value not in column.allowed_values:
        raise invalid('VALUE_NOT_ALLOWED', 'Padronize o domínio na origem ou revise allowed_values no catálogo com o responsável.')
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
                context = {'arquivo': table.parquet, 'tabela': table.name}
                try:
                    checksum = file_hash(source)
                    definitions = [f'"{c.name}" {"TEXT" if c.type == "DATE" else c.type}' + ('' if c.nullable else ' NOT NULL') for c in table.columns]
                    keys = ', '.join(f'"{key}"' for key in table.primary_key)
                    connection.execute(f'CREATE TABLE "{table.name}" ({", ".join(definitions)}, PRIMARY KEY ({keys}))')
                    placeholders = ','.join('?' for _ in table.columns)
                    statement = f'INSERT INTO "{table.name}" VALUES ({placeholders})'
                    count = 0
                    for batch in read_batches(source, table):
                        rows = []
                        for offset, row in enumerate(batch, 1):
                            try:
                                rows.append(tuple(normalize(row[c.name], c) for c in table.columns))
                            except BuildError as error:
                                raise error.locate(linha_dados=count + offset)
                            except KeyError:
                                raise BuildError('MISSING_COLUMN', 'Inclua todas as colunas declaradas no Parquet.').locate(linha_dados=count + offset) from None
                        # Savepoint permite localizar a linha da chave duplicada sem penalizar o caminho normal.
                        connection.execute('SAVEPOINT import_batch')
                        try:
                            connection.executemany(statement, rows)
                        except sqlite3.IntegrityError:
                            connection.execute('ROLLBACK TO import_batch')
                            for offset, row in enumerate(rows, 1):
                                try:
                                    connection.execute(statement, row)
                                except sqlite3.IntegrityError:
                                    raise DuplicateKeyError('PRIMARY_KEY_DUPLICATE', 'Elimine duplicidades ou revise a granularidade e a chave primária.', column=', '.join(table.primary_key)).locate(linha_dados=count + offset) from None
                            raise BuildError('INTEGRITY_ERROR', 'Revise as restrições da tabela.') from None
                        finally:
                            connection.execute('RELEASE import_batch')
                        count += len(rows)
                    for index, columns in enumerate(table.indexes):
                        names = ', '.join(f'"{column}"' for column in columns)
                        connection.execute(f'CREATE INDEX "idx_{table.name}_{index}" ON "{table.name}" ({names})')
                    if file_hash(source) != checksum:
                        raise BuildError('SOURCE_CHANGED', 'Imobilize o arquivo durante o build e execute novamente.')
                    manifest['tables'][table.name] = {'rows': count, 'sha256': checksum}
                except BuildError as error:
                    raise error.locate(**context) from None
                except FileNotFoundError:
                    raise BuildError('FILE_NOT_FOUND', 'Confira o caminho parquet relativo à aplicação.').locate(**context) from None
                except PermissionError:
                    raise BuildError('FILE_PERMISSION', 'Confira permissão de leitura do Parquet e gravação da base.').locate(**context) from None
                except sqlite3.Error:
                    raise BuildError('SQLITE_BUILD_ERROR', 'Confira espaço em disco, permissões, índices e esquema.').locate(**context) from None
                except Exception as error:
                    raise BuildError('PARQUET_READ_ERROR', 'Confira instalação do PyArrow e integridade do Parquet.', actual=type(error).__name__).locate(**context) from None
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
