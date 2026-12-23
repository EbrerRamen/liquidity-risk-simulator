"""The frontend's API types are generated from `frontend/openapi.json`, so that file must match the API."""

import json
from pathlib import Path

from app.cli import openapi_document

SNAPSHOT = Path(__file__).resolve().parents[3] / "frontend" / "openapi.json"


def test_frontend_openapi_snapshot_is_current() -> None:
    assert SNAPSHOT.exists(), f"{SNAPSHOT} is missing"
    committed = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    assert committed == openapi_document(), (
        "The API changed. From backend/, run `uv run python -m app.cli openapi --out ../frontend/openapi.json`, "
        "then `npm run gen:api` in frontend/, and fix whatever the type-check reports."
    )


def test_schema_names_are_unique() -> None:
    """Two models with one name come out as `app__schemas__...` names, which the generated types then carry."""
    names = openapi_document()["components"]["schemas"]
    assert not [n for n in names if n.startswith("app__")]
