"""Professional, original visuals derived only from reviewed post text."""

import re
import textwrap
from xml.sax.saxutils import escape

import resvg_py


def create_post_image(title: str, body: str, mode: str = "auto") -> bytes | None:
    """Render an original takeaway card when a technical list benefits from it."""
    if mode not in {"auto", "none", "card"}:
        raise ValueError("image_mode must be auto, none, or card")
    points = re.findall(r"(?m)^(?:-|\d+[.)])\s+(.+)$", body)
    technical = re.search(
        r"\b(terraform|kubernetes|architecture|pipeline|bicep|aks|ai|ml|llms?|machine learning"
        r"|models?|agents?|inference|bedrock|sagemaker|foundry|security|cloud)\b",
        body, re.I,
    )
    if mode == "none" or (mode == "auto" and (not technical or len(points) < 2)):
        return None
    if not points:
        points = [p for p in body.split("\n\n") if p.strip() and not p.lstrip().startswith("#")]
    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="630">',
        '<rect width="1200" height="630" fill="#101c30"/>',
        '<rect width="16" height="630" fill="#36d6bc"/>',
        '<g font-family="DejaVu Sans,Arial,sans-serif">',
    ]
    y = 85
    for line in textwrap.wrap(title or "Technical notes", width=42)[:2]:
        parts.append(f'<text x="55" y="{y}" font-size="42" fill="#ffffff">{escape(line)}</text>')
        y += 55
    y += 25
    for index, point in enumerate(points[:3], 1):
        clean = re.sub(r"https?://\S+|#\w+", "", point).strip()
        lines = textwrap.wrap(clean, width=68)
        if len(lines) > 3:
            lines = lines[:3]
            lines[-1] = lines[-1].rstrip("., ") + "..."
        parts.append(f'<text x="55" y="{y}" font-size="25" fill="#36d6bc">{index}</text>')
        for line in lines:
            parts.append(f'<text x="100" y="{y}" font-size="25" fill="#e5edf8">{escape(line)}</text>')
            y += 32
        y += 20
    parts.append("</g></svg>")
    return resvg_py.svg_to_bytes(svg_string="".join(parts))
