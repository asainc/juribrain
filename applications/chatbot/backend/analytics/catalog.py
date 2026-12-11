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
    allowed_values: list[str] = Field(default_factory=list, max_length=100)
    _validate_name = field_validator('name')(identifier)


class Table(BaseModel):
    model_config = ConfigDict(extra='forbid')
    name: str
    parquet: str
    description: str = Field(min_length=1, max_length=2000)
    grain: str = Field(min_length=1, max_length=1000)
    primary_key: list[str] = Field(min_length=1)
    columns: list[Column] = Field(min_length=1, max_length=100)
    _validate_name = field_validator('name')(identifier)

    @model_validator(mode='after')
    def validate_columns(self):
        """Evita chaves inexistentes e nomes duplicados no catálogo."""
        names = [c.name for c in self.columns]
        if len(names) != len(set(names)) or not set(self.primary_key) <= set(names) or len(set(self.primary_key)) != len(self.primary_key):
            raise ValueError('Colunas ou chave primária inválidas.')
        if any(c.nullable for c in self.columns if c.name in self.primary_key):
            raise ValueError('Chave primária não pode aceitar nulos.')
        return self


class Catalog(BaseModel):
    model_config = ConfigDict(extra='forbid')
    version: str = Field(min_length=1, max_length=100)
    synthetic: bool
    database: str
    tables: list[Table] = Field(min_length=1, max_length=30)
    business_rules: list[str] = Field(default_factory=list, max_length=100)
    relationships: list[str] = Field(default_factory=list, max_length=100)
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
        return self

    def digest(self) -> str:
        """Identifica a versão exata do contrato sem divulgar dados."""
        return hashlib.sha256(json.dumps(self.model_dump(), sort_keys=True, ensure_ascii=False).encode()).hexdigest()

    def prompt_metadata(self) -> dict:
        """O modelo recebe descrições e regras, nunca arquivos, caminhos ou linhas."""
        return {'tables': [t.model_dump(exclude={'parquet'}) for t in self.tables],
                'business_rules': self.business_rules, 'relationships': self.relationships}


def safe_path(relative: str, suffix: str) -> Path:
    """Resolve apenas caminhos relativos internos, inclusive após seguir symlinks."""
    path = (ROOT / relative).resolve()
    if Path(relative).is_absolute() or not path.is_relative_to(ROOT.resolve()) or path.suffix != suffix:
        raise ValueError('Caminho do catálogo inválido.')
    return path


def load_catalog(path: Path = DEFAULT_CATALOG) -> Catalog:
    """Carrega configuração a cada solicitação para evitar catálogo obsoleto."""
    return Catalog.model_validate_json(path.read_text(encoding='utf-8'))
