"""Evidência textual do SQL executado, independente da interpretação do modelo."""
from __future__ import annotations

import re
import unicodedata

# Strings, comentários e identificadores entre aspas não podem ser palavras de controle.
TOKEN = re.compile(r"--[^\n]*|/\*[\s\S]*?\*/|'(?:''|[^'])*'|\"(?:\"\"|[^\"])*\"|`(?:``|[^`])*`|\[[^\]]*\]|[A-Za-z_][A-Za-z_0-9$]*|[()]|[^\s]", re.M)
CLAUSES = {'WHERE', 'HAVING', 'ON', 'USING', 'WHEN', 'LIMIT', 'OFFSET', 'FILTER'}
BOUNDARY = {'WHERE', 'HAVING', 'GROUP', 'ORDER', 'LIMIT', 'OFFSET', 'WINDOW', 'UNION', 'INTERSECT', 'EXCEPT', 'JOIN', 'LEFT', 'RIGHT', 'FULL', 'INNER', 'CROSS', 'NATURAL', 'ON', 'USING', 'THEN', 'ELSE', 'END', 'WHEN', 'RETURNING', 'FROM', 'SELECT'}


def trace_filters(sql: str) -> list[str]:
    """Lista trechos literais de restrições, inclusive em CTEs e subconsultas.

    Não é parser semântico nem mecanismo de segurança. O SQL integral é a fonte
    definitiva para expressões mais complexas, agregações e joins implícitos.
    """
    tokens = []
    depth = 0
    cases = 0
    for match in TOKEN.finditer(sql):
        token = match.group()
        if token.startswith(('--', '/*')):
            continue
        key = token.upper() if re.fullmatch(r'[A-Za-z_][A-Za-z_0-9$]*', token) else token
        if key == ')':
            depth -= 1
        if key == 'END':
            cases -= 1
        tokens.append((key, match.start(), match.end(), depth, cases))
        if key == '(':
            depth += 1
        if key == 'CASE':
            cases += 1
    filters = []
    for i, (key, start, end, level, case) in enumerate(tokens):
        if key not in CLAUSES and key != 'NATURAL':
            continue
        stop = len(sql)
        if key == 'NATURAL':
            # Conserva a indicação de JOIN implícito, sem deduzir colunas.
            filters.append('NATURAL JOIN (chaves implícitas; conferir SQL integral)')
            continue
        for following, pos, _, inner, nested_case in tokens[i + 1:]:
            if key == 'FILTER' and following == ')' and inner == level:
                stop = pos + 1
                break
            if inner < level or (inner == level and nested_case <= case and following in BOUNDARY and (following not in {'WHEN', 'THEN', 'ELSE', 'END'} or key == 'WHEN')) or (inner == level and following == ';'):
                stop = pos
                break
        fragment = sql[start:stop].strip().rstrip(';').strip()
        if fragment and fragment not in filters:
            filters.append(fragment)
    return filters


def matching_scenarios(question: str, metadata: dict) -> list[dict]:
    """Destaca termos cadastrados, sem alegar que o SQL aplicou a regra."""
    def normalize(text):
        return ''.join(c for c in unicodedata.normalize('NFD', text.casefold()) if not unicodedata.combining(c))
    text = normalize(question)
    return [rule for rule in metadata.get('filter_scenarios', []) if any(term.strip() and re.search(r'(?<!\w)' + re.escape(normalize(term.strip())) + r'(?!\w)', text) for term in rule['terms'])]
