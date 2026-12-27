"""Run from the repository root with python -m uvicorn backend.main:app."""

from backend.api.app import create_app

app = create_app()
