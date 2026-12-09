"""Turns a shopper's query into matching products: product-type keywords first, fuzzy name/brand match second."""

from dataclasses import dataclass

from rapidfuzz import fuzz

from .catalog import Catalog
from .models import Product, SearchResponse, Weights
from .rank import rank
from .rulebook import Rulebook, normalize

# Words that say nothing about *which* product the shopper wants.
_FILLER = frozenset(
    "a an the for with and or in of to my me i need want show find best good top cheap cheapest "
    "affordable buy price prices under below online india please".split()
)
# Preference words (on top of every word used in claim phrases), e.g. "organic", "eco", "vegan".
_PREFERENCE = frozenset("eco green certified herbal safe".split())
FUZZY_THRESHOLD = 80


@dataclass(frozen=True)
class ParsedQuery:
    category: str | None
    product_types: tuple[tuple[str, str], ...]  # (category, product_type)
    terms: str  # leftover words for name/brand matching


def parse_query(q: str, rb: Rulebook, category: str | None = None) -> ParsedQuery:
    text = normalize(q)
    matches = []  # (start, end, category, product_type)
    for cat in rb.categories.values():
        if category and cat.id != category:
            continue
        for ptype, patterns in cat.product_types.items():
            for pattern in patterns:
                matches += [(m.start(), m.end(), cat.id, ptype) for m in pattern.finditer(text)]

    # Longest match wins: "t shirt" beats the "shirt" inside it.
    kept = [
        m for m in matches
        if not any(o[0] <= m[0] and m[1] <= o[1] and (o[1] - o[0]) > (m[1] - m[0]) for o in matches)
    ]
    types = tuple(dict.fromkeys((c, t) for _, _, c, t in kept))
    categories = {c for c, _ in types}
    detected = category or (next(iter(categories)) if len(categories) == 1 else None)

    ignore = _FILLER | _PREFERENCE | rb.claim_words
    terms = " ".join(w for w in text.split() if w not in ignore)
    return ParsedQuery(category=detected, product_types=types, terms=terms)


def find_products(catalog: Catalog, parsed: ParsedQuery) -> list[Product]:
    products = list(catalog.products.values())
    if parsed.product_types:
        wanted = set(parsed.product_types)
        return [p for p in products if (p.category, p.product_type) in wanted]
    if parsed.category:
        products = [p for p in products if p.category == parsed.category]
        if not parsed.terms:
            return products
    if not parsed.terms:
        return []
    return [
        p for p in products
        if fuzz.token_set_ratio(parsed.terms, normalize(f"{p.brand} {p.name} {p.product_type}")) >= FUZZY_THRESHOLD
    ]


def run_search(catalog: Catalog, q: str, category: str | None, weights: Weights, limit: int) -> SearchResponse:
    parsed = parse_query(q, catalog.rulebook, category)
    products = find_products(catalog, parsed)
    results = rank(products, catalog, weights)

    message = None
    if not results:
        if not parsed.product_types and not parsed.terms and not category:
            message = 'Tell us what you\'re shopping for, e.g. "organic shampoo".'
        else:
            message = "No matches in our product snapshot yet. Live lookup across stores is coming soon."

    return SearchResponse(
        query=q,
        category=parsed.category,
        product_types=[t for _, t in parsed.product_types],
        weights=weights,
        stores_scanned=catalog.store_names(products),
        results=results[:limit],
        message=message,
        dataset=catalog.dataset,
    )
