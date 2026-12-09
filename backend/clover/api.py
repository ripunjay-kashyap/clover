"""HTTP routes. See docs/API.md for the contract the frontend builds against."""

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import ValidationError

from .catalog import Catalog
from .models import (
    CategoryOut,
    CertificationOut,
    LinkCheckRequest,
    LinkCheckResponse,
    Product,
    ProductDetail,
    ProductResult,
    SearchResponse,
    Weights,
)
from .rank import rank
from .rulebook import load_rulebook
from .search import run_search

_DEFAULT = Weights()


def create_app(catalog: Catalog | None = None) -> FastAPI:
    catalog = catalog or Catalog.load(load_rulebook())
    rb = catalog.rulebook

    app = FastAPI(
        title="Clover API",
        version="0.1.0",
        description="Cross-store deals with verified eco claims (India, ₹).",
    )
    app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["GET", "POST"], allow_headers=["*"])

    def weights_query(
        price: int = Query(_DEFAULT.price, description="0-100"),
        rating: int = Query(_DEFAULT.rating, description="0-100"),
        eco: int = Query(_DEFAULT.eco, description="0-100"),
    ) -> Weights:
        try:
            return Weights(price=price, rating=rating, eco=eco)
        except ValidationError as e:
            raise HTTPException(422, [{"loc": ["query", *err["loc"]], "msg": err["msg"]} for err in e.errors()])

    def check_category(category: str | None) -> None:
        if category is not None and category not in rb.categories:
            raise HTTPException(422, f"Unknown category {category!r}. Use one of: {', '.join(rb.categories)}")

    def in_context(product: Product, weights: Weights) -> tuple[ProductResult, list[ProductResult]]:
        """Score a product against others of the same type; return it plus the top 3 alternatives."""
        ranked = rank(catalog.peers(product), catalog, weights)
        result = next(r for r in ranked if r.id == product.id)
        return result, [r for r in ranked if r.id != product.id][:3]

    @app.get("/api/health")
    def health() -> dict:
        return {"status": "ok", "dataset": catalog.dataset}

    @app.get("/api/categories", response_model=list[CategoryOut])
    def categories() -> list[CategoryOut]:
        return [CategoryOut(id=c.id, label=c.label, product_types=list(c.product_types)) for c in rb.categories.values()]

    @app.get("/api/certifications", response_model=list[CertificationOut])
    def certifications(category: str | None = None) -> list[CertificationOut]:
        check_category(category)
        return [
            CertificationOut(
                id=c.id,
                name=c.name,
                issuer=c.issuer,
                categories=sorted(c.categories),
                points=c.points,
                substantiates=sorted(c.substantiates),
                covers=c.covers,
                verify_url=c.verify_url,
            )
            for c in rb.certifications.values()
            if category is None or category in c.categories
        ]

    @app.get("/api/search", response_model=SearchResponse)
    def search(
        q: str = Query(min_length=1, max_length=200),
        category: str | None = None,
        limit: int = Query(10, ge=1, le=50),
        weights: Weights = Depends(weights_query),
    ) -> SearchResponse:
        check_category(category)
        return run_search(catalog, q, category, weights, limit)

    @app.get("/api/products/{product_id}", response_model=ProductDetail)
    def product(product_id: str, weights: Weights = Depends(weights_query)) -> ProductDetail:
        found = catalog.products.get(product_id)
        if found is None:
            raise HTTPException(404, f"No product with id {product_id!r}")
        result, alternatives = in_context(found, weights)
        return ProductDetail(product=result, alternatives=alternatives, weights=weights, dataset=catalog.dataset)

    @app.post("/api/check-link", response_model=LinkCheckResponse)
    def check_link(body: LinkCheckRequest) -> LinkCheckResponse:
        weights = body.weights or Weights()
        found = catalog.find_by_url(body.url)
        if found is None:
            return LinkCheckResponse(
                found=False,
                message="We don't have this product in our snapshot yet. Live checks for any link are coming soon.",
                product=None,
                alternatives=[],
                weights=weights,
                dataset=catalog.dataset,
            )
        result, alternatives = in_context(found, weights)
        return LinkCheckResponse(
            found=True, message=None, product=result, alternatives=alternatives, weights=weights, dataset=catalog.dataset
        )

    return app
