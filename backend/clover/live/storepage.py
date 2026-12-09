"""Reads a store's product page: price, MRP, stock and rating, plus name, brand, description and size.

Used by scripts/refresh_snapshot.py and by the live link check. Pages are fetched with an honest user agent.
Stores that refuse that (Myntra) raise FetchError; we don't work around blocks.
"""

import html as html_lib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import parse_qs, urljoin, urlparse

import httpx2

USER_AGENT = "CloverBot/0.1 (hackathon price checker)"
MAX_REDIRECTS = 5
_LD_BLOCK = re.compile(r"<script[^>]+application/ld\+json[^>]*>(.*?)</script>", re.S | re.I)
_TAG = re.compile(r"<[^>]+>")
_SIZE = re.compile(r"(\d+(?:\.\d+)?)\s*(ml|l|ltr|litre|liter|g|gm|kg)\b", re.I)
_UNITS = {"ml": "ml", "l": "l", "ltr": "l", "litre": "l", "liter": "l", "g": "g", "gm": "g", "kg": "kg"}


class FetchError(Exception):
    pass


@dataclass(frozen=True)
class Page:
    url: str  # where we ended up after redirects
    html: str


@dataclass(frozen=True)
class PageOffer:
    """What a product page says right now. None means the page didn't say."""

    price: float | None = None
    mrp: float | None = None
    in_stock: bool | None = None
    rating: float | None = None
    review_count: int | None = None


@dataclass(frozen=True)
class PageDetails:
    name: str
    brand: str | None = None
    description: str = ""
    image_url: str | None = None
    size: tuple[float, str] | None = None  # (value, unit), e.g. (600, "ml")


def fetch_page(
    url: str, allowed: Callable[[str], bool] | None = None, timeout: float = 20, client: httpx2.Client | None = None
) -> Page:
    """Fetch a page, following redirects ourselves so every hop can be checked with `allowed`.
    Links typed by users must only ever reach store sites, never internal or arbitrary addresses."""
    own = client is None
    client = client or httpx2.Client(headers={"User-Agent": USER_AGENT, "Accept": "text/html"}, timeout=timeout)
    try:
        for _ in range(MAX_REDIRECTS + 1):
            if allowed and not allowed(url):
                raise FetchError(f"not a store we can check: {urlparse(url).hostname}")
            try:
                response = client.get(url)
            except httpx2.HTTPError as e:
                raise FetchError(f"{type(e).__name__}: {e}") from e
            if response.is_redirect:
                url = urljoin(url, response.headers["location"])
                continue
            if response.status_code >= 400:
                raise FetchError(f"HTTP {response.status_code}")
            return Page(url=url, html=response.text)
        raise FetchError("too many redirects")
    finally:
        if own:
            client.close()


def read_offer(html: str, url: str) -> PageOffer:
    """Nykaa's page state when present (it has every size), else the page's JSON-LD product block."""
    state = _nykaa_product(html)
    if state is not None:
        chosen = _nykaa_variant(state, url)
        if chosen is None:
            return PageOffer()  # that size is gone; better to report nothing than another size's price
        return PageOffer(
            price=_number(chosen.get("offerPrice")),
            mrp=_number(chosen.get("mrp")),
            in_stock=chosen.get("inStock"),
            rating=_number(state.get("rating")),
            review_count=_whole(state.get("ratingCount")),
        )
    item, offers = _json_ld_product(html)
    if not offers:
        return PageOffer()
    stock = [s for s in (_in_stock(o.get("availability")) for o in offers) if s is not None]
    rating = item.get("aggregateRating") or {}
    return PageOffer(
        price=_number(offers[0].get("price") or offers[0].get("lowPrice")),
        in_stock=any(stock) if stock else None,  # a product with sizes is in stock if any size is
        rating=_number(rating.get("ratingValue")),
        review_count=_whole(rating.get("ratingCount") or rating.get("reviewCount")),
    )


def read_details(html: str, url: str) -> PageDetails | None:
    """Name, brand, description, image and size, or None when the page has no product."""
    state = _nykaa_product(html)
    if state is not None and state.get("name"):
        chosen = _nykaa_variant(state, url) or {}
        return PageDetails(
            name=_text(state["name"]),
            brand=state.get("brandName") or None,
            description=_text(state.get("description") or ""),
            image_url=state.get("imageUrl") or None,
            size=_size(chosen.get("packSize") or "") or _size(state["name"]),
        )
    item, _ = _json_ld_product(html)
    if not item.get("name"):
        return None
    brand = item.get("brand")
    image = item.get("image")
    return PageDetails(
        name=_text(item["name"]),
        brand=(brand.get("name") if isinstance(brand, dict) else brand) or None,
        description=_text(item.get("description") or ""),
        image_url=(image[0] if isinstance(image, list) and image else image if isinstance(image, str) else None),
        size=_size(item["name"]),
    )


def _nykaa_product(html: str) -> dict | None:
    start = html.find("__PRELOADED_STATE__")
    if start < 0:
        return None
    try:
        state, _ = json.JSONDecoder().raw_decode(html, html.index("{", start))
        product = state["productPage"]["product"]
    except (ValueError, KeyError, TypeError):
        return None
    return product if isinstance(product, dict) else None


def _nykaa_variant(product: dict, url: str) -> dict | None:
    """The top of Nykaa's state is the default size; a ?skuId= link means one size from the variants list."""
    sku = parse_qs(urlparse(url).query).get("skuId", [None])[0]
    if not sku:
        return product
    return next((v for v in product.get("variants") or [] if str(v.get("childId")) == sku), None)


def _json_ld_product(html: str) -> tuple[dict, list[dict]]:
    """The first Product/ProductGroup in the page's JSON-LD, and all its offers (one per size for groups)."""
    for block in _LD_BLOCK.findall(html):
        try:
            data = json.loads(block)
        except ValueError:
            continue
        for item in _items(data):
            types = item.get("@type")
            if not {"Product", "ProductGroup"} & set(types if isinstance(types, list) else [types]):
                continue
            variants = [v for v in item.get("hasVariant") or [] if isinstance(v, dict)]
            offers = [o for v in [item, *variants] for o in _list(v.get("offers")) if isinstance(o, dict)]
            return item, offers
    return {}, []


def _items(data) -> list[dict]:
    items = data if isinstance(data, list) else data.get("@graph", [data]) if isinstance(data, dict) else []
    return [i for i in items if isinstance(i, dict)]


def _list(value) -> list:
    return value if isinstance(value, list) else [value] if value else []


def _in_stock(availability) -> bool | None:
    if not availability:
        return None
    return str(availability).rsplit("/", 1)[-1] in ("InStock", "LimitedAvailability", "OnlineOnly")


def _text(value: str) -> str:
    """Plain text from a field that may hold HTML."""
    return re.sub(r"\s+", " ", html_lib.unescape(_TAG.sub(" ", str(value)))).strip()


def _size(text: str) -> tuple[float, str] | None:
    m = _SIZE.search(text)
    return (float(m.group(1)), _UNITS[m.group(2).lower()]) if m else None


def _number(value) -> float | None:
    try:
        n = float(str(value).replace(",", ""))
    except (TypeError, ValueError):
        return None
    return int(n) if n.is_integer() else n


def _whole(value) -> int | None:
    n = _number(value)
    return int(n) if n is not None else None
