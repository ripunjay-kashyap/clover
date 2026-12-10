import json

import httpx2
import pytest
from factories import eyeliners, offline

from clover.linkcheck import LIVE_NOTE, NOT_SUPPORTED, RATE_LIMITED, UNREACHABLE, LinkChecker, RateLimit, live_store
from clover.live.storepage import FetchError, Page, fetch_page
from clover.models import Weights

LIVE_URL = "https://www.flipkart.com/brightlash-liner/p/itmlive0001?pid=LIVE1"


def flipkart_page(name: str, price: float = 249) -> str:
    """A page shaped like Flipkart's: one JSON-LD Product, boilerplate description (brands are made up)."""
    product = {
        "@type": "Product", "name": name, "brand": {"@type": "Brand", "name": "BrightLash"},
        "description": "Flipkart.com: Only Genuine Products. 30 Day Replacement Guarantee.",
        "offers": {"@type": "Offer", "price": price, "availability": "http://schema.org/InStock"},
        "aggregateRating": {"ratingValue": 3.9, "ratingCount": 812},
    }
    return f'<script type="application/ld+json">{json.dumps([product])}</script>'


class FakeStore:
    """Serves made-up pages by URL and records what was fetched."""

    def __init__(self, pages: dict[str, Page]):
        self.pages, self.fetched = pages, []

    def __call__(self, url, allowed=None, timeout=None):
        self.fetched.append(url)
        if url not in self.pages:
            raise FetchError("HTTP 404")
        return self.pages[url]


@pytest.fixture
def catalog(catalog_of):
    return catalog_of(*eyeliners())


@pytest.mark.parametrize("url, store", [
    ("https://www.flipkart.com/x/p/itm1", "flipkart"),
    ("https://dl.flipkart.com/s/AbCd12", "flipkart"),
    ("https://www.nykaa.com/x/p/1?skuId=2", "nykaa"),
    ("https://www.myntra.com/123", None),  # refuses automated requests
    ("https://evil.example/www.flipkart.com", None),
    ("https://flipkart.com.evil.example/x", None),
    ("https://www.flipkart.com:8443/x", None),
    ("http://169.254.169.254/latest", None),
    ("file:///etc/passwd", None),
])
def test_only_known_store_hosts_are_fetched(url, store):
    assert live_store(url) == store


def test_flipkart_links_match_only_the_same_variant(catalog):
    base = "https://www.flipkart.com/purenova-liner/p/itmabc123"
    assert catalog.find_by_url(f"{base}?pid=x&affid=share").id == "chemical-free"
    assert catalog.find_by_url(base).id == "chemical-free"  # no variant given: the item code is enough
    assert catalog.find_by_url(f"{base}?pid=OTHER") is None  # another size or seller under the same item


def test_unsupported_link_is_not_fetched(catalog):
    store = FakeStore({})
    result = LinkChecker(catalog, fetch=store).check("https://example.com/item", Weights())
    assert (result.found, result.message, store.fetched) == (False, NOT_SUPPORTED, [])


def test_redirect_to_another_host_is_refused():
    def handler(request):
        return httpx2.Response(302, headers={"location": "http://169.254.169.254/latest/meta-data"})

    with httpx2.Client(transport=httpx2.MockTransport(handler)) as client:
        with pytest.raises(FetchError, match="not a store we can check"):
            fetch_page("https://dl.flipkart.com/s/x", allowed=lambda u: live_store(u) is not None, client=client)


def test_share_link_leading_to_a_snapshot_product(catalog):
    final = "https://www.flipkart.com/purenova-liner/p/itmabc123?pid=X&affid=share"
    store = FakeStore({"https://dl.flipkart.com/s/Ab12": Page(url=final, html="")})
    result = LinkChecker(catalog, fetch=store).check("https://dl.flipkart.com/s/Ab12", Weights())
    assert (result.found, result.source, result.product.id) == (True, "snapshot", "chemical-free")
    assert result.message is None


def test_live_product_is_audited_and_compared(catalog):
    store = FakeStore({LIVE_URL: Page(url=LIVE_URL, html=flipkart_page("BrightLash Chemical Free Eyeliner (4 ml)"))})
    result = LinkChecker(catalog, fetch=store).check(LIVE_URL, Weights())
    assert (result.found, result.source, result.message) == (True, "live", LIVE_NOTE)
    p = result.product
    assert (p.brand, p.category, p.product_type, p.quantity.value, p.quantity.unit) == (
        "BrightLash", "makeup", "eyeliner", 4, "ml"
    )
    assert (p.best_offer.price, p.best_offer.store_name, p.rating.value, p.rating.count) == (249, "Flipkart", 3.9, 812)
    assert p.eco.verdict == "misleading"  # "Chemical Free" can't be true
    assert [a.id for a in result.alternatives][0] == "certified"


def test_live_results_are_cached(catalog):
    store = FakeStore({LIVE_URL: Page(url=LIVE_URL, html=flipkart_page("BrightLash Eyeliner"))})
    links = LinkChecker(catalog, fetch=store)
    links.check(LIVE_URL, Weights())
    links.check(LIVE_URL, Weights())
    assert store.fetched == [LIVE_URL]


def test_page_we_cannot_use(catalog):
    store = FakeStore({LIVE_URL: Page(url=LIVE_URL, html=flipkart_page("BrightLash Wireless Earbuds"))})
    result = LinkChecker(catalog, fetch=store).check(LIVE_URL, Weights())
    assert not result.found and "don't compare that kind of product" in result.message
    assert LinkChecker(catalog, fetch=offline).check(LIVE_URL, Weights()).message == UNREACHABLE


def test_rate_limit_per_client_and_overall():
    now = [0.0]
    limit = RateLimit(per_client=2, total=3, window=60, clock=lambda: now[0])
    assert [limit.allow("a"), limit.allow("a"), limit.allow("a")] == [True, True, False]
    assert [limit.allow("b"), limit.allow("c")] == [True, False]  # everyone together: 3 a minute
    now[0] = 61
    assert limit.allow("a") and limit.allow("c")


def test_live_reads_are_rate_limited_but_snapshot_hits_are_not(catalog):
    other = LIVE_URL.replace("itmlive0001", "itmlive0002")
    store = FakeStore({u: Page(url=u, html=flipkart_page("BrightLash Eyeliner")) for u in (LIVE_URL, other)})
    links = LinkChecker(catalog, fetch=store, limit=RateLimit(per_client=1, total=10))
    assert links.check(LIVE_URL, Weights(), client="1.2.3.4").found
    assert links.check(other, Weights(), client="1.2.3.4").message == RATE_LIMITED
    assert links.check(other, Weights(), client="5.6.7.8").found  # another client has its own allowance
    assert links.check(LIVE_URL, Weights(), client="1.2.3.4").found  # cached: no new page read
    snapshot_link = "https://www.nykaa.com/herbsy-eyeliner/p/123"
    assert links.check(snapshot_link, Weights(), client="1.2.3.4").source == "snapshot"
    assert store.fetched == [LIVE_URL, other]
