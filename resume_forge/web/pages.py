"""Pictures of a PDF's pages, for the Review step, and where the proven skills stand on a page. Made in memory and never written to disk."""
from __future__ import annotations

import io
import threading
from functools import lru_cache

import pypdfium2

SCALE = 2                       # 144 dots per inch: sharp on a scaled screen, about 100 KB a page
_one = threading.Lock()         # PDFium must not be used from two threads at once


def page_sizes(data: bytes) -> list[tuple[int, int]]:
    """(width, height) of each picture, so the page can keep their room; empty if the PDF can't be read."""
    with _one:
        try:
            pdf = pypdfium2.PdfDocument(data)
        except pypdfium2.PdfiumError:
            return []
        try:
            return [(round(w * SCALE), round(h * SCALE)) for w, h in (pdf.get_page_size(i) for i in range(len(pdf)))]
        finally:
            pdf.close()


def page_image(data: bytes, n: int) -> bytes | None:
    """Page n (from 1) as a PNG, or None if there is no such page."""
    with _one:
        try:
            pdf = pypdfium2.PdfDocument(data)
        except pypdfium2.PdfiumError:
            return None
        try:
            if not 1 <= n <= len(pdf):
                return None
            out = io.BytesIO()
            pdf[n - 1].render(scale=SCALE).to_pil().save(out, "PNG")
            return out.getvalue()
        finally:
            pdf.close()


@lru_cache(maxsize=16)
def marked_words(data: bytes, n: int, words: tuple[str, ...]) -> dict | None:
    """Where these words stand on page n (from 1), from its top left corner in points: {"w", "h", "marks": [(x, y, w, h)]}."""
    with _one:
        try:
            pdf = pypdfium2.PdfDocument(data)
        except pypdfium2.PdfiumError:
            return None
        try:
            if not 1 <= n <= len(pdf):
                return None
            page = pdf[n - 1]
            (wide, tall), text, found = page.get_size(), page.get_textpage(), set()
            for word in filter(None, words):
                hits = text.search(word, match_case=False, match_whole_word=True)
                while at := hits.get_next():
                    for i in range(text.count_rects(*at)):
                        left, bottom, right, top = text.get_rect(i)
                        found.add((round(left - 1, 1), round(tall - top - 1, 1), round(right - left + 2, 1), round(top - bottom + 2, 1)))
            return {"w": round(wide, 1), "h": round(tall, 1), "marks": sorted(found, key=lambda m: (m[1], m[0]))}
        finally:
            pdf.close()
