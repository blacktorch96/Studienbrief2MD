from pathlib import Path

from pypdf import PdfReader, PdfWriter


def split_pdf_into_chunks(pdf_path: Path, output_dir: Path, chunk_size: int) -> list[tuple[int, int, Path]]:
    """
    Teilt eine PDF in Block-PDFs auf.
    Rückgabe: Liste aus (start_seite, end_seite, chunk_pdf_path)
    Seitenzählung ist 1-basiert für bessere Lesbarkeit.
    """
    reader = PdfReader(str(pdf_path))
    total_pages = len(reader.pages)

    chunk_dir = output_dir / "chunks_pdf"
    chunk_dir.mkdir(parents=True, exist_ok=True)

    chunks = []

    for start_idx in range(0, total_pages, chunk_size):
        end_idx = min(start_idx + chunk_size, total_pages)
        writer = PdfWriter()

        for page_idx in range(start_idx, end_idx):
            writer.add_page(reader.pages[page_idx])

        start_page = start_idx + 1
        end_page = end_idx
        chunk_pdf_path = chunk_dir / f"{pdf_path.stem}_pages_{start_page:04d}_{end_page:04d}.pdf"

        with chunk_pdf_path.open("wb") as f:
            writer.write(f)

        chunks.append((start_page, end_page, chunk_pdf_path))

    return chunks
