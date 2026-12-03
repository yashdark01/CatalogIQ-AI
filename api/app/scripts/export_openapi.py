"""Export deterministic OpenAPI schema snapshot to docs/openapi.json."""
from __future__ import annotations

import json
from pathlib import Path

from app.main import app


def export_openapi(output_path: Path | None = None) -> Path:
    target = output_path or (Path(__file__).resolve().parents[3] / "docs" / "openapi.json")
    schema = app.openapi()
    target.write_text(json.dumps(schema, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return target


if __name__ == "__main__":
    out = export_openapi()
    print(f"Wrote OpenAPI schema snapshot to {out}")
