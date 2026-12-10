"""Checks a product link: the snapshot first, else the live store page.

Shared by POST /api/check-link and the WhatsApp bot. Live results run through the same rulebook as the snapshot,
but nothing on a live page is "verified": we haven't checked its certifications (the AI step comes later).
"""

import hashlib
import re
import threading
import time
from collections import OrderedDict, defaultdict, deque
from collections.abc import Callable
from urllib.parse import urlparse

from .catalog import Catalog, canonical_url
from .live.storepage import FetchError, Page, PageDetails, fetch_page, read_details, read_offer
from .models import LinkCheckResponse, Listing, Product, Quantity, Weights
from .rank import in_context
from .search import parse_query

# Stores whose pages we read live (dl.flipkart.com is the Flipkart app's share link).
# Myntra refuses automated requests; Amazon is out of scope for now.
LIVE_HOSTS = {"flipkart.com": "flipkart", "dl.flipkart.com": "flipkart", "nykaa.com": "nykaa"}
CACHE_SECONDS = 30 * 60
CACHE_SIZE = 256
LIVE_PER_CLIENT = 10  # live page reads per client per minute
LIVE_TOTAL = 60  # live page reads per minute across everyone, to go easy on the stores

NOT_SUPPORTED = "We can check Flipkart and Nykaa links for now, plus every product in our snapshot."
UNREACHABLE = "We couldn't open that page just now. Please try again in a minute."
NO_PRODUCT = "We couldn't find a product on that page."
RATE_LIMITED = "Too many live checks just now. Please try again in a minute."
LIVE_NOTE = (
    "Read from the store page just now. We haven't checked this product's certifications, "
    "so its eco claims count as unverified."
)
_UNIT_FAMILY = {"ml": "volume", "l": "volume", "g": "weight", "kg": "weight", "pcs": "count"}


def live_store(url: str) -> str | None:
    """The store id for a link we may fetch, or None. Only exact store hosts on the default port qualify."""
    parts = urlparse(url)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.port:
        return None
    return LIVE_HOSTS.get(parts.hostname.lower().removeprefix("www."))


class RateLimit:
    """A sliding one-minute window per client, plus one shared window for everyone."""

    def __init__(self, per_client: int, total: int, window: float = 60, clock: Callable[[], float] = time.monotonic):
        self.per_client, self.total, self.window, self.clock = per_client, total, window, clock
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()  # sync endpoints run on several threads

    def allow(self, client: str) -> bool:
        with self._lock:
            now = self.clock()
            if len(self._hits) > 1000:  # forget clients that have gone quiet
                self._hits = defaultdict(deque, {k: q for k, q in self._hits.items() if q and now - q[-1] < self.window})
            mine, everyone = self._hits[f"client:{client}"], self._hits["everyone"]
            for hits in (mine, everyone):
                while hits and now - hits[0] >= self.window:
                    hits.popleft()
            if len(mine) >= self.per_client or len(everyone) >= self.total:
                return False
            mine.append(now)
            everyone.append(now)
            return True


class LinkChecker:
    def __init__(self, catalog: Catalog, fetch: Callable[..., Page] = fetch_page, limit: RateLimit | None = None):
        self.catalog = catalog
        self.fetch = fetch
        self.limit = limit or RateLimit(LIVE_PER_CLIENT, LIVE_TOTAL)
        self._cache: OrderedDict[str, tuple[float, Product]] = OrderedDict()

    def check(self, url: str, weights: Weights, client: str = "unknown") -> LinkCheckResponse:
        """`client` identifies who is asking (an IP address, a WhatsApp number) for rate limiting."""
        url = url.strip()
        product, message = self.catalog.find_by_url(url), None
        if product is None:
            product, message = self._live(url, client)
        if product is None:
            return LinkCheckResponse(
                found=False, source=None, message=message, product=None, alternatives=[], weights=weights,
                dataset=self.catalog.dataset,
            )
        result, alternatives = in_context(self.catalog, product, weights)
        live = product.id not in self.catalog.products
        return LinkCheckResponse(
            found=True, source="live" if live else "snapshot", message=LIVE_NOTE if live else None,
            product=result, alternatives=alternatives, weights=weights, dataset=self.catalog.dataset,
        )

    def _live(self, url: str, client: str) -> tuple[Product | None, str | None]:
        hit = self._cache.get(url)
        if hit and time.monotonic() - hit[0] < CACHE_SECONDS:
            return hit[1], None
        if live_store(url) is None:
            return None, NOT_SUPPORTED
        if not self.limit.allow(client):
            return None, RATE_LIMITED
        product, message = self._read(url)
        if product is not None:  # don't remember failures: they are often a passing network problem
            self._cache[url] = (time.monotonic(), product)
            while len(self._cache) > CACHE_SIZE:
                self._cache.popitem(last=False)
        return product, message

    def _read(self, url: str) -> tuple[Product | None, str | None]:
        try:
            page = self.fetch(url, allowed=lambda u: live_store(u) is not None, timeout=10)
        except FetchError:
            return None, UNREACHABLE
        known = self.catalog.find_by_url(page.url)  # a share link that leads to a snapshot product
        if known is not None:
            return known, None
        details, offer = read_details(page.html, page.url), read_offer(page.html, page.url)
        if details is None or not offer.price:
            return None, NO_PRODUCT
        rb = self.catalog.rulebook
        types = parse_query(details.name, rb).product_types
        if not types:
            return None, f'We found "{details.name}", but we don\'t compare that kind of product yet.'
        category, product_type = types[0]
        return Product(
            id="live-" + hashlib.sha1(canonical_url(page.url).encode()).hexdigest()[:12],
            name=details.name,
            brand=details.brand or "Unknown brand",
            category=category,
            product_type=product_type,
            quantity=self._quantity(details, category, product_type),
            image_url=details.image_url,
            claims=claim_excerpts(details, rb.match_claim),
            listings=[Listing(
                store=live_store(page.url) or live_store(url),
                url=page.url,
                price=offer.price,
                mrp=offer.mrp or None,
                rating=offer.rating,
                review_count=offer.review_count or 0,
                in_stock=offer.in_stock is not False,
            )],
        ), None

    def _quantity(self, details: PageDetails, category: str, product_type: str) -> Quantity | None:
        """The pack size, kept only when it measures the same thing as similar products (ml vs ml, not ml vs pcs)."""
        if details.size is None:
            return None
        value, unit = details.size
        peer_units = {
            _UNIT_FAMILY[p.quantity.unit] for p in self.catalog.products.values()
            if p.category == category and p.product_type == product_type and p.quantity
        }
        return Quantity(value=value, unit=unit) if peer_units == {_UNIT_FAMILY[unit]} else None


def claim_excerpts(details: PageDetails, match: Callable[[str], list]) -> list[str]:
    """Short excerpts holding a claim the rulebook knows: the title, then description sentences and phrases."""
    parts = [details.name, *re.split(r"(?<=[.!?])\s+|\s*[•|;\n]\s*", details.description)]
    out: list[str] = []
    for part in parts:
        pieces = [part] if len(part) <= 200 else part.split(",")  # long sentences: look at each phrase
        for piece in (p.strip() for p in pieces):
            if piece and len(piece) <= 200 and piece not in out and match(piece):
                out.append(piece)
    return out[:8]
