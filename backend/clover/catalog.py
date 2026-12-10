"""Loads product data (data/snapshot/*.json), checks it against the rulebook, and pre-computes Eco Scores."""

import re
from datetime import date
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from pydantic import ValidationError

from .audit import audit
from .models import DatasetInfo, DatasetKind, Product, SnapshotFile
from .rulebook import DATA_DIR, Rulebook

SNAPSHOT_DIR = DATA_DIR / "snapshot"


def canonical_url(url: str) -> str:
    """Reduce a product link to a stable key, so links with tracking junk still match."""
    parts = urlsplit(url.strip())
    host = parts.netloc.lower().removeprefix("www.")
    path = parts.path.rstrip("/")
    if "amazon." in host:
        m = re.search(r"/(?:dp|gp/product|gp/aw/d)/([A-Z0-9]{10})", path, re.I)
        if m:
            return f"{host}/dp/{m.group(1).upper()}"
    if "flipkart." in host:
        m = re.search(r"/p/(itm[0-9a-z]+)", path, re.I)
        if m:
            return f"{host}/p/{m.group(1).lower()}"
    return f"{host}{path}"


def flipkart_variant(url: str) -> str | None:
    """Flipkart's ?pid= picks one variant (a size, or another seller's product) under one item code."""
    parts = urlsplit(url.strip())
    if "flipkart." not in parts.netloc.lower():
        return None
    pid = parse_qs(parts.query).get("pid", [None])[0]
    return pid.upper() if pid else None


class Catalog:
    def __init__(self, products: list[Product], rulebook: Rulebook, kind: DatasetKind, captured_at: date):
        self.rulebook = rulebook
        self.products: dict[str, Product] = {}
        self._by_url: dict[str, str] = {}
        self._variant: dict[str, str | None] = {}
        for product in products:
            self._check(product)
            self.products[product.id] = product
            for listing in product.listings:
                key = canonical_url(listing.url)
                if key in self._by_url:
                    raise ValueError(f"Listing URL {listing.url!r} appears in {self._by_url[key]!r} and {product.id!r}")
                self._by_url[key] = product.id
                self._variant[key] = flipkart_variant(listing.url)
        self.eco = {pid: audit(p, rulebook) for pid, p in self.products.items()}
        self.dataset = DatasetInfo(kind=kind, captured_at=captured_at, product_count=len(self.products))

    def _check(self, p: Product) -> None:
        rb = self.rulebook
        problems = []
        if p.id in self.products:
            problems.append("duplicate product id")
        category = rb.categories.get(p.category)
        if category is None:
            problems.append(f"unknown category {p.category!r}")
        elif p.product_type not in category.product_types:
            problems.append(f"product_type {p.product_type!r} is not listed under {p.category!r} in categories.yaml")
        problems += [f"unknown store {l.store!r}" for l in p.listings if l.store not in rb.stores]
        cert_ids = [c.id for c in p.certifications]
        problems += [f"unknown certification {c!r}" for c in cert_ids if c not in rb.certifications]
        if len(set(cert_ids)) != len(cert_ids):
            problems.append("a certification is listed twice")
        if problems:
            raise ValueError(f"Product {p.id!r}: " + "; ".join(problems))

    @classmethod
    def load(cls, rulebook: Rulebook, directory: Path = SNAPSHOT_DIR) -> "Catalog":
        files = sorted(directory.glob("*.json"))
        if not files:
            raise FileNotFoundError(f"No snapshot files in {directory}")
        snapshots = []
        for f in files:
            try:
                snapshots.append(SnapshotFile.model_validate_json(f.read_text(encoding="utf-8")))
            except ValidationError as e:
                raise ValueError(f"{f.name}: {e}") from e
        return cls(
            products=[p for s in snapshots for p in s.products],
            rulebook=rulebook,
            kind="fixture" if any(s.kind == "fixture" for s in snapshots) else "snapshot",
            captured_at=min(s.captured_at for s in snapshots),
        )

    def find_by_url(self, url: str) -> Product | None:
        key = canonical_url(url)
        product_id = self._by_url.get(key)
        if product_id is None:
            return None
        wanted, ours = flipkart_variant(url), self._variant[key]
        if wanted and ours and wanted != ours:
            return None  # same Flipkart item code, but a different variant: not our product
        return self.products[product_id]

    def peers(self, product: Product) -> list[Product]:
        """Products of the same type, including the product itself."""
        return [
            p for p in self.products.values()
            if p.category == product.category and p.product_type == product.product_type
        ]

    def store_names(self, products: list[Product] | None = None) -> list[str]:
        source = products if products else self.products.values()
        ids = {l.store for p in source for l in p.listings}
        return [name for sid, name in self.rulebook.stores.items() if sid in ids]
