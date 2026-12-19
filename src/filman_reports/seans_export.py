"""Render the ``/filmweb seans`` picker as one self-contained HTML file."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

TEMPLATE_PATH = Path(__file__).parent / "templates" / "seans_picker.html"
PLACEHOLDER = "__SEANS_DATA__"


def _slugify(value: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", str(value)).strip("-").lower()
    return slug or "x"


def embed_json(data: dict[str, Any]) -> str:
    """Serialise for a ``<script type="application/json">`` block.

    Every ``<`` becomes ``\\u003c`` so no title or synopsis can close the script
    element or open an HTML comment inside it; ``\\u003c`` is still plain JSON.
    """
    return json.dumps(data, ensure_ascii=False).replace("<", "\\u003c")


def export_seans_html(data: dict[str, Any], out_dir: str | Path = "output") -> Path:
    """Write the picker for ``data`` (see ``build_seans_data``) and return its path."""
    template = TEMPLATE_PATH.read_text(encoding="utf-8")
    if PLACEHOLDER not in template:
        raise RuntimeError(f"{TEMPLATE_PATH.name} has no {PLACEHOLDER} placeholder")

    meta = data.get("meta", {})
    participants = list(meta.get("participants") or [])
    slug = "_".join(_slugify(name) for name in participants[:4]) or "ekipa"
    if len(participants) > 4:
        slug += f"_plus{len(participants) - 4}"
    stamp = str(meta.get("generated_at", ""))[:10] or "seans"

    target = Path(out_dir)
    target.mkdir(parents=True, exist_ok=True)
    path = target / f"seans_{slug}_{stamp}.html"
    path.write_text(template.replace(PLACEHOLDER, embed_json(data)), encoding="utf-8")
    return path
