# Clover

Search once. Clover compares a product across Indian stores (Amazon.in, Flipkart, Nykaa, Myntra and brand sites) and finds the best deal, ranked by price, rating and a verified Eco Score that flags greenwashing.

Team Terminal-R: Ripunjay Kashyap (AI & backend), Akhil Biju (frontend & product).

## Repo layout

| Folder | What's inside |
|---|---|
| `backend/` | FastAPI server, Eco Score rulebook, product data, tests |
| `frontend/` | Web app (Akhil). For now: `index.html`, a bare API test page |
| `docs/` | [`PLAN.md`](docs/PLAN.md) (implementation plan), [`API.md`](docs/API.md) (frontend contract) |

## Run it on your computer

The API isn't online yet (it goes up on 12 December), so everyone runs their own copy. The pages call `http://localhost:8000`, and `localhost` means **your own computer**, so the backend has to be running on the same computer as your browser.

1. Get the latest code: `git pull` (in a fork, press **Sync fork** on GitHub first).
2. Install [uv](https://docs.astral.sh/uv/) once. It installs Python 3.13 and every dependency for you.
   - macOS / Linux: `curl -LsSf https://astral.sh/uv/install.sh | sh`
   - Windows (PowerShell): `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"`

   Then open a new terminal.
3. Start the backend, and keep that terminal open while you work:
   ```bash
   cd backend
   uv run uvicorn clover.main:app --reload
   ```
   It's ready when it prints `Uvicorn running on http://127.0.0.1:8000`. To check, open http://localhost:8000/api/health. The API docs are at http://localhost:8000/docs. These commands work in PowerShell, Command Prompt and macOS/Linux terminals.
4. Open `frontend/index.html` in a browser (double-clicking the file works) and search for `kajal`.

**"Error: Failed to fetch"** means the page couldn't reach the backend: it isn't running on this computer, it stopped, or it's on another port. Start it (step 3) and reload the page. You don't need a `.env` file for search and link checks.

To run the tests, run `uv run pytest` from the `backend` folder.

## WhatsApp bot

The bot answers on WhatsApp: send what you're shopping for (`organic shampoo`) for the top 3 picks, paste a product link to check its claims, or send `help`. It runs inside the backend and switches on when its settings are present.

1. On [developers.facebook.com](https://developers.facebook.com/), create an app with the WhatsApp product. **WhatsApp > API Setup** shows a test number, its phone number ID and a temporary access token (valid 24 hours). Add the phones that may message the bot there (test mode allows up to 5).
2. Copy `backend/.env.example` to `backend/.env` and fill it in. The app secret is under **App settings > Basic**. The verify token is any random string you choose.
3. Start the backend with the settings: `uv run uvicorn clover.main:app --reload --env-file .env`
4. Meta must reach the server over HTTPS. Locally, open a tunnel to port 8000 (for example `cloudflared tunnel --url http://localhost:8000`).
5. In **WhatsApp > Configuration**, set the callback URL to `https://<tunnel address>/webhooks/whatsapp` and the verify token to your `WHATSAPP_VERIFY_TOKEN`, then subscribe to the `messages` field.
6. Message the test number from a registered phone.

The server rejects webhook calls not signed with the app secret. Replies that fail to send (expired token, unregistered number) are logged as warnings.

## Contributing

`main` is protected: every change goes through a pull request with one approval, and force-pushes are blocked.

Frontend work happens in a fork:

1. Fork this repo and clone your fork.
2. Sync with `main` before you start (the **Sync fork** button on GitHub, or `git pull upstream main`), so you have the latest backend and `docs/API.md`.
3. Create a branch, e.g. `git checkout -b frontend-search-page`.
4. Change files inside `frontend/` only. If you need something from the backend or the API, raise it in the PR or an issue instead of editing `backend/`.
5. Push to your fork and open a pull request into `main`. It merges once it's approved.

To build against the API, run the backend locally (see above) and follow [`docs/API.md`](docs/API.md).

## How the Eco Score works

The Eco Score starts at 40 ("no evidence either way"). Verified certifications that apply to the product's category add points, such as COSMOS, GOTS, EU Ecolabel or BEE star ratings. Claims that can't be true ("chemical-free"), or that have no proof ("eco-friendly" with no certification), lose points. Every change comes with a plain-English reason and its source: India's CCPA Greenwashing Guidelines (2024) or the certifying body.

The rules are editable YAML files in `backend/data/rulebook/`. Product data lives in `backend/data/snapshot/`.
