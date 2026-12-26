"""Lexical table selection: which tables' schema and notes go into the prompt.

The question is matched against the Turkish terms of each table's semantic-layer doc:
synonyms, the meanings of coded values and Turkish words in parentheses in descriptions.
Examples and rules are not searched. A term matches when its words appear in the question
in order, each as a prefix of a question word, so Turkish suffixes still match ("kredi"
matches "kredilerin", "hesap" matches "hesabı").

Scores: a synonym counts 3, any other term of two or more words 2, and a single word 2 if
no other table uses it, else 1. Tables scoring 2 or more are selected. Then:
- products joins accounts or loans: it holds the product codes they are filtered by;
- tables are joined up along foreign keys (fewest extra tables; ties keep every option);
- if nothing scores, every table is used, as before retrieval existed.

Selection only makes the prompt shorter. The validator and authorizer do not depend on it.
"""

from __future__ import annotations

import itertools
import re
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache

import sqlglot
from sqlglot import exp

from app.core.text import normalize
from app.llm.schema_context import SCHEMA_SQL_PATH
from app.llm.semantic_layer import TableDoc, load_table_docs

SYNONYM_WEIGHT = 3
TERM_WEIGHT = 2
SHARED_WORD_WEIGHT = 1
THRESHOLD = 2
# Small lookup table that holds the codes other tables are filtered by.
COMPANIONS: dict[str, tuple[str, ...]] = {"accounts": ("products",), "loans": ("products",)}

_WORD = re.compile(r"[a-zçğıöşü0-9]+")
_PARENS = re.compile(r"\(([^)]*)\)")
# Final consonants that soften before a vowel suffix: hesap -> hesabı, ağaç -> ağacı.
_SOFTENED = {"p": "b", "ç": "c", "t": "d", "k": "ğ"}


@dataclass(frozen=True)
class Term:
    table: str
    words: tuple[str, ...]
    weight: int
    text: str


@dataclass(frozen=True)
class SelectedTables:
    tables: tuple[str, ...]  # in schema order
    scores: dict[str, int]  # tables whose terms matched, with their scores
    matched: dict[str, tuple[str, ...]]  # table -> matched terms
    added: tuple[str, ...]  # added as companions or to join the selected tables
    fallback: bool  # nothing matched; every table is used


def words_of(text: str) -> tuple[str, ...]:
    return tuple(_WORD.findall(normalize(text)))


def word_matches(question_word: str, term_word: str) -> bool:
    if len(term_word) < 3:
        return question_word == term_word
    if question_word.startswith(term_word):
        return True
    soft = _SOFTENED.get(term_word[-1])
    return soft is not None and question_word.startswith(term_word[:-1] + soft)


def _phrase_in(words: tuple[str, ...], question: tuple[str, ...]) -> bool:
    n = len(words)
    return any(
        all(word_matches(question[i + k], words[k]) for k in range(n))
        for i in range(len(question) - n + 1)
    )


def _split_meaning(text: str) -> list[str]:
    """'Taşıt Kredisi (otomobil, araç kredisi)' -> ['Taşıt Kredisi', 'otomobil', 'araç kredisi']."""
    inside = [part for group in _PARENS.findall(text) for part in group.split(",")]
    outside = _PARENS.sub(",", text).replace("/", ",").replace(" - ", ",").split(",")
    return [part for part in (*outside, *inside) if part.strip()]


def _raw_terms(doc: TableDoc) -> list[tuple[str, bool]]:
    """(text, is_synonym) for every searchable term of one table."""
    terms = [(s, True) for s in doc.synonyms]
    descriptions = [doc.description, *(c.description for c in doc.columns.values())]
    for text in descriptions:
        terms += [(p, False) for group in _PARENS.findall(text) for p in group.split(",")]
    for column in doc.columns.values():
        for meaning in column.values.values():
            terms += [(p, False) for p in _split_meaning(meaning)]
    return terms


def build_terms(docs: tuple[TableDoc, ...]) -> list[Term]:
    raw = {doc.table: _raw_terms(doc) for doc in docs}
    tables_using: dict[str, set[str]] = defaultdict(set)
    for table, items in raw.items():
        for text, _ in items:
            for word in words_of(text):
                tables_using[word].add(table)
    terms: dict[tuple[str, tuple[str, ...]], Term] = {}
    for table, items in raw.items():
        for text, is_synonym in items:
            words = words_of(text)
            if not words:
                continue
            if is_synonym:
                weight = SYNONYM_WEIGHT
            elif len(words) > 1 or tables_using[words[0]] == {table}:
                weight = TERM_WEIGHT
            else:
                weight = SHARED_WORD_WEIGHT
            key = (table, words)
            if key not in terms or terms[key].weight < weight:
                terms[key] = Term(table, words, weight, text.strip())
    return list(terms.values())


def foreign_keys(schema_sql: str) -> dict[str, set[str]]:
    """Undirected join graph: table -> tables it shares a foreign key with."""
    graph: dict[str, set[str]] = {}
    for statement in sqlglot.parse(schema_sql, read="sqlite"):
        if not (isinstance(statement, exp.Create) and statement.kind == "TABLE"):
            continue
        table = statement.this.this.name
        graph.setdefault(table, set())
        for ref in statement.find_all(exp.Reference):
            target = ref.this.this.name
            graph[table].add(target)
            graph.setdefault(target, set()).add(table)
    return graph


def _connected(tables: set[str], graph: dict[str, set[str]]) -> bool:
    start = next(iter(tables))
    seen, stack = {start}, [start]
    while stack:
        for nxt in graph[stack.pop()] & tables:
            if nxt not in seen:
                seen.add(nxt)
                stack.append(nxt)
    return seen == tables


def join_up(tables: set[str], graph: dict[str, set[str]]) -> set[str]:
    """Add the fewest tables that connect `tables`; if several sets tie, add them all."""
    if len(tables) < 2 or _connected(tables, graph):
        return set(tables)
    others = sorted(set(graph) - tables)
    for size in range(1, len(others) + 1):
        options = [set(extra) for extra in itertools.combinations(others, size)
                   if _connected(tables | set(extra), graph)]
        if options:
            return tables.union(*options)
    return set(graph)  # not reachable with a connected schema


def select_tables_from(
    question: str, terms: list[Term], graph: dict[str, set[str]], order: tuple[str, ...]
) -> SelectedTables:
    q = words_of(question)
    scores: dict[str, int] = defaultdict(int)
    matched: dict[str, list[str]] = defaultdict(list)
    for term in terms:
        if _phrase_in(term.words, q):
            scores[term.table] += term.weight
            matched[term.table].append(term.text)
    chosen = {table for table, score in scores.items() if score >= THRESHOLD}
    if not chosen:
        return SelectedTables(order, dict(scores), _freeze(matched), (), fallback=True)
    with_companions = chosen | {c for t in chosen for c in COMPANIONS.get(t, ())}
    final = join_up(with_companions, graph)
    return SelectedTables(
        tables=tuple(t for t in order if t in final),
        scores=dict(scores),
        matched=_freeze(matched),
        added=tuple(t for t in order if t in final - chosen),
        fallback=False,
    )


def _freeze(matched: dict[str, list[str]]) -> dict[str, tuple[str, ...]]:
    return {table: tuple(texts) for table, texts in matched.items()}


@lru_cache
def _index() -> tuple[list[Term], dict[str, set[str]], tuple[str, ...]]:
    docs = load_table_docs()
    return (build_terms(docs), foreign_keys(SCHEMA_SQL_PATH.read_text(encoding="utf-8")),
            tuple(doc.table for doc in docs))


def select_tables(question: str) -> SelectedTables:
    terms, graph, order = _index()
    return select_tables_from(question, terms, graph, order)
