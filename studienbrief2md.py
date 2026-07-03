import argparse
import json
from pathlib import Path
import re

from pypdf import PdfReader, PdfWriter

from docling.datamodel.base_models import InputFormat
from docling.datamodel.pipeline_options import PdfPipelineOptions
from docling.document_converter import DocumentConverter, PdfFormatOption
from docling_core.types.doc.base import ImageRefMode


# ------------------------------------------------------------
# Konfiguration (Standardwerte, per CLI überschreibbar)
# ------------------------------------------------------------
DEFAULT_OUTPUT_DIR = Path("output_docling")
DEFAULT_CHUNK_SIZE = 8  # Startwert für große/problematische PDFs
BOILERPLATE_MIN_CHUNK_RATIO = 0.4  # ab diesem Anteil unterschiedlicher Blöcke gilt ein Bild/eine Textzeile als Kopf-/Fußzeile
POSITION_BUCKET_SIZE = 0.02  # Rasterung der auf die Seitengröße normierten Bildposition (2 % Toleranz)
LOGO_MAX_RELATIVE_SIZE = 0.2  # nur kleine Bilder (Icons/Logos) kommen als Kopf-/Fußzeile in Frage

IMAGE_LINE_RE = re.compile(r"^!\[[^\]]*\]\(([^)]+)\)$")


# ------------------------------------------------------------
# Hilfsfunktionen
# ------------------------------------------------------------
def sanitize_markdown(md: str) -> str:
    """
    Leichte Bereinigung:
    - Windows-Zeilenenden normalisieren
    - übermäßige Leerzeilen reduzieren
    - Backslashes in Bildpfaden (Windows) zu Markdown-tauglichen Slashes
    """
    md = md.replace("\r\n", "\n").replace("\r", "\n")
    md = re.sub(r"\n{3,}", "\n\n", md)
    md = re.sub(r"(!\[[^\]]*\]\()([^)]+)(\))", lambda m: m.group(1) + m.group(2).replace("\\", "/") + m.group(3), md)
    return md.strip() + "\n"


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


def build_docling_converter() -> DocumentConverter:
    """
    Docling-Konfiguration:
    - OCR aus (Studienbriefe enthalten eingebetteten Text, kein Scan)
    - Bilder/Grafiken werden gerendert und als Dateien referenziert
    - Formeln werden erkannt und als LaTeX ausgegeben
    """
    pipeline_options = PdfPipelineOptions()
    pipeline_options.do_ocr = False
    pipeline_options.generate_page_images = False
    pipeline_options.generate_picture_images = True
    pipeline_options.do_formula_enrichment = True
    pipeline_options.images_scale = 1.5

    converter = DocumentConverter(
        format_options={
            InputFormat.PDF: PdfFormatOption(pipeline_options=pipeline_options)
        }
    )
    return converter


def _position_bucket(bbox, page_size) -> tuple[float, float, float, float] | None:
    """
    Normiert eine Bild-Bounding-Box auf die Seitengröße (0..1) und rastert sie,
    damit minimale Positions-Schwankungen zwischen Seiten (Sub-Pixel-Jitter)
    noch als "gleiche Position" erkannt werden. Große Bilder (keine Icons/Logos)
    werden ausgeschlossen.
    """
    if not page_size or not page_size.width or not page_size.height:
        return None

    width, height = page_size.width, page_size.height
    rel_width = (bbox.r - bbox.l) / width
    rel_height = (bbox.t - bbox.b) / height
    if rel_width > LOGO_MAX_RELATIVE_SIZE or rel_height > LOGO_MAX_RELATIVE_SIZE:
        return None

    def bucket(value: float) -> float:
        return round(value / POSITION_BUCKET_SIZE) * POSITION_BUCKET_SIZE

    return (
        bucket(bbox.l / width),
        bucket(bbox.t / height),
        bucket(bbox.r / width),
        bucket(bbox.b / height),
    )


def _image_positions(document) -> list[tuple[float, float, float, float] | None]:
    """
    Liefert je Bild im Dokument (in derselben Reihenfolge, in der sie beim
    Markdown-Export referenziert werden) dessen gerasterte Seitenposition,
    oder None, wenn keine Positionsangabe verfügbar oder das Bild zu groß ist.
    """
    positions = []
    for picture in document.pictures:
        prov = picture.prov[0] if picture.prov else None
        page = document.pages.get(prov.page_no) if prov else None
        positions.append(_position_bucket(prov.bbox, page.size if page else None) if prov else None)
    return positions


def convert_chunk_pdf_to_markdown(
    converter: DocumentConverter, chunk_pdf_path: Path, chunk_md_path: Path
) -> tuple[str, list]:
    """
    Konvertiert eine einzelne Block-PDF mit Docling nach Markdown.
    Bilder werden neben der Markdown-Datei in `<chunk_md_stem>_artifacts/`
    abgelegt und relativ dazu referenziert. Die Seitenposition jedes Bildes
    wird zusätzlich in einer JSON-Datei gespeichert (Grundlage für die
    Kopf-/Fußzeilen-Erkennung, auch bei wiederverwendeten Blöcken/Resume).
    """
    result = converter.convert(str(chunk_pdf_path))
    document = result.document

    image_positions = _image_positions(document)

    artifacts_dir = Path(f"{chunk_md_path.stem}_artifacts")
    document.save_as_markdown(chunk_md_path, artifacts_dir=artifacts_dir, image_mode=ImageRefMode.REFERENCED)

    md = sanitize_markdown(chunk_md_path.read_text(encoding="utf-8"))
    chunk_md_path.write_text(md, encoding="utf-8")

    positions_path = chunk_md_path.with_suffix(".positions.json")
    positions_path.write_text(json.dumps(image_positions), encoding="utf-8")

    return md, image_positions


def _load_image_positions(chunk_md_path: Path) -> list:
    positions_path = chunk_md_path.with_suffix(".positions.json")
    if not positions_path.exists():
        return []
    raw = json.loads(positions_path.read_text(encoding="utf-8"))
    return [tuple(p) if p is not None else None for p in raw]


def wrap_block(chunk_md: str, start_page: int, end_page: int) -> str:
    return (
        f"\n\n<!-- BLOCK START: Seiten {start_page}-{end_page} -->\n\n"
        f"{chunk_md}\n"
        f"\n<!-- BLOCK ENDE: Seiten {start_page}-{end_page} -->\n"
    )


def _is_boilerplate_candidate_line(stripped_line: str) -> bool:
    """
    Nur einzeilige Fließtext-Zeilen kommen als wiederkehrende Kopf-/Fußzeile in
    Frage - keine Überschriften, Listen, Tabellen, Bilder oder reinen Seitenzahlen
    (letztere sollen erhalten bleiben, da sie sich von Seite zu Seite unterscheiden).
    """
    if not stripped_line or stripped_line.isdigit():
        return False
    if IMAGE_LINE_RE.match(stripped_line):
        return False
    return not stripped_line.startswith(("#", "-", "|", "<!--"))


def find_boilerplate(chunk_records: list[tuple[str, list]]) -> tuple[set[tuple], set[str]]:
    """
    Ermittelt Bildpositionen und Textzeilen, die in einem großen Anteil der
    Blöcke vorkommen (typischerweise Logo, Kursname oder Semesterangabe in der
    Kopf-/Fußzeile). Bilder werden dabei über ihre auf die Seite normierte
    Position identifiziert (nicht über den Bildinhalt), da Docling optisch
    identische Grafiken wie ein Logo auf verschiedenen Seiten leicht
    unterschiedlich zuschneidet/exportiert. Maßgeblich ist die Anzahl
    unterschiedlicher Blöcke, nicht die reine Trefferzahl - so bleiben
    Diagramme erhalten, die (z. B. durch Folienanimationen) mehrfach innerhalb
    eines einzelnen Themenblocks auftauchen, aber nicht über das Dokument
    verteilt sind.
    """
    position_chunk_hits: dict[tuple, set[int]] = {}
    line_chunk_hits: dict[str, set[int]] = {}

    for chunk_idx, (text, positions) in enumerate(chunk_records):
        for position in positions:
            if position is not None:
                position_chunk_hits.setdefault(position, set()).add(chunk_idx)
        for line in text.splitlines():
            stripped = line.strip()
            if _is_boilerplate_candidate_line(stripped):
                line_chunk_hits.setdefault(stripped, set()).add(chunk_idx)

    num_chunks = len(chunk_records)
    if num_chunks < 2:
        return set(), set()

    min_chunks = max(2, round(num_chunks * BOILERPLATE_MIN_CHUNK_RATIO))
    boilerplate_positions = {p for p, seen_in in position_chunk_hits.items() if len(seen_in) >= min_chunks}
    boilerplate_lines = {t for t, seen_in in line_chunk_hits.items() if len(seen_in) >= min_chunks}
    return boilerplate_positions, boilerplate_lines


def strip_boilerplate(
    md: str, image_positions: list, boilerplate_positions: set[tuple], boilerplate_lines: set[str]
) -> str:
    """Entfernt zuvor per find_boilerplate() erkannte Kopf-/Fußzeilen-Zeilen."""
    kept_lines = []
    image_idx = 0
    for line in md.splitlines():
        stripped = line.strip()
        if IMAGE_LINE_RE.match(stripped):
            position = image_positions[image_idx] if image_idx < len(image_positions) else None
            image_idx += 1
            if position is not None and position in boilerplate_positions:
                continue
        elif stripped in boilerplate_lines:
            continue
        kept_lines.append(line)
    return "\n".join(kept_lines)


def collect_pdf_paths(input_path: Path) -> list[Path]:
    """
    Liefert die zu verarbeitenden PDF-Pfade: entweder die Datei selbst
    oder (bei einem Ordner) alle direkt darin liegenden *.pdf-Dateien.
    """
    if input_path.is_dir():
        return sorted(input_path.glob("*.pdf"))
    return [input_path]


# ------------------------------------------------------------
# Hauptlogik
# ------------------------------------------------------------
def convert_pdf(
    pdf_path: Path,
    converter: DocumentConverter,
    output_dir: Path,
    chunk_size: int,
    keep_chunk_pdfs: bool,
    force: bool,
) -> None:
    """
    Konvertiert eine einzelne PDF blockweise nach Markdown und führt die
    Blöcke zu einer Gesamt-Markdown-Datei zusammen. Bereits vorhandene
    Block-Markdown-Dateien werden wiederverwendet (Resume), außer force=True.
    """
    if not pdf_path.exists():
        raise FileNotFoundError(f"PDF nicht gefunden: {pdf_path}")

    pdf_output_dir = output_dir / pdf_path.stem
    chunk_md_dir = pdf_output_dir / "chunks_md"
    chunk_md_dir.mkdir(parents=True, exist_ok=True)

    print(f"Starte Verarbeitung: {pdf_path}")
    print(f"Ausgabeordner: {pdf_output_dir.resolve()}")
    print(f"Blockgröße: {chunk_size} Seiten")

    chunks = split_pdf_into_chunks(pdf_path, pdf_output_dir, chunk_size)
    print(f"PDF in {len(chunks)} Blöcke aufgeteilt.")

    chunk_records = []  # (start_page, end_page, chunk_md_path, roh-markdown, bildpositionen)
    failed_chunks = []

    for idx, (start_page, end_page, chunk_pdf_path) in enumerate(chunks, start=1):
        chunk_md_path = chunk_md_dir / f"{pdf_path.stem}_pages_{start_page:04d}_{end_page:04d}.md"

        if not force and chunk_md_path.exists():
            print(f"[{idx}/{len(chunks)}] Seiten {start_page}-{end_page}: bereits vorhanden, überspringe.")
            raw_md = chunk_md_path.read_text(encoding="utf-8")
            chunk_records.append((start_page, end_page, chunk_md_path, raw_md, _load_image_positions(chunk_md_path)))
            continue

        print(f"[{idx}/{len(chunks)}] Verarbeite Seiten {start_page}-{end_page}: {chunk_pdf_path.name}")

        try:
            chunk_md, image_positions = convert_chunk_pdf_to_markdown(converter, chunk_pdf_path, chunk_md_path)
            chunk_records.append((start_page, end_page, chunk_md_path, chunk_md, image_positions))

        except Exception as e:
            failed_chunks.append((start_page, end_page, str(e)))
            print(f"FEHLER bei Seiten {start_page}-{end_page}: {e}")

    # Über alle Blöcke hinweg wiederkehrende Kopf-/Fußzeilen-Elemente (Logo,
    # Kursname, Semesterangabe) erkennen und aus jedem Block entfernen.
    # Seitenzahlen bleiben erhalten, da sie sich pro Seite unterscheiden.
    boilerplate_positions, boilerplate_lines = find_boilerplate(
        [(raw_md, positions) for *_, raw_md, positions in chunk_records]
    )
    if boilerplate_positions or boilerplate_lines:
        print(
            f"Entferne wiederkehrende Kopf-/Fußzeilen-Elemente: "
            f"{len(boilerplate_positions)} Bildposition(en), {len(boilerplate_lines)} Textzeile(n)."
        )

    merged_parts = []
    for start_page, end_page, chunk_md_path, raw_md, image_positions in chunk_records:
        clean_md = sanitize_markdown(
            strip_boilerplate(raw_md, image_positions, boilerplate_positions, boilerplate_lines)
        )
        chunk_md_path.write_text(clean_md, encoding="utf-8")
        merged_parts.append(wrap_block(clean_md, start_page, end_page))

    # Gesamtdokument schreiben (im selben Ordner wie die Block-MDs, damit die
    # relativen Bildpfade aus den Blöcken auch hier noch stimmen)
    merged_md_path = chunk_md_dir / f"{pdf_path.stem}.merged.md"

    header = [
        f"# {pdf_path.stem}",
        "",
        f"Quelle: `{pdf_path}`",
        f"Blockgröße: {chunk_size} Seiten",
        "",
    ]

    if failed_chunks:
        header.append("## Nicht erfolgreich verarbeitete Blöcke")
        header.append("")
        for start_page, end_page, err in failed_chunks:
            header.append(f"- Seiten {start_page}-{end_page}: `{err}`")
        header.append("")

    merged_content = "\n".join(header) + "\n".join(merged_parts)
    merged_content = sanitize_markdown(merged_content)
    merged_md_path.write_text(merged_content, encoding="utf-8")

    # Fehlerprotokoll separat
    if failed_chunks:
        failed_log_path = pdf_output_dir / f"{pdf_path.stem}.failed_chunks.txt"
        with failed_log_path.open("w", encoding="utf-8") as f:
            for start_page, end_page, err in failed_chunks:
                f.write(f"Seiten {start_page}-{end_page}: {err}\n")

    # Optional: Block-PDFs löschen
    if not keep_chunk_pdfs:
        for _, _, chunk_pdf_path in chunks:
            try:
                chunk_pdf_path.unlink(missing_ok=True)
            except Exception:
                pass

    print("Fertig.")
    print(f"Zusammengeführte Markdown-Datei: {merged_md_path.resolve()}")
    if failed_chunks:
        print(f"Es gab {len(failed_chunks)} fehlgeschlagene Blöcke. Siehe Fehlerprotokoll im Ausgabeordner.")
    print()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Konvertiert Studienbrief-PDFs blockweise mit Docling nach Markdown."
    )
    parser.add_argument(
        "input",
        type=Path,
        help="PDF-Datei oder Ordner mit PDF-Dateien (nicht rekursiv)",
    )
    parser.add_argument(
        "-o", "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help=f"Ausgabeordner (Standard: {DEFAULT_OUTPUT_DIR})",
    )
    parser.add_argument(
        "-c", "--chunk-size",
        type=int,
        default=DEFAULT_CHUNK_SIZE,
        help=f"Seiten pro Block (Standard: {DEFAULT_CHUNK_SIZE})",
    )
    parser.add_argument(
        "--delete-chunk-pdfs",
        action="store_true",
        help="Temporäre Block-PDFs nach der Konvertierung löschen (Standard: behalten)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Bereits vorhandene Block-Markdown-Dateien erneut konvertieren, statt sie wiederzuverwenden",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()

    if not args.input.exists():
        raise FileNotFoundError(f"Eingabepfad nicht gefunden: {args.input}")

    pdf_paths = collect_pdf_paths(args.input)
    if not pdf_paths:
        raise FileNotFoundError(f"Keine PDF-Dateien gefunden in: {args.input}")

    converter = build_docling_converter()

    for pdf_path in pdf_paths:
        convert_pdf(
            pdf_path=pdf_path,
            converter=converter,
            output_dir=args.output_dir,
            chunk_size=args.chunk_size,
            keep_chunk_pdfs=not args.delete_chunk_pdfs,
            force=args.force,
        )


if __name__ == "__main__":
    main()
