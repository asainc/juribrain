"""Importa identificadores e delimita a carteira antes da execução do SQL da IA."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import logging
import re
import sqlite3
import unicodedata
import zipfile
from dataclasses import dataclass
from time import monotonic

from .catalog import ROOT, Catalog
from ..errors import ServiceError

logger = logging.getLogger('ai_ready')
MAX_BYTES = 5 * 1024 * 1024
MAX_IDS = 5000
MAX_SCOPE_ROWS = 100000
MAX_SCOPE_BYTES = 64 * 1024 * 1024
IDENTIFIER_TYPES = ('processo_id', 'gcpj', 'cnj', 'conectajur')


@dataclass(frozen=True)
class ProcessScope:
    """Identificadores únicos, conservados apenas durante a requisição."""
    kind: str
    ids: tuple[str, ...]
    duplicates: int
    digest: str

    def summary(self):
        return {'tipo': self.kind, 'enviados': len(self.ids), 'duplicados': self.duplicates, 'arquivo_sha256': self.digest}


def parse_process_list(content: bytes, filename: str, kind: str, *, batch: bool = False) -> ProcessScope:
    """Lê somente a coluna escolhida, sem executar fórmulas nem converter números imprecisos."""
    if kind not in IDENTIFIER_TYPES or not content or len(content) > MAX_BYTES:
        raise ServiceError('Selecione um tipo válido e um arquivo de até 5 MB.', 422, code='PROCESS_LIST_INVALID')
    ext = filename.lower().rsplit('.', 1)[-1]
    workbook = None
    try:
        if ext == 'csv':
            text = content.decode('utf-8-sig')
            try:
                dialect = csv.Sniffer().sniff(text[:8192], delimiters=',;\t')
            except csv.Error:
                dialect = 'excel'
            rows = csv.reader(io.StringIO(text), dialect, strict=True)
        elif ext == 'xlsx':
            # Limita expansão do ZIP e bloqueia formatos ativos antes de abrir.
            with zipfile.ZipFile(io.BytesIO(content)) as archive:
                if len(archive.infolist()) > 1000 or sum(x.file_size for x in archive.infolist()) > 30 * 1024 * 1024:
                    raise ValueError('Planilha excede o limite descompactado.')
                if any('vbaproject' in x.filename.lower() for x in archive.infolist()):
                    raise ValueError('Macros não são permitidas.')
            from openpyxl import load_workbook
            workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=False, keep_links=False)
            sheet = workbook.worksheets[0]
            if (sheet.max_row or 0) > MAX_IDS + 1 or (sheet.max_column or 0) > 100:
                raise ValueError('Planilha excede 5.000 linhas de dados ou 100 colunas.')
            sheet.reset_dimensions()
            rows = sheet.iter_rows(values_only=not batch)
        else:
            raise ValueError('Use CSV ou Excel .xlsx (não .xls).')
        header = next(rows, ())
        if batch and ext == 'xlsx':
            header = [cell.value for cell in header]
        names = [str(x or '').strip().lower() for x in header]
        if batch and kind == 'gcpj':
            aliases = {'gcpj', 'numero gcpj', 'numero do gcpj', 'nr gcpj', 'nº gcpj', 'n° gcpj', 'no gcpj'}
            def header_name(name):
                normalized = ''.join(c for c in unicodedata.normalize('NFKD', name) if not unicodedata.combining(c)).replace('_', ' ').strip()
                return kind if normalized in aliases else name
            names = [header_name(name) for name in names]
        if names.count(kind) != 1 or len(names) > 100:
            raise ValueError(f'Inclua uma única coluna com o cabeçalho {kind}.')
        index = names.index(kind)
        unique = {}
        duplicates = 0
        for number, row in enumerate(rows, 2):
            if number > MAX_IDS + 1 or len(row) > 100:
                raise ValueError('Limite de 5.000 linhas de dados e 100 colunas.')
            number_format = None
            if batch and ext == 'xlsx':
                number_format = getattr(row[index], 'number_format', None) if index < len(row) else None
                row = tuple(cell.value for cell in row)
            value = row[index] if index < len(row) else None
            if value is None or value == '':
                if any(cell is not None and cell != '' for cell in row):
                    raise ValueError(f'Identificador vazio na linha {number}.')
                continue
            # No lote, aceita números inteiros seguros do Excel. Não tenta recuperar zeros perdidos.
            if batch and ext == 'xlsx' and type(value) in (int, float):
                if 0 <= value <= 999999999999999 and int(value) == value:
                    value = str(int(value))
                    if isinstance(number_format, str) and re.fullmatch(r'0{2,80}', number_format):
                        value = value.zfill(len(number_format))
                else:
                    raise ValueError(f'GCPJ numérico inválido na linha {number}. Use texto para IDs longos ou com zeros à esquerda.')
            # IDs longos e zeros já perdidos exigem texto na origem.
            if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._/-]{0,79}', value.strip()):
                raise ValueError(f'Identificador inválido na linha {number}. Use texto, sem fórmulas ou notação científica.')
            value = value.strip()
            if re.fullmatch(r'\d+(?:\.\d+)?[eE][+-]?\d+', value):
                raise ValueError(f'Notação científica na linha {number}. Use texto.')
            if value in unique:
                duplicates += 1
            unique[value] = None
        if not unique:
            raise ValueError('Nenhum identificador válido encontrado.')
        scope = ProcessScope(kind, tuple(unique) if batch else tuple(sorted(unique)), duplicates, hashlib.sha256(content).hexdigest())
        logger.info('process_list_parsed count=%s duplicates=%s kind=%s', len(unique), duplicates, kind)
        return scope
    except (ValueError, csv.Error) as exc:
        # UnicodeDecodeError contém bytes do arquivo; nunca os devolve.
        message = 'CSV deve estar em UTF-8.' if isinstance(exc, UnicodeError) else str(exc)
        raise ServiceError(message, 422, code='PROCESS_LIST_INVALID') from None
    except Exception:
        raise ServiceError('Não foi possível ler o arquivo. Confira se é um CSV UTF-8 ou XLSX válido.', 422, code='PROCESS_LIST_INVALID') from None
    finally:
        if workbook is not None:
            workbook.close()


def scope_mapping(catalog: Catalog, kind: str) -> dict[str, str]:
    """Só tabelas explicitamente mapeadas a colunas TEXT são disponibilizadas."""
    try:
        config = json.loads((ROOT / 'config' / 'process_scope.json').read_text(encoding='utf-8'))
        mapping = config.get(kind, {})
    except (OSError, ValueError, AttributeError):
        raise ServiceError('Configuração process_scope.json ausente ou inválida.', 422, code='PROCESS_SCOPE_MAPPING') from None
    tables = {t.name: {c.name: c.type for c in t.columns} for t in catalog.tables}
    if not isinstance(mapping, dict) or not mapping or any(t not in tables or not isinstance(c, str) or tables[t].get(c) != 'TEXT' for t, c in mapping.items()):
        raise ServiceError('Tipo de identificador sem mapeamento válido. Configure process_scope.json com colunas TEXT do catálogo.', 422, code='PROCESS_SCOPE_MAPPING')
    return mapping


def scoped_catalog(catalog: Catalog, mapping: dict[str, str]) -> dict:
    """Mantém regras e relações pertinentes; nunca inclui IDs ou conteúdo do arquivo."""
    metadata = catalog.prompt_metadata()
    metadata['tables'] = [t for t in metadata['tables'] if t['name'] in mapping]
    # Relações são texto livre: não oferece referências a tabelas excluídas.
    metadata['relationships'] = [r for r in metadata['relationships'] if not any(t.name not in mapping and re.search(r'\b' + re.escape(t.name) + r'\b', r) for t in catalog.tables)]
    metadata['join_relationships'] = [r for r in metadata['join_relationships'] if r['left_table'] in mapping and r['right_table'] in mapping]
    metadata['filter_scenarios'] = [r for r in metadata['filter_scenarios'] if r['table'] in mapping]
    return metadata


def materialize_scope(source: sqlite3.Connection, catalog: Catalog, scope: ProcessScope, mapping: dict[str, str]):
    """Cria banco efêmero contendo exclusivamente linhas autorizadas pela lista.

    O SQL gerado nunca é executado na conexão da carteira completa. Limites evitam
    cópia descontrolada; não há fallback para consulta sem filtro.
    """
    isolated = sqlite3.connect(':memory:')
    matched = set()
    total_rows = total_bytes = 0
    start = monotonic()
    source.set_progress_handler(lambda: int(monotonic() - start > catalog.timeout_seconds), 1000)
    try:
        for table in catalog.tables:
            if table.name not in mapping:
                continue
            key = mapping[table.name]
            names = [c.name for c in table.columns]
            columns = ', '.join(f'"{c.name}"' for c in table.columns)
            definitions = ', '.join(f'"{c.name}" {"TEXT" if c.type == "DATE" else c.type}' for c in table.columns)
            isolated.execute(f'CREATE TABLE "{table.name}" ({definitions})')
            # JSON é parâmetro, não SQL; comparação exata preserva zeros e pontuação.
            cursor = source.execute(f'SELECT {columns} FROM "{table.name}" WHERE "{key}" COLLATE BINARY IN (SELECT value FROM json_each(?))', (json.dumps(scope.ids),))
            placeholders = ','.join('?' for _ in names)
            for batch in iter(lambda: cursor.fetchmany(500), []):
                total_rows += len(batch)
                total_bytes += sum(sum(len(v.encode('utf-8')) if isinstance(v, str) else 16 for v in row) for row in batch)
                if total_rows > MAX_SCOPE_ROWS or total_bytes > MAX_SCOPE_BYTES or monotonic() - start > catalog.timeout_seconds:
                    raise ValueError('Escopo excede limites de materialização.')
                matched.update(row[names.index(key)] for row in batch)
                isolated.executemany(f'INSERT INTO "{table.name}" VALUES ({placeholders})', batch)
            isolated.execute(f'CREATE INDEX "scope_index_{table.name}" ON "{table.name}" ("{key}")')
        isolated.commit()
        isolated.execute('PRAGMA query_only=ON')
        isolated.execute('PRAGMA trusted_schema=OFF')
        isolated.execute('PRAGMA temp_store=MEMORY')
        summary = {**scope.summary(), 'encontrados': len(matched), 'nao_encontrados': len(scope.ids) - len(matched)}
        logger.info('process_scope_materialized matched=%s missing=%s rows=%s', len(matched), summary['nao_encontrados'], total_rows)
        return isolated, summary
    except Exception:
        isolated.close()
        raise
    finally:
        source.set_progress_handler(None, 0)
