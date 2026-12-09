"""Loads the rulebook (data/rulebook/*.yaml): categories, stores, certifications and claim rules."""

import re
from dataclasses import dataclass
from pathlib import Path

import yaml

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
RULEBOOK_DIR = DATA_DIR / "rulebook"
CLAIM_KINDS = ("false_absolute", "needs_proof", "vague")


def normalize(text: str) -> str:
    """Lowercase, treat hyphens/underscores as spaces, collapse whitespace."""
    text = text.lower().replace("-", " ").replace("_", " ")
    return re.sub(r"\s+", " ", text).strip()


def phrase_pattern(phrase: str) -> re.Pattern[str]:
    """Match a phrase as whole words inside normalized text."""
    return re.compile(r"(?<!\w)" + re.escape(normalize(phrase)) + r"(?!\w)")


@dataclass(frozen=True)
class Category:
    id: str
    label: str
    product_types: dict[str, tuple[re.Pattern[str], ...]]  # product type -> synonym patterns


@dataclass(frozen=True)
class Certification:
    id: str
    name: str
    issuer: str
    categories: frozenset[str]
    points: float
    substantiates: frozenset[str]
    covers: str
    verify_url: str | None


@dataclass(frozen=True)
class ClaimTag:
    id: str
    kind: str
    label: str
    penalty: float
    why: str
    phrases: tuple[str, ...]
    patterns: tuple[re.Pattern[str], ...]


@dataclass(frozen=True)
class Rulebook:
    categories: dict[str, Category]
    certifications: dict[str, Certification]
    claim_tags: dict[str, ClaimTag]
    stores: dict[str, str]  # store id -> display name
    baseline: float
    cert_weights: tuple[float, ...]
    max_penalty: float
    claims_source: str
    claim_words: frozenset[str]  # every word used in claim phrases (to strip from search queries)

    def match_claim(self, claim: str) -> list[ClaimTag]:
        text = normalize(claim)
        return [tag for tag in self.claim_tags.values() if any(p.search(text) for p in tag.patterns)]

    def certs_backing(self, tag_id: str, category: str) -> list[Certification]:
        return [c for c in self.certifications.values() if tag_id in c.substantiates and category in c.categories]


def _read(path: Path) -> dict:
    with path.open(encoding="utf-8") as f:
        return yaml.safe_load(f)


def load_rulebook(root: Path = RULEBOOK_DIR) -> Rulebook:
    categories = {
        cid: Category(
            id=cid,
            label=c["label"],
            product_types={t: tuple(phrase_pattern(s) for s in syns) for t, syns in c["product_types"].items()},
        )
        for cid, c in _read(root / "categories.yaml").items()
    }

    claims = _read(root / "claims.yaml")
    tags: dict[str, ClaimTag] = {}
    for tid, t in claims["tags"].items():
        if t["kind"] not in CLAIM_KINDS:
            raise ValueError(f"claims.yaml: tag {tid!r} has unknown kind {t['kind']!r}")
        tags[tid] = ClaimTag(
            id=tid,
            kind=t["kind"],
            label=t["label"],
            penalty=float(t["penalty"]),
            why=t["why"],
            phrases=tuple(t["phrases"]),
            patterns=tuple(phrase_pattern(p) for p in t["phrases"]),
        )

    certs: dict[str, Certification] = {}
    for cid, c in _read(root / "certifications.yaml").items():
        unknown_cats = set(c["categories"]) - categories.keys()
        unknown_tags = set(c["substantiates"]) - tags.keys()
        if unknown_cats or unknown_tags:
            raise ValueError(
                f"certifications.yaml: {cid!r} references unknown categories {sorted(unknown_cats)} "
                f"or claim tags {sorted(unknown_tags)}"
            )
        certs[cid] = Certification(
            id=cid,
            name=c["name"],
            issuer=c["issuer"],
            categories=frozenset(c["categories"]),
            points=float(c["points"]),
            substantiates=frozenset(c["substantiates"]),
            covers=c["covers"],
            verify_url=c.get("verify_url"),
        )

    scoring = claims["scoring"]
    return Rulebook(
        categories=categories,
        certifications=certs,
        claim_tags=tags,
        stores={sid: s["name"] for sid, s in _read(root / "stores.yaml").items()},
        baseline=float(scoring["baseline"]),
        cert_weights=tuple(float(w) for w in scoring["cert_weights"]),
        max_penalty=float(scoring["max_penalty"]),
        claims_source=scoring["source"],
        claim_words=frozenset(w for t in tags.values() for p in t.phrases for w in normalize(p).split()),
    )
