"""Gemeinsame Hilfen für die Tests (alle synthetisch - keine echten Studienbriefe im Repository)."""

import io
from pathlib import Path

import pytest


def make_text_pdf(path: Path, pages: list[str]) -> Path:
    """Schreibt eine minimale PDF mit auswählbarem Text (eine Textzeile pro Seite)."""
    objects: list[bytes] = []
    n = len(pages)
    # Objekte: 1 Katalog, 2 Seitenbaum, 3 Schrift, danach je Seite (Seite, Inhalt)
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    kids = " ".join(f"{4 + 2 * i} 0 R" for i in range(n))
    objects.append(f"<< /Type /Pages /Kids [{kids}] /Count {n} >>".encode())
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    for i, text in enumerate(pages):
        content = f"BT /F1 14 Tf 72 720 Td ({text}) Tj ET".encode("latin-1")
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents {5 + 2 * i} 0 R "
            f"/Resources << /Font << /F1 3 0 R >> >> >>".encode()
        )
        objects.append(b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream")
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for num, body in enumerate(objects, start=1):
        offsets.append(out.tell())
        out.write(f"{num} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = out.tell()
    out.write(f"xref\n0 {len(objects) + 1}\n".encode() + b"0000000000 65535 f \n")
    for off in offsets:
        out.write(f"{off:010d} 00000 n \n".encode())
    out.write(f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    path.write_bytes(out.getvalue())
    return path


def make_blank_pdf(path: Path, pages: int = 2) -> Path:
    """PDF ohne Textlayer (wie ein Scan ohne OCR)."""
    from pypdf import PdfWriter

    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=595, height=842)
    with path.open("wb") as f:
        writer.write(f)
    return path


@pytest.fixture
def text_pdf(tmp_path):
    return make_text_pdf(tmp_path / "text.pdf", ["Dies ist eine ausreichend lange Textzeile auf Seite eins.", "Zweite Seite mit genug auswaehlbarem Text."])


@pytest.fixture
def blank_pdf(tmp_path):
    return make_blank_pdf(tmp_path / "scan.pdf")
