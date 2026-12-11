"""Orquestra roteamento, geração SQL e resposta baseada na execução real."""
from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from applications.chatbot.backend.errors import ServiceError
from .catalog import ROOT, load_catalog
from .database import execute_query, open_database

logger = logging.getLogger('ai_ready')


class Plan(BaseModel):
    model_config = ConfigDict(extra='forbid')
    route: Literal['data', 'corporate', 'clarify']
    sql: str | None = Field(max_length=12000)
    explanation: str = Field(min_length=1, max_length=1000)


class AnalyticsService:
    """Usa a Bridge existente e nunca envia resultados ao modelo de linguagem."""

    def __init__(self, settings, bridge):
        self.settings = settings
        self.bridge = bridge

    def _ready_catalog(self):
        """Valida uma única versão do catálogo, inclusive no momento da consulta."""
        catalog = load_catalog()
        if catalog.synthetic and self.settings.environment != 'local':
            raise ValueError('Base sintética somente no ambiente local.')
        if not self.bridge.configured:
            raise ValueError('Geração de texto não configurada.')
        connection, _ = open_database(catalog)
        connection.close()
        return catalog

    def available(self) -> bool:
        """A base precisa existir e estar sincronizada; demo é bloqueada fora do local."""
        try:
            self._ready_catalog()
            return True
        except (OSError, ValueError, sqlite3.Error, KeyError, TypeError):
            return False

    def ask(self, question: str, mode: str):
        """Retorna None somente quando o roteador autoriza o Q&A existente."""
        try:
            catalog = self._ready_catalog()
        except (OSError, ValueError, sqlite3.Error, KeyError, TypeError):
            raise ServiceError('Consulta de dados indisponível. Configure text_generator e publique uma base compatível; para perguntas gerais, selecione Assistente corporativo.', 503, code='ANALYTICS_UNAVAILABLE') from None
        prompt = (ROOT / 'prompts' / 'analytics_sql.md').read_text(encoding='utf-8') + '\n' + json.dumps({'mode': mode, 'question': question, 'catalog': catalog.prompt_metadata()}, ensure_ascii=False)
        if len(prompt) > self.settings.bradesco_prompt_max_chars:
            raise ServiceError('Catálogo excede o limite de contexto. Reduza ou segregue os metadados.', 422, code='ANALYTICS_CONTEXT_LIMIT')
        raw = self.bridge.generate_text(prompt, max_tokens=3500).strip()
        if raw.startswith('```json') and raw.endswith('```'):
            raw = raw[7:-3].strip()
        try:
            plan = Plan.model_validate_json(raw)
            if (plan.route == 'data' and not plan.sql) or (plan.route != 'data' and plan.sql is not None):
                raise ValueError('Plano inconsistente.')
        except (ValidationError, ValueError):
            logger.warning('analytics_plan_rejected')
            raise ServiceError('A IA não gerou um plano de consulta válido. Reformule a pergunta.', 422, code='ANALYTICS_INVALID_PLAN') from None
        logger.info('analytics_route mode=%s route=%s', mode, plan.route)
        if plan.route == 'corporate' and mode == 'auto':
            return None
        if plan.route != 'data':
            return {'resposta': plan.explanation if plan.route == 'clarify' else 'A pergunta não pode ser respondida pelas tabelas cadastradas.', 'aviso': 'Nenhuma consulta foi executada.', 'origem': 'esclarecimento'}
        try:
            result = execute_query(catalog, plan.sql)
        except (sqlite3.Error, ValueError, OSError, KeyError, TypeError):
            logger.warning('analytics_query_rejected sql_sha256=%s', hashlib.sha256(plan.sql.encode()).hexdigest())
            raise ServiceError('A consulta não foi executada ou excedeu os limites. Revise a pergunta e os metadados; nenhum resultado foi inferido.', 422, code='ANALYTICS_QUERY_REJECTED') from None
        logger.info('analytics_query_completed sql_sha256=%s catalog=%s rows=%s truncated=%s', hashlib.sha256(plan.sql.encode()).hexdigest(), catalog.digest(), len(result['linhas']), result['truncado'])
        rows = result['linhas']
        if not rows:
            answer = 'A consulta não retornou linhas.'
        elif len(rows) == 1 and len(result['colunas']) == 1:
            value = rows[0][0]
            answer = f'Resultado: {value if value is not None else "sem valor (NULL)"}.'
        else:
            answer = f'A consulta retornou {len(rows)} linha(s) exibida(s). Confira a tabela de resultados.'
        if result['truncado']:
            answer += ' Resultado parcial: refine a pergunta para ver menos linhas.'
        return {'resposta': answer, 'aviso': 'Base fictícia de demonstração.' if catalog.synthetic else 'Resultado da base publicada; valide a interpretação e a atualização dos dados.', 'origem': 'sql', 'consulta': {'sql': plan.sql, 'interpretacao': plan.explanation, 'versao_catalogo': catalog.version, 'base_sintetica': catalog.synthetic, **result}}
