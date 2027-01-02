"""A very small PDF maker for tests: it prints a .docx as plain lines, so that the real PDF checks can run without Microsoft Word."""
from __future__ import annotations

import textwrap
from pathlib import Path

from docx import Document

from resume_forge.verify import _para_text

WIDE, HIGH, LEFT, TOP, SIZE = 612, 792, 44, 50, 9


def write_pdf(path, pages: list[list[tuple[float, float, str]]]) -> Path:
    """pages: the lines of each page, as (x, y from the top, text)."""
    parts = ["<< /Type /Catalog /Pages 2 0 R >>",
             f"<< /Type /Pages /Count {len(pages)} /Kids [{' '.join(f'{4 + 2 * n} 0 R' for n in range(len(pages)))}] >>",
             "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"]
    for n, lines in enumerate(pages):
        said = "\n".join(f"BT /F1 {SIZE} Tf {x} {HIGH - y} Td ({t.replace(chr(92), chr(92) * 2).replace('(', chr(92) + '(').replace(')', chr(92) + ')')}) Tj ET"
                         for x, y, t in lines)
        parts += [f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {WIDE} {HIGH}] /Contents {5 + 2 * n} 0 R /Resources << /Font << /F1 3 0 R >> >> >>",
                  f"<< /Length {len(said.encode('cp1252', 'replace'))} >>\nstream\n{said}\nendstream"]
    out, starts = b"%PDF-1.4\n", []
    for n, part in enumerate(parts, 1):
        starts.append(len(out))
        out += f"{n} 0 obj\n{part}\nendobj\n".encode("cp1252", "replace")
    table = "".join(f"{s:010d} 00000 n \n" for s in starts)
    out += (f"xref\n0 {len(parts) + 1}\n0000000000 65535 f \n{table}trailer\n<< /Size {len(parts) + 1} /Root 1 0 R >>\nstartxref\n{len(out)}\n%%EOF\n").encode()
    Path(path).write_bytes(out)
    return Path(path)


def lines_of(docx, breaks: tuple[str, ...] = (), gap: float = 12) -> list[list[tuple[float, float, str]]]:
    """The paragraphs of a .docx as lines. A new page starts at a paragraph that begins with one of breaks, or when a page is full."""
    pages, y = [[]], TOP
    for p in Document(str(docx)).paragraphs:
        text = _para_text(p)
        left, _, right = text.partition("\t")
        if any(text.startswith(b) for b in breaks) or y > HIGH - 60:
            pages.append([])
            y = TOP
        for n, line in enumerate(textwrap.wrap(left, 105) or [""]):
            y += gap
            pages[-1].append((LEFT, y, line))
            if right and n == 0:
                pages[-1].append((WIDE - LEFT - 4.6 * len(right), y, right))
    return pages


def print_docx(docx, pdf, breaks: tuple[str, ...] = ()) -> Path:
    return write_pdf(pdf, lines_of(docx, breaks))
