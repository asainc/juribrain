"""Planejamento de campos e extração local com escopo de GCPJ exato."""
from __future__ import annotations

import json
import logging
import re
import sqlite3
import unicodedata
from dataclasses import dataclass
from time import monotonic
from typing import Any

from ..analytics import catalog as catalog_module
from ..analytics.database import open_database
from ..errors import ServiceError

logger = logging.getLogger('ai_ready')
MAX_FIELDS = 30


@dataclass(frozen=True)
class ExtractionField:
    """Coluna estável para todo o lote e instrução específica da extração."""
    name: str
    request: str
    local_safe: bool = False


def normalized(value: str) -> str:
    """Compara somente aliases exatos, sem correspondência aproximada."""
    return ' '.join(''.join(c for c in unicodedata.normalize('NFKD', value.lower())
                           if not unicodedata.combining(c)).replace('_', ' ').split())


def json_candidate(raw: str) -> Any:
    """Aceita JSON integral ou bloco Markdown, sem interpretar código."""
    text = raw.strip()
    match = re.fullmatch(r'```(?:json)?\s*([\s\S]*?)\s*```', text, re.I)
    return json.loads(match.group(1) if match else text,
                      parse_constant=lambda _: (_ for _ in ()).throw(ValueError('Número não finito')))


def _validate_fields(fields: list[ExtractionField]) -> list[ExtractionField]:
    names = [normalized(f.name) for f in fields]
    if not 1 <= len(fields) <= MAX_FIELDS or len(set(names)) != len(names) or any(
        not f.name.strip() or len(f.name) > 120 or not f.request.strip() or len(f.request) > 7400
        or any(ord(c) < 32 for c in f.name) for f in fields
    ):
        raise ValueError('Campos inválidos ou duplicados.')
    return fields


def plan_fields(prompt: str, bridge) -> tuple[list[ExtractionField], str]:
    """Define o esquema uma vez; listas explícitas não consomem tokens de planejamento."""
    # A sintaxe explícita evita inferir divisões semânticas de pedidos complexos.
    explicit = re.fullmatch(r'\s*campos\s*:\s*(.+)', prompt, re.I | re.S)
    simple = re.fullmatch(r'\s*(?:extraia|extrair|liste|listar|informe|informar)\s+(?:os seguintes campos\s*:\s*)?(.+?)\s*[.!]?\s*', prompt, re.I | re.S)
    if explicit or simple:
        body = (explicit or simple).group(1)
        body = re.sub(r'\s+(?:de|para)\s+cada\s+gcpj\s*[.!]?$', '', body, flags=re.I)
        separator = r'[;\n]' if explicit and re.search(r'[;\n]', body) else (r',' if explicit else r'[;,\n]|\s+e\s+')
        parts = [re.sub(r'^\s*(?:[-•]|\d+[.)])\s*', '', p).strip() for p in re.split(separator, body, flags=re.I) if p.strip()]
        # Só trata automaticamente nomes simples; instruções condicionais exigem planejamento.
        clean = [re.sub(r'^(?:o|a|os|as)\s+', '', p, flags=re.I).strip() for p in parts]
        if explicit and not all(clean):
            raise ServiceError('Informe campos não vazios após Campos:.', 422, code='BATCH_FIELDS_INVALID')
        if explicit or (clean and all(re.fullmatch(r'[\wÀ-ÿ ]{1,100}', p) and len(p.split()) <= 7 and not re.search(r'\b(se|quando|caso|apenas|somente|considerando|segundo|conforme|últim[oa]s?|primeir[oa]s?|maior|menor|atual|entre|desde|até|em|com|sem|por|documento|petição|sentença)\b', p, re.I) for p in clean)):
            try:
                return _validate_fields([ExtractionField(p, p, True) for p in clean]), 'lista explícita' if explicit else 'lista simples'
            except ValueError:
                raise ServiceError('Use até 30 campos com nomes distintos e até 120 caracteres.', 422, code='BATCH_FIELDS_INVALID') from None
    # Sem IDs ou registros: o gerador recebe apenas o pedido e devolve a estrutura.
    if getattr(bridge, 'configured', False) and callable(getattr(bridge, 'generate_text', None)):
        instruction = ('Decomponha o pedido de extração em até 30 campos independentes para uma tabela, '
                       'uma linha por GCPJ. Preserve todas as condições, fonte, recorte temporal e formato '
                       'em cada instrução pertinente. Não responda ao pedido nem invente valores. '
                       'Retorne somente JSON {"fields":[{"name":"título curto único",'
                       '"request":"instrução completa para extrair somente este campo","local_safe":false}]}. '
                       'Use local_safe=true exclusivamente se o pedido desse campo for um atributo cadastral simples, '
                       'sem condições, cálculos, fonte documental ou recorte temporal; nesse caso request deve ser '
                       'o nome literal do atributo, igual ao name. Caso contrário mantenha false.\n'
                       + json.dumps({'pedido': prompt}, ensure_ascii=False))
        try:
            raw = json_candidate(bridge.generate_text(instruction, max_tokens=3500))
            if not isinstance(raw, dict) or not isinstance(raw.get('fields'), list):
                raise ValueError('Plano inválido.')
            fields = []
            for item in raw['fields']:
                if not isinstance(item, dict) or not isinstance(item.get('name'), str) or not isinstance(item.get('request'), str):
                    raise ValueError('Campo inválido.')
                # Mesmo com sinalização do planejador, o lookup exige alias exato do catálogo.
                name, request = item['name'].strip(), item['request'].strip()
                local_safe = item.get('local_safe') is True and normalized(name) == normalized(request)
                fields.append(ExtractionField(name, request, local_safe))
            return _validate_fields(fields), 'planejamento IA'
        except Exception as error:
            logger.warning('batch_plan_failed type=%s', type(error).__name__)
            raise ServiceError('Não foi possível estruturar o prompt. Use Campos: data de ajuizamento; valor da causa; assunto (um campo por ponto e vírgula).', 422, code='BATCH_PLAN_INVALID') from None
    raise ServiceError('Para prompts complexos, configure BRADESCO_TEXT_MODEL ou use Campos: campo 1; campo 2; campo 3.', 422, code='BATCH_PLAN_UNAVAILABLE')


class LocalBatchLookup:
    """Consulta somente colunas aprovadas, sem SQL gerado por IA ou dados enviados ao modelo."""

    def __init__(self, environment: str):
        self.connection = None
        self.rules: dict[str, list[tuple[str, str, str, str]]] = {}
        self.reason = 'SQLite não disponível ou sem mapeamento aprovado'
        self.timeout = 5
        try:
            catalog = catalog_module.load_catalog()
            if catalog.synthetic and environment != 'local':
                return
            root = catalog_module.ROOT
            scope_config = json.loads((root / 'config' / 'process_scope.json').read_text(encoding='utf-8'))
            mapping = scope_config.get('gcpj', {})
            if not isinstance(mapping, dict):
                raise ValueError('Mapeamento inválido.')
            tables = {t.name: {c.name: c.type for c in t.columns} for t in catalog.tables}
            # Uma coluna literalmente chamada gcpj e do tipo TEXT também é inequívoca no catálogo.
            mapping = {**{t: 'gcpj' for t, cols in tables.items() if cols.get('gcpj') == 'TEXT'}, **mapping}
            if any(t not in tables or not isinstance(k, str) or tables[t].get(k) != 'TEXT' for t, k in mapping.items()):
                raise ValueError('Mapeamento GCPJ inválido.')
            config_path = root / 'config' / 'batch_local_fields.json'
            config = json.loads(config_path.read_text(encoding='utf-8')) if config_path.exists() else {'fields': []}
            if not isinstance(config, dict) or not isinstance(config.get('fields'), list):
                raise ValueError('Configuração de campos inválida.')
            for table, key in mapping.items():
                for column in tables[table]:
                    self._add(column, table, key, column, 'identity')
            for rule in config['fields']:
                table, column, aliases = rule['table'], rule['column'], rule['aliases']
                transform = rule.get('transform', 'identity')
                if table not in mapping or column not in tables[table] or not isinstance(aliases, list) or not aliases or transform not in ('identity', 'centavos_para_reais') or (transform != 'identity' and tables[table][column] not in ('INTEGER', 'REAL')):
                    raise ValueError('Regra de campo inválida.')
                for alias in aliases:
                    if not isinstance(alias, str) or not normalized(alias):
                        raise ValueError('Alias inválido.')
                    self._add(alias, table, mapping[table], column, transform)
            if self.rules:
                self.connection, _ = open_database(catalog)
                self.timeout = catalog.timeout_seconds
                self.reason = 'SQLite consultado quando existe alias compatível'
        except Exception as error:
            self.close()
            self.rules.clear()
            logger.warning('batch_local_unavailable type=%s', type(error).__name__)

    def _add(self, alias, table, key, column, transform):
        rule = (table, key, column, transform)
        rules = self.rules.setdefault(normalized(alias), [])
        if rule not in rules:
            rules.append(rule)

    def get(self, gcpj: str, field: ExtractionField):
        """Só retorna valor não nulo e inequívoco; conflito/ausência aciona Bridge."""
        if not self.connection or not field.local_safe:
            return None
        rules = self.rules.get(normalized(field.request), [])
        if not rules:
            return None
        values = []
        sources = []
        start = monotonic()
        self.connection.set_progress_handler(lambda: int(monotonic() - start > self.timeout), 1000)
        try:
            for table, key, column, transform in rules:
                # Todos os identificadores foram validados pelo catálogo; GCPJ é parâmetro.
                rows = self.connection.execute(f'SELECT DISTINCT "{column}" FROM "{table}" WHERE "{key}" COLLATE BINARY = ? LIMIT 2', (gcpj,)).fetchall()
                if not rows:
                    continue
                if len(rows) != 1 or rows[0][0] is None or rows[0][0] == '':
                    return None
                value = rows[0][0]
                if not isinstance(value, (str, int, float)):
                    return None
                if transform == 'centavos_para_reais':
                    value = value / 100
                values.append(value)
                sources.append(f'{table}.{column}' + (' (centavos → reais)' if transform != 'identity' else ''))
            if values and all(v == values[0] and type(v) is type(values[0]) for v in values):
                return values[0], 'SQLite: ' + '; '.join(sources)
        except (sqlite3.Error, ValueError, OverflowError):
            logger.warning('batch_local_lookup_failed')
        finally:
            self.connection.set_progress_handler(None, 0)
        return None

    def close(self):
        if self.connection is not None:
            self.connection.close()
            self.connection = None
