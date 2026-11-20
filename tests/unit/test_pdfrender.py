"""Rendering PDF pages never allocates more than MAX_RENDER_PIXELS."""

from __future__ import annotations

import io

import pypdfium2 as pdfium
import pytest

from app.ingest.pdfrender import MAX_RENDER_PIXELS, capped_scale, render_page
from app.ingest.qr import pdf_images


def _pdf(width: float, height: float) -> bytes:
    pdf = pdfium.PdfDocument.new()
    pdf.new_page(width, height)
    buf = io.BytesIO()
    pdf.save(buf)
    pdf.close()
    return buf.getvalue()


def test_a4_keeps_requested_scale() -> None:
    assert capped_scale(595, 842, 2.5) == 2.5


def test_huge_page_is_scaled_down() -> None:
    scale = capped_scale(14400, 14400, 2.5)
    assert (14400 * scale) ** 2 <= MAX_RENDER_PIXELS * 1.0001


def test_page_without_size_is_refused() -> None:
    with pytest.raises(ValueError):
        capped_scale(0, 842, 2.5)


def test_render_of_maximal_page_stays_within_limit() -> None:
    pdf = pdfium.PdfDocument(_pdf(14400, 14400))
    try:
        image = render_page(pdf[0], 2.5)
    finally:
        pdf.close()
    assert image.width * image.height <= MAX_RENDER_PIXELS * 1.001


def test_qr_rendering_uses_the_cap() -> None:
    (image,) = pdf_images(_pdf(14400, 14400))
    assert image.width * image.height <= MAX_RENDER_PIXELS * 1.001
