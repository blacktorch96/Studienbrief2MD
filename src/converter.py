import functools
import json
from pathlib import Path

import docling_core.transforms.serializer.markdown as _md_serializer
import docling_core.types.doc.document as _doc_module
from tabulate import tabulate as _tabulate

from docling.datamodel.base_models import InputFormat
from docling.datamodel.pipeline_options import PdfPipelineOptions
from docling.document_converter import DocumentConverter, PdfFormatOption
from docling_core.types.doc.base import ImageRefMode

from markdown_utils import sanitize_markdown

POSITION_BUCKET_SIZE = 0.02  # Rasterung der auf die Seitengröße normierten Bildposition (2 % Toleranz)
LOGO_MAX_RELATIVE_SIZE = 0.2  # nur kleine Bilder (Icons/Logos) kommen als Kopf-/Fußzeile in Frage

# Docling rendert Tabellen intern über tabulate(), das Zellinhalte standardmäßig
# als Zahl parst. Dabei wird z. B. "200.000" (deutsche Tausendertrennung) als
# Float 200.0 gelesen und zu "200" verkürzt. tabulate() bietet dafür zwar
# disable_numparse=True, Docling ruft es aber ohne dieses Flag auf - daher wird
# hier fest auf "nicht parsen" umgestellt, da unsere Tabellen ohnehin bereits
# fertig formatierten Text enthalten.
_tabulate_no_numparse = functools.partial(_tabulate, disable_numparse=True)
_md_serializer.tabulate = _tabulate_no_numparse
_doc_module.tabulate = _tabulate_no_numparse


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


def load_image_positions(chunk_md_path: Path) -> list:
    positions_path = chunk_md_path.with_suffix(".positions.json")
    if not positions_path.exists():
        return []
    raw = json.loads(positions_path.read_text(encoding="utf-8"))
    return [tuple(p) if p is not None else None for p in raw]
