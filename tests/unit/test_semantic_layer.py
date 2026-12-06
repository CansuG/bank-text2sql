import re
from pathlib import Path

import pytest

from app.db.connection import PII_COLUMNS
from app.llm.schema_context import SCHEMA_SQL_PATH
from app.llm.semantic_layer import (
    SEMANTIC_LAYER_DIR,
    SemanticLayerError,
    load_semantic_context,
    load_semantic_layer,
    render_semantic_context,
)
from scripts.generate_data import PRODUCTS

SCHEMA_SQL = SCHEMA_SQL_PATH.read_text(encoding="utf-8")

TINY_SCHEMA = """
CREATE TABLE customers (
    customer_id INTEGER PRIMARY KEY,
    full_name   TEXT NOT NULL,
    risk_band   TEXT NOT NULL CHECK (risk_band IN ('LOW', 'HIGH')),
    city        TEXT NOT NULL
);
"""
TINY_HIDDEN = frozenset({("customers", "full_name")})
VALID_DOC = """
table = "customers"
description = "One row per customer."
synonyms = ["müşteri"]
rules = ["Count customers with COUNT(*)."]

[columns.risk_band]
description = "Risk class."
values = { LOW = "düşük risk", HIGH = "yüksek risk" }

[[examples]]
question = "Kaç müşteri var?"
sql = "SELECT COUNT(*) AS musteri_sayisi FROM customers"
"""


def load_tiny(tmp_path: Path, body: str, file_name: str = "customers.toml") -> str:
    (tmp_path / file_name).write_text(body, encoding="utf-8")
    return render_semantic_context(load_semantic_layer(tmp_path, TINY_SCHEMA, TINY_HIDDEN))


def test_repo_docs_cover_every_schema_table_in_schema_order() -> None:
    docs = load_semantic_layer(SEMANTIC_LAYER_DIR, SCHEMA_SQL, PII_COLUMNS)
    assert [doc.table for doc in docs] == re.findall(r"CREATE TABLE (\w+)", SCHEMA_SQL)


def test_repo_product_codes_match_generator_catalog() -> None:
    docs = load_semantic_layer(SEMANTIC_LAYER_DIR, SCHEMA_SQL, PII_COLUMNS)
    products = next(doc for doc in docs if doc.table == "products")
    assert set(products.columns["product_code"].values) == set(PRODUCTS)


def test_repo_semantic_context_never_names_pii_columns() -> None:
    context = load_semantic_context()
    for _, column in PII_COLUMNS:
        assert column not in context


def test_valid_doc_renders_terms_values_rules_and_examples(tmp_path: Path) -> None:
    text = load_tiny(tmp_path, VALID_DOC)
    assert text.startswith("### customers\nOne row per customer.")
    assert "Turkish terms: müşteri" in text
    assert "- risk_band: Risk class. Values: LOW = düşük risk; HIGH = yüksek risk" in text
    assert "- Count customers with COUNT(*)." in text
    assert "Q: Kaç müşteri var?\nSQL: SELECT COUNT(*) AS musteri_sayisi FROM customers" in text


@pytest.mark.parametrize(
    ("body", "message"),
    [
        (VALID_DOC + '\n[columns.status]\ndescription = "x"\n', "unknown column customers.status"),
        (VALID_DOC + '\n[columns.full_name]\ndescription = "x"\n', "documents PII column"),
        (VALID_DOC.replace("COUNT(*).", "full_name."), "mentions PII column 'full_name'"),
        (
            VALID_DOC.replace("COUNT(*) AS musteri_sayisi", "full_name"),
            "mentions PII column 'full_name'",
        ),
        (VALID_DOC.replace("HIGH =", "MEDIUM ="), "values not allowed by the schema"),
        (VALID_DOC.replace("FROM customers", "FROM secrets"), "unknown table 'secrets'"),
        (VALID_DOC.replace("SELECT COUNT(*)", "SELECT COUNT((*)"), "example SQL does not parse"),
        (VALID_DOC + '\nowner = "x"\n', "Extra inputs are not permitted"),
        (VALID_DOC.replace('table = "customers"', 'table = "customers'), "customers.toml"),
    ],
    ids=[
        "unknown-column", "pii-column-doc", "pii-in-text", "pii-in-example-sql",
        "value-outside-check", "unknown-table-in-sql", "unparsable-sql", "extra-key",
        "invalid-toml",
    ],
)
def test_invalid_doc_is_rejected(tmp_path: Path, body: str, message: str) -> None:
    with pytest.raises(SemanticLayerError, match=re.escape(message)):
        load_tiny(tmp_path, body)


def test_unknown_table_doc_is_rejected(tmp_path: Path) -> None:
    body = VALID_DOC.replace('table = "customers"', 'table = "ghosts"')
    with pytest.raises(SemanticLayerError, match="unknown table 'ghosts'"):
        load_tiny(tmp_path, body, file_name="ghosts.toml")


def test_file_name_must_match_table(tmp_path: Path) -> None:
    with pytest.raises(SemanticLayerError, match="file name must match table"):
        load_tiny(tmp_path, VALID_DOC, file_name="clients.toml")


def test_missing_table_doc_is_rejected(tmp_path: Path) -> None:
    message = "no semantic-layer doc for tables: ['customers']"
    with pytest.raises(SemanticLayerError, match=re.escape(message)):
        load_semantic_layer(tmp_path, TINY_SCHEMA, TINY_HIDDEN)
