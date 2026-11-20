"""Rendering PDF pages to images with a cap on the image size.

A PDF page can be up to 200 × 200 inches. Rendered at the scale used for QR codes that
would be gigabytes of memory, and pdfium allocates it before Pillow's own limit applies,
so one crafted PDF in the mailbox could take the whole container down.
"""

from __future__ import annotations

import math

import pypdfium2 as pdfium
from PIL import Image

# About 100 MB as RGBA; an A4 page at the usual scales stays well below it.
MAX_RENDER_PIXELS = 25_000_000


def capped_scale(width: float, height: float, scale: float) -> float:
    """``scale`` reduced so the rendered page has at most MAX_RENDER_PIXELS pixels."""
    if width <= 0 or height <= 0:
        raise ValueError("PDF page has no size")
    pixels = width * scale * height * scale
    if pixels <= MAX_RENDER_PIXELS:
        return scale
    return math.sqrt(MAX_RENDER_PIXELS / (width * height))


def render_page(page: pdfium.PdfPage, scale: float) -> Image.Image:
    width, height = page.get_size()
    image: Image.Image = page.render(scale=capped_scale(width, height, scale)).to_pil()
    return image
