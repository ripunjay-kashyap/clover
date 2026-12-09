"""Server entry point: `uv run uvicorn clover.main:app --reload` (from backend/)."""

from .api import create_app

app = create_app()
