"""Diagnósticos administrativos sem valores de registros ou mensagens brutas."""
from __future__ import annotations

import sqlite3


class BuildError(ValueError):
    """Falha categorizada, com contexto técnico e orientação de correção."""

    def __init__(self, code, correction, *, column=None, expected=None, actual=None):
        super().__init__(code)
        self.details = {'codigo': code, 'correcao': correction}
        for key, value in [('coluna', column), ('esperado', expected), ('encontrado', actual)]:
            if value is not None:
                self.details[key] = value

    def locate(self, **context):
        """Acrescenta o contexto da etapa sem sobrescrever informação mais precisa."""
        for key, value in context.items():
            self.details.setdefault(key, value)
        return self


class DuplicateKeyError(BuildError, sqlite3.IntegrityError):
    """Preserva compatibilidade com consumidores de erros de integridade SQLite."""
