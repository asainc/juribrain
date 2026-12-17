"""Catálogo declarativo: apenas tabelas e colunas explicitamente aprovadas."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CATALOG = ROOT / 'config' / 'analytics_catalog.json'
IDENTIFIER = re.compile(r'[a-z][a-z0-9_]{0,62}\Z')


def identifier(value: str) -> str:
    """Restringe identificadores para construir DDL sem interpolação arbitrária."""
    if not IDENTIFIER.fullmatch(value) or value.startswith('sqlite_') or value == 'analytics_manifest':
        raise ValueError('Identificador SQL inválido ou reservado.')
    return value


class Column(BaseModel):
    model_config = ConfigDict(extra='forbid')
    name: str
    type: Literal['TEXT', 'INTEGER', 'REAL', 'DATE']
    description: str = Field(min_length=1, max_length=1000)
    nullable: bool = False
    allowed_values: list[str | int | float] = Field(default_factory=list, max_length=100)
    _validate_name = field_validator('name')(identifier)


class Table(BaseModel):
    model_config = ConfigDict(extra='forbid')
    name: str
    parquet: str
    description: str = Field(min_length=1, max_length=2000)
    grain: str = Field(min_length=1, max_length=1000)
    primary_key: list[str] = Field(min_length=1)
    columns: list[Column] = Field(min_length=1, max_length=100)
    indexes: list[list[str]] = Field(default_factory=list, max_length=30)
    _validate_name = field_validator('name')(identifier)

    @model_validator(mode='after')
    def validate_columns(self):
        """Evita chaves inexistentes e nomes duplicados no catálogo."""
        names = [c.name for c in self.columns]
        if len(names) != len(set(names)) or not set(self.primary_key) <= set(names) or len(set(self.primary_key)) != len(self.primary_key):
            raise ValueError('Colunas ou chave primária inválidas.')
        if any(c.nullable for c in self.columns if c.name in self.primary_key):
            raise ValueError('Chave primária não pode aceitar nulos.')
        if any(not index or len(index) != len(set(index)) or not set(index) <= set(names) for index in self.indexes):
            raise ValueError('Índices devem conter colunas existentes e não duplicadas.')
        return self


class JoinRelationship(BaseModel):
    """Contrato de cruzamento, sem executar ou presumir uma integridade referencial."""
    model_config = ConfigDict(extra='forbid')
    left_table: str
    left_columns: list[str] = Field(min_length=1)
    right_table: str
    right_columns: list[str] = Field(min_length=1)
    cardinality: Literal['1:1', '1:N', 'N:1', 'N:N']
    description: str = Field(min_length=1, max_length=1500)


class FilterScenario(BaseModel):
    """Regra semântica orienta a geração; não é controle de autorização de linhas."""
    model_config = ConfigDict(extra='forbid')
    name: str
    table: str
    column: str
    operator: Literal['=', '!=', 'IN', 'NOT IN', '>', '>=', '<', '<=', 'IS NULL', 'IS NOT NULL']
    values: list[str | int | float] = Field(default_factory=list, max_length=100)
    terms: list[str] = Field(default_factory=list, max_length=30)
    description: str = Field(min_length=1, max_length=1500)
    _validate_name = field_validator('name')(identifier)


class Catalog(BaseModel):
    model_config = ConfigDict(extra='forbid')
    version: str = Field(min_length=1, max_length=100)
    synthetic: bool
    database: str
    tables: list[Table] = Field(min_length=1, max_length=30)
    business_rules: list[str] = Field(default_factory=list, max_length=100)
    relationships: list[str] = Field(default_factory=list, max_length=100)
    join_relationships: list[JoinRelationship] = Field(default_factory=list, max_length=100)
    filter_scenarios: list[FilterScenario] = Field(default_factory=list, max_length=100)
    max_rows: int = Field(default=100, ge=1, le=500)
    timeout_seconds: float = Field(default=5, gt=0, le=30)

    @model_validator(mode='after')
    def validate_tables(self):
        """Impede ambiguidades e caminhos fora da aplicação."""
        names = [t.name for t in self.tables]
        if len(names) != len(set(names)):
            raise ValueError('Tabelas duplicadas.')
        safe_path(self.database, '.sqlite3')
        for table in self.tables:
            safe_path(table.parquet, '.parquet')
        columns = {t.name: {c.name: c for c in t.columns} for t in self.tables}
        for relationship in self.join_relationships:
            left = columns.get(relationship.left_table, {})
            right = columns.get(relationship.right_table, {})
            if len(relationship.left_columns) != len(relationship.right_columns) or not set(relationship.left_columns) <= set(left) or not set(relationship.right_columns) <= set(right):
                raise ValueError('Relação deve referenciar chaves existentes e de mesma dimensão.')
            if any(left[l].type != right[r].type for l, r in zip(relationship.left_columns, relationship.right_columns)):
                raise ValueError('Tipos das chaves de relacionamento incompatíveis.')
        if len({rule.name for rule in self.filter_scenarios}) != len(self.filter_scenarios):
            raise ValueError('Cenários de filtro duplicados.')
        for rule in self.filter_scenarios:
            column = columns.get(rule.table, {}).get(rule.column)
            if column is None:
                raise ValueError('Cenário de filtro referencia coluna inexistente.')
            count = len(rule.values)
            if (rule.operator in ('IS NULL', 'IS NOT NULL') and count != 0 or
                rule.operator in ('IN', 'NOT IN') and count == 0 or
                rule.operator not in ('IS NULL', 'IS NOT NULL', 'IN', 'NOT IN') and count != 1):
                raise ValueError('Quantidade de valores incompatível com operador do filtro.')
            # Mesma validação de domínio e tipo adotada pelo importador.
            from .database import normalize
            for value in rule.values:
                try:
                    normalize(value, column)
                except ValueError:
                    raise ValueError('Tipo ou domínio inválido nos valores do cenário.') from None
        return self

    def digest(self) -> str:
        """Identifica a versão exata do contrato sem divulgar dados."""
        payload = self.model_dump()
        # Catálogos anteriores continuam compatíveis quando não utilizam os novos campos.
        for key in ('join_relationships', 'filter_scenarios'):
            if not payload[key]:
                payload.pop(key)
        for table in payload['tables']:
            if not table['indexes']:
                table.pop('indexes')
        return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()

    def prompt_metadata(self) -> dict:
        """O modelo recebe descrições e regras, nunca arquivos, caminhos ou linhas."""
        return {'tables': [t.model_dump(exclude={'parquet'}) for t in self.tables],
                'business_rules': self.business_rules, 'relationships': self.relationships,
                'join_relationships': [r.model_dump() for r in self.join_relationships],
                'filter_scenarios': [r.model_dump() for r in self.filter_scenarios]}


def safe_path(relative: str, suffix: str) -> Path:
    """Resolve apenas caminhos relativos internos, inclusive após seguir symlinks."""
    path = (ROOT / relative).resolve()
    if Path(relative).is_absolute() or not path.is_relative_to(ROOT.resolve()) or path.suffix != suffix:
        raise ValueError('Caminho do catálogo inválido.')
    return path


def load_catalog(path: Path = DEFAULT_CATALOG) -> Catalog:
    """Carrega configuração a cada solicitação para evitar catálogo obsoleto."""
    return Catalog.model_validate_json(path.read_text(encoding='utf-8'))
