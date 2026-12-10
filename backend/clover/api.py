"""HTTP routes. See docs/API.md for the contract the frontend builds against."""

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import ValidationError

from .catalog import Catalog
from .linkcheck import LinkChecker
from .models import (
    CategoryOut,
    CertificationOut,
    LinkCheckRequest,
    LinkCheckResponse,
    ProductDetail,
    SearchResponse,
    Weights,
)
from .rank import in_context
from .rulebook import load_rulebook
from .search import run_search
from .whatsapp import WhatsAppConfig, whatsapp_router

_DEFAULT = Weights()


def create_app(
    catalog: Catalog | None = None, whatsapp: WhatsAppConfig | None = None, links: LinkChecker | None = None
) -> FastAPI:
    catalog = catalog or Catalog.load(load_rulebook())
    links = links or LinkChecker(catalog)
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
        result, alternatives = in_context(catalog, found, weights)
        return ProductDetail(product=result, alternatives=alternatives, weights=weights, dataset=catalog.dataset)

    @app.post("/api/check-link", response_model=LinkCheckResponse)
    def check_link(body: LinkCheckRequest, request: Request) -> LinkCheckResponse:
        client = request.client.host if request.client else "unknown"
        return links.check(body.url, body.weights or Weights(), client=client)

    if whatsapp:
        app.include_router(whatsapp_router(catalog, whatsapp, links=links))

    return app
