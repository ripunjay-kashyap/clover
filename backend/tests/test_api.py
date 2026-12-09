import pytest
from factories import eyeliners, offline
from fastapi.testclient import TestClient

from clover.api import create_app
from clover.linkcheck import LinkChecker


@pytest.fixture
def client(catalog_of):
    catalog = catalog_of(*eyeliners())
    return TestClient(create_app(catalog, links=LinkChecker(catalog, fetch=offline)))


def test_search_returns_ranked_results(client):
    response = client.get("/api/search", params={"q": "organic eyeliner"})
    assert response.status_code == 200
    body = response.json()
    assert [r["id"] for r in body["results"]] == ["certified", "plain", "chemical-free"]
    assert body["stores_scanned"] == ["Amazon.in", "Flipkart", "Nykaa"]
    assert body["dataset"]["kind"] == "fixture"
    assert body["weights"] == {"price": 30, "rating": 30, "eco": 40}


def test_search_rejects_all_zero_weights(client):
    response = client.get("/api/search", params={"q": "eyeliner", "price": 0, "rating": 0, "eco": 0})
    assert response.status_code == 422


def test_search_rejects_unknown_category(client):
    assert client.get("/api/search", params={"q": "eyeliner", "category": "toys"}).status_code == 422


def test_product_detail_includes_alternatives(client):
    response = client.get("/api/products/chemical-free")
    assert response.status_code == 200
    body = response.json()
    assert body["product"]["eco"]["verdict"] == "misleading"
    assert {a["id"] for a in body["alternatives"]} == {"certified", "plain"}
    assert client.get("/api/products/nope").status_code == 404


@pytest.mark.parametrize(
    ("url", "product_id"),
    [
        ("https://www.amazon.in/gp/product/B0TESTAAAA/ref=sr_1_1?keywords=liner", "certified"),
        ("https://flipkart.com/anything/p/itmabc123?pid=Y&lid=Z", "chemical-free"),
    ],
)
def test_check_link_matches_messy_store_urls(client, url, product_id):
    body = client.post("/api/check-link", json={"url": url}).json()
    assert body["found"] is True
    assert body["product"]["id"] == product_id


def test_check_link_unknown_url(client):
    body = client.post("/api/check-link", json={"url": "https://www.nykaa.com/something-else/p/999"}).json()
    assert body["found"] is False
    assert body["product"] is None


def test_check_link_rejects_all_zero_weights(client):
    response = client.post(
        "/api/check-link",
        json={"url": "https://example.com/x", "weights": {"price": 0, "rating": 0, "eco": 0}},
    )
    assert response.status_code == 422


def test_reference_endpoints(client):
    assert client.get("/api/health").json()["status"] == "ok"
    assert len(client.get("/api/categories").json()) == 6
    makeup_certs = {c["id"] for c in client.get("/api/certifications", params={"category": "makeup"}).json()}
    assert "cosmos_organic" in makeup_certs
    assert "gots" not in makeup_certs
