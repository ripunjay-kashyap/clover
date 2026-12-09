from factories import eyeliners

from clover.models import Weights
from clover.search import find_products, parse_query, run_search


def test_eco_words_are_preferences_not_filters(rulebook, catalog_of):
    parsed = parse_query("organic eyeliner", rulebook)
    assert parsed.category == "makeup"
    assert parsed.product_types == (("makeup", "eyeliner"),)
    found = find_products(catalog_of(*eyeliners()), parsed)
    assert {p.id for p in found} == {"certified", "chemical-free", "plain"}


def test_longest_product_type_wins(rulebook):
    assert parse_query("organic cotton T-Shirt", rulebook).product_types == (("clothing", "t_shirt"),)


def test_brand_name_search(rulebook, catalog_of):
    found = find_products(catalog_of(*eyeliners()), parse_query("herbsy", rulebook))
    assert [p.id for p in found] == ["certified"]


def test_query_with_only_preferences_asks_for_a_product(catalog_of):
    response = run_search(catalog_of(*eyeliners()), "organic", None, Weights(), 10)
    assert response.results == []
    assert "shopping for" in response.message


def test_known_type_missing_from_snapshot_mentions_live_lookup(catalog_of):
    response = run_search(catalog_of(*eyeliners()), "organic mascara", None, Weights(), 10)
    assert response.results == []
    assert "snapshot" in response.message
