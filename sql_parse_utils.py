"""Helpers to extract CREATE TABLE blocks and column lists from MySQL-style DDL."""
import re
from collections import defaultdict
from typing import Iterator, List, Tuple

_FK_RE = re.compile(
    r'FOREIGN\s+KEY\s*\([^)]+\)\s*REFERENCES\s+`?(\w+)`?\s*\([^)]+\)',
    re.IGNORECASE,
)

_SKIP_LINE = re.compile(
    r'^(PRIMARY\s+KEY|CONSTRAINT\b|FOREIGN\s+KEY|UNIQUE(\s+KEY|\s+INDEX)?|KEY\b|INDEX\b|'
    r'FULLTEXT\b|SPATIAL\b|CHECK\b)',
    re.IGNORECASE | re.DOTALL,
)
_COL = re.compile(r'^`?(\w+)`?\s+(.+)$', re.DOTALL)


def extract_create_tables(sql: str) -> List[Tuple[str, str]]:
    """Each entry is (table_name, text_inside_outer_parentheses_of_column_list)."""
    results: List[Tuple[str, str]] = []
    pos = 0
    n = len(sql)
    while pos < n:
        m = re.search(r'CREATE\s+TABLE\s+`?(\w+)`?\s*\(', sql[pos:], re.IGNORECASE)
        if not m:
            break
        name = m.group(1)
        i = pos + m.end()
        depth = 1
        body_start = i
        while i < n:
            c = sql[i]
            if c in ("'", '"'):
                q = c
                i += 1
                while i < n:
                    if sql[i] == '\\':
                        i = min(i + 2, n)
                        continue
                    if sql[i] == q:
                        if q == "'" and i + 1 < n and sql[i + 1] == "'":
                            i += 2
                            continue
                        i += 1
                        break
                    i += 1
                continue
            if c == '`':
                end = sql.find('`', i + 1)
                if end < 0:
                    return results
                i = end + 1
                continue
            if c == '(':
                depth += 1
            elif c == ')':
                depth -= 1
                if depth == 0:
                    results.append((name, sql[body_start:i].strip()))
                    i += 1
                    while i < n and sql[i] != ';':
                        i += 1
                    if i < n and sql[i] == ';':
                        i += 1
                    pos = i
                    break
            i += 1
        else:
            break
    return results


def split_top_level_commas(text: str) -> List[str]:
    parts: List[str] = []
    i, n, start = 0, len(text), 0
    depth = 0
    while i < n:
        c = text[i]
        if c in ("'", '"'):
            q = c
            i += 1
            while i < n:
                if text[i] == '\\':
                    i = min(i + 2, n)
                    continue
                if text[i] == q:
                    if q == "'" and i + 1 < n and text[i + 1] == "'":
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            continue
        if c == '`':
            end = text.find('`', i + 1)
            if end < 0:
                break
            i = end + 1
            continue
        if c == '(':
            depth += 1
        elif c == ')':
            depth -= 1
        elif c == ',' and depth == 0:
            parts.append(text[start:i].strip())
            start = i + 1
        i += 1
    tail = text[start:n].strip()
    if tail:
        parts.append(tail)
    return parts


def iter_data_columns(fields_blob: str):
    """Yield (column_name, type_and_rest) for real columns; skips keys and constraints."""
    for part in split_top_level_commas(fields_blob):
        if not part:
            continue
        if _SKIP_LINE.match(part):
            continue
        cm = _COL.match(part)
        if cm:
            yield cm.group(1), cm.group(2).strip()


def iter_foreign_key_child_parent(sql: str) -> Iterator[Tuple[str, str]]:
    """Each (child_table, referenced_parent_table) from FOREIGN KEY clauses."""
    for child, body in extract_create_tables(sql):
        for m in _FK_RE.finditer(body):
            yield child, m.group(1)


def infer_many_many_entity_pairs(sql: str) -> List[Tuple[str, str]]:
    """Tables that reference two distinct parents (typical link / detail table) imply M:N between those parents."""
    by_child: dict[str, set[str]] = defaultdict(set)
    for child, parent in iter_foreign_key_child_parent(sql):
        by_child[child].add(parent)
    seen: set[tuple[str, str]] = set()
    out: List[Tuple[str, str]] = []
    for parents in by_child.values():
        if len(parents) != 2:
            continue
        a, b = sorted(parents)
        key = (a, b)
        if key in seen:
            continue
        seen.add(key)
        out.append((a, b))
    return out
