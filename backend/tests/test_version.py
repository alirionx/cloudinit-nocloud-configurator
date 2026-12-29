"""FR-021: frontend, backend and OpenAPI document carry the same version."""

import json
import tomllib
from pathlib import Path

from app.main import create_app
from app.settings import Settings

ROOT = Path(__file__).resolve().parents[2]


def test_versions_are_equal():
    """FR-021: the version shown in the navigation is also the version of the API."""
    frontend = json.loads((ROOT / "frontend/package.json").read_text())["version"]
    backend = tomllib.loads((ROOT / "backend/pyproject.toml").read_text())["project"]["version"]
    assert create_app(Settings()).version == backend == frontend
