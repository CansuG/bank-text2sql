from evals.compare import results_match, tables_in


def test_same_rows_in_another_order_match() -> None:
    assert results_match([("A", 1), ("B", 2)], [("B", 2), ("A", 1)])


def test_order_counts_when_asked() -> None:
    assert not results_match([("A", 1), ("B", 2)], [("B", 2), ("A", 1)], order_matters=True)
    assert results_match([("A", 1), ("B", 2)], [("A", 1), ("B", 2)], order_matters=True)


def test_numbers_match_within_tolerance() -> None:
    assert results_match([(5,)], [(5.0,)])
    assert results_match([(1234.5678,)], [(1234.57,)])
    assert not results_match([(1234.56,)], [(1234.6,)])


def test_columns_match_by_value_and_extra_columns_are_allowed() -> None:
    gold = [("İstanbul", 321), ("Ankara", 114)]
    pred = [(114, "Ankara", 2), (321, "İstanbul", 1)]  # reordered, plus a rank column
    assert results_match(gold, pred)


def test_missing_column_or_row_does_not_match() -> None:
    assert not results_match([("A", 1)], [("A",)])
    assert not results_match([("A", 1), ("B", 2)], [("A", 1)])


def test_rows_must_match_together_not_column_by_column() -> None:
    # Each column has the same values, but the pairs differ.
    assert not results_match([("A", 1), ("B", 2)], [("A", 2), ("B", 1)])


def test_empty_results_match() -> None:
    assert results_match([], [])


def test_tables_exclude_ctes_and_include_subqueries() -> None:
    sql = (
        "WITH recent AS (SELECT * FROM loans) "
        "SELECT COUNT(*) FROM recent JOIN customers AS c ON 1 = 1 "
        "WHERE c.customer_id IN (SELECT customer_id FROM accounts)"
    )
    assert tables_in(sql) == {"loans", "customers", "accounts"}
