"""Exporta a tabela já exibida, sem executar SQL ou fórmulas do conteúdo."""
from __future__ import annotations

import io
import json
import logging
import math

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from ..contracts.process import SqlQueryResult
from ..errors import ServiceError

logger = logging.getLogger('ai_ready')


def build_result_workbook(result: SqlQueryResult) -> bytes:
    """Gera XLSX a partir do snapshot do cliente, preservando tipos e limitando recursos."""
    if not 1 <= len(result.colunas) <= 100 or len(result.linhas) > 500 or any(len(row) != len(result.colunas) for row in result.linhas) or len(result.model_dump_json().encode()) > 350000:
        raise ServiceError('Tabela inválida ou acima do limite de exportação.', 422, code='EXPORT_INVALID')
    workbook = Workbook()
    try:
        sheet = workbook.active
        sheet.title = 'Resultado'
        meta = workbook.create_sheet('Consulta')

        def put(cell, value):
            # Strings são sempre literais, inclusive =, +, - e @. IDs textuais mantêm zeros.
            if isinstance(value, str):
                if ILLEGAL_CHARACTERS_RE.search(value) or len(value) > 32767:
                    raise ServiceError('Texto incompatível com Excel.', 422, code='EXPORT_INVALID')
                cell.value = value
                cell.data_type = 's'
            elif isinstance(value, float) and not math.isfinite(value):
                raise ServiceError('Número não finito.', 422, code='EXPORT_INVALID')
            elif type(value) is int and abs(value) >= 10**15:
                # Excel limita a precisão numérica a 15 dígitos.
                cell.value = str(value)
                cell.data_type = 's'
            else:
                cell.value = value

        def fill(target, rows):
            widths = {}
            for i, row in enumerate(rows, 1):
                for j, value in enumerate(row, 1):
                    cell = target.cell(i, j)
                    put(cell, value)
                    if i == 1:
                        cell.fill = PatternFill('solid', fgColor='A51F3D')
                        cell.font = Font(color='FFFFFF', bold=True)
                    elif i % 2 == 0:
                        cell.fill = PatternFill('solid', fgColor='F5F6F8')
                    cell.alignment = Alignment(vertical='top', wrap_text=target is meta)
                    widths[j] = max(widths.get(j, 12), min(55, len(str(value or '')) + 3))
            for j, width in widths.items():
                target.column_dimensions[get_column_letter(j)].width = width
            target.freeze_panes = 'A2'

        fill(sheet, [result.colunas, *result.linhas])
        sheet.auto_filter.ref = sheet.dimensions
        metadata = [['Campo', 'Valor'], ['Origem', 'Base fictícia' if result.base_sintetica else 'Base publicada'], ['Catálogo', result.versao_catalogo], ['SHA-256 catálogo', result.catalogo_sha256], ['Linhas exportadas', len(result.linhas)], ['Resultado parcial', 'Sim - limite de linhas atingido' if result.truncado else 'Não'], ['Interpretação proposta', result.interpretacao], ['SQL executado', result.sql], ['Nota', 'Exportação do resultado exibido no cliente; não é uma nova consulta nem certificação de autenticidade.']]
        for clause in result.filtros_sql:
            metadata.append(['Restrição SQL executada', clause])
        for scenario in result.cenarios_considerados:
            metadata.append(['Cenário identificado (não comprova aplicação)', scenario])
        for name, digest in result.fontes.items():
            metadata.append([f'Fonte: {name}', digest])
        if result.escopo:
            for key, value in result.escopo.model_dump().items():
                metadata.append([f'Escopo: {key}', value])
        fill(meta, metadata)
        for i in range(2, meta.max_row + 1):
            value = str(meta.cell(i, 2).value or '')
            meta.row_dimensions[i].height = min(150, max(18, (len(value) // 50 + 1) * 15))
        buffer = io.BytesIO()
        workbook.save(buffer)
        logger.info('analytics_export_completed rows=%s columns=%s truncated=%s', len(result.linhas), len(result.colunas), result.truncado)
        return buffer.getvalue()
    finally:
        workbook.close()
