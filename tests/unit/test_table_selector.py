import pytest

from app.llm.schema_context import SCHEMA_SQL_PATH, load_schema_context
from app.llm.semantic_layer import load_semantic_context, load_table_docs
from app.llm.table_selector import (
    foreign_keys,
    join_up,
    select_tables,
    word_matches,
)

GRAPH = foreign_keys(SCHEMA_SQL_PATH.read_text(encoding="utf-8"))


@pytest.mark.parametrize(("question_word", "term_word"), [
    ("kredilerin", "kredi"), ("hesabı", "hesap"), ("müşteriler", "müşteri"), ("eft", "eft"),
])
def test_suffixes_and_softened_consonants_match(question_word: str, term_word: str) -> None:
    assert word_matches(question_word, term_word)


@pytest.mark.parametrize(("question_word", "term_word"), [
    ("kre", "kredi"), ("vb", "vbx"), ("ödeme", "ödemeler"),
])
def test_other_words_do_not_match(question_word: str, term_word: str) -> None:
    assert not word_matches(question_word, term_word)


def test_join_graph_follows_the_foreign_keys() -> None:
    assert GRAPH["accounts"] == {"customers", "products", "account_daily_balances",
                                 "transactions"}
    assert GRAPH["loans"] == {"customers", "products"}


def test_join_up_adds_the_table_in_between() -> None:
    assert join_up({"transactions", "customers"}, GRAPH) == {
        "transactions", "accounts", "customers"}


def test_join_up_keeps_every_shortest_option() -> None:
    # customers and products meet through accounts or loans: both are kept.
    assert join_up({"customers", "products"}, GRAPH) == {
        "customers", "products", "accounts", "loans"}


def test_a_single_table_question() -> None:
    selection = select_tables("Kaç müşteri var?")
    assert selection.tables == ("customers",)
    assert not selection.fallback


def test_products_comes_with_loans() -> None:
    selection = select_tables("Takipteki kredi sayısı")
    assert selection.tables == ("products", "loans")
    assert selection.added == ("products",)


def test_tables_are_joined_up() -> None:
    # accounts is added only to join; products comes only with a matched accounts or loans.
    selection = select_tables("Şehirlere göre para çekme işlemi sayısı")
    assert selection.tables == ("customers", "accounts", "transactions")
    assert selection.added == ("accounts",)


def test_nothing_matched_means_every_table() -> None:
    selection = select_tables("Bu nedir?")
    assert selection.fallback
    assert selection.tables == tuple(doc.table for doc in load_table_docs())


def test_filtered_context_holds_only_the_selected_tables() -> None:
    only = frozenset({"loans", "products"})
    schema, semantic = load_schema_context(only), load_semantic_context(only)
    assert "CREATE TABLE loans" in schema and "CREATE TABLE products" in schema
    assert "transactions" not in schema
    assert "### loans" in semantic and "### transactions" not in semantic
    assert len(schema) < len(load_schema_context())
