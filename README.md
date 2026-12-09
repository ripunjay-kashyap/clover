# Clover

Search once. Clover compares a product across Indian stores (Amazon.in, Flipkart, Nykaa, Myntra and brand sites) and finds the best deal, ranked by price, rating and a verified Eco Score that flags greenwashing.

Team Terminal-R: Ripunjay Kashyap (AI & backend), Akhil Biju (frontend & product).

## Repo layout

| Folder | What's inside |
|---|---|
| `backend/` | FastAPI server, Eco Score rulebook, product data, tests |
| `frontend/` | Web app (Akhil). For now: `index.html`, a bare API test page |
| `docs/` | [`PLAN.md`](docs/PLAN.md) (implementation plan), [`API.md`](docs/API.md) (frontend contract) |

## Run the backend

Needs [uv](https://docs.astral.sh/uv/) (it installs Python 3.13 and every dependency).

```bash
cd backend
uv run uvicorn clover.main:app --reload    # http://localhost:8000, docs at /docs
uv run pytest                              # tests
```

Then open `frontend/index.html` in a browser to try it.

## How the Eco Score works

The Eco Score starts at 40 ("no evidence either way"). Verified certifications that apply to the product's category add points, such as COSMOS, GOTS, EU Ecolabel or BEE star ratings. Claims that can't be true ("chemical-free"), or that have no proof ("eco-friendly" with no certification), lose points. Every change comes with a plain-English reason and its source: India's CCPA Greenwashing Guidelines (2024) or the certifying body.

The rules are editable YAML files in `backend/data/rulebook/`. Product data lives in `backend/data/snapshot/`.
