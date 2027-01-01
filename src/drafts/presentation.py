"""Professional, original visuals derived only from reviewed post text."""

import io
import re
import textwrap

from PIL import Image, ImageDraw, ImageFont


def create_post_image(title: str, body: str, mode: str = "auto") -> bytes | None:
    """Render an original takeaway card when a technical list benefits from it."""
    if mode not in {"auto", "none", "card"}:
        raise ValueError("image_mode must be auto, none, or card")
    points = re.findall(r"(?m)^(?:-|\d+[.)])\s+(.+)$", body)
    technical = re.search(r"\b(terraform|kubernetes|architecture|pipeline|bicep|aks)\b", body, re.I)
    if mode == "none" or (mode == "auto" and (not technical or len(points) < 2)):
        return None
    if not points:
        points = [p for p in body.split("\n\n") if p.strip() and not p.lstrip().startswith("#")]
    image = Image.new("RGB", (1200, 630), "#101c30")
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, 16, 630), fill="#36d6bc")
    heading = ImageFont.load_default(size=42)
    font = ImageFont.load_default(size=25)
    y = 45
    for line in textwrap.wrap(title or "Technical notes", width=42)[:2]:
        draw.text((55, y), line, font=heading, fill="#ffffff")
        y += 55
    y += 25
    for index, point in enumerate(points[:3], 1):
        clean = re.sub(r"https?://\S+|#\w+", "", point).strip()
        lines = textwrap.wrap(clean, width=68)
        if len(lines) > 3:
            lines = lines[:3]
            lines[-1] = lines[-1].rstrip("., ") + "..."
        draw.text((55, y), str(index), font=font, fill="#36d6bc")
        for line in lines:
            draw.text((100, y), line, font=font, fill="#e5edf8")
            y += 32
        y += 20
    output = io.BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()
