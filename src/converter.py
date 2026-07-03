import functools
import json
import re
from pathlib import Path

import docling_core.transforms.serializer.markdown as _md_serializer
import docling_core.types.doc.document as _doc_module
from pypdf import PdfReader
from tabulate import tabulate as _tabulate

from docling.datamodel.base_models import InputFormat
from docling.datamodel.pipeline_options import PdfPipelineOptions
from docling.document_converter import DocumentConverter, PdfFormatOption
from docling_core.types.doc.base import ImageRefMode

from markdown_utils import sanitize_markdown

POSITION_BUCKET_SIZE = 0.02  # Rasterung der auf die Seitengröße normierten Bildposition (2 % Toleranz)
LOGO_MAX_RELATIVE_SIZE = 0.2  # nur kleine Bilder (Icons/Logos) kommen als Kopf-/Fußzeile in Frage

# Sentinel, den Docling an echten Seitenumbrüchen einfügt (siehe
# _mark_page_numbers) - ein Steuerzeichen, das in echtem PDF-Text nicht vorkommt.
PAGE_BREAK_SENTINEL = "\x00STUDIENBRIEF2MD_PAGE_BREAK\x00"
BARE_NUMBER_LINE_RE = re.compile(r"^\d+$")

MAX_FRAGMENT_GAP = 1.0  # Punkte - fast lückenlos aneinanderstoßende Textfragmente gelten als getrenntes Wort

WORD_RE = re.compile(r"[A-Za-zÀ-ÖØ-öø-ÿ0-9]+")
MIN_RAW_WORDS = 5  # Seiten mit weniger Text (z. B. reine Bildseiten) werden nicht geprüft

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


def _same_line_adjacent(a, b) -> bool:
    """
    Prüft, ob zwei Text-Elemente auf derselben Seite in derselben Zeile liegen
    und ihre Bounding-Boxen praktisch lückenlos aneinanderstoßen - ein starkes
    Indiz dafür, dass Docling ein einzelnes Wort/Satzfragment fälschlich in
    zwei Elemente aufgeteilt hat (z. B. "Waren" / "rohertrag" statt
    "Warenrohertrag").
    """
    prov_a, prov_b = a.prov[0], b.prov[0]
    if prov_a.page_no != prov_b.page_no:
        return False
    box_a, box_b = prov_a.bbox, prov_b.bbox
    vertical_overlap = min(box_a.t, box_b.t) - max(box_a.b, box_b.b)
    if vertical_overlap <= 0:
        return False
    gap = box_b.l - box_a.r
    return -MAX_FRAGMENT_GAP <= gap <= MAX_FRAGMENT_GAP


def _merge_split_text_fragments(document) -> None:
    """
    Führt Text-Elemente zusammen, die Docling durch eine ungewöhnliche Lücke
    zwischen zwei Textläufen im PDF fälschlich getrennt hat (siehe
    _same_line_adjacent). Wird vor dem Markdown-Export aufgerufen, damit die
    zusammengeführten Elemente als ein durchgehender Text/Listenpunkt
    serialisiert werden statt als zwei separate Blöcke.
    """
    items = [item for item, _ in document.iterate_items() if hasattr(item, "text") and getattr(item, "prov", None)]

    to_delete = []
    target = None
    for item in items:
        if target is not None and _same_line_adjacent(target, item):
            target.text += item.text
            to_delete.append(item)
            continue
        target = item

    if to_delete:
        document.delete_items(node_items=to_delete)


def _mark_page_numbers(pages: list[str], start_page: int) -> str:
    """
    Ersetzt Docligs Seitenumbruch-Platzhalter durch `<!-- Seite N -->` mit der
    tatsächlichen PDF-Seitenzahl (aus unserer eigenen Block-Aufteilung, nicht
    aus der auf der Seite gedruckten Fußzeilen-Nummer - die kann bei Docling
    unvollständig erkannt werden oder mit anderen freistehenden Zahlen im Text
    verwechselt werden, z. B. Beträgen in Buchungssätzen). Eine gedruckte
    Seitenzahl, die als eigene Zeile exakt mit der echten Seitenzahl
    übereinstimmt, wird entfernt, da sie durch den Marker redundant wird.
    """
    marked_pages = []
    for offset, page_text in enumerate(pages):
        page_no = start_page + offset
        lines = [
            line
            for line in page_text.split("\n")
            if not (BARE_NUMBER_LINE_RE.match(line.strip()) and int(line.strip()) == page_no)
        ]
        marked_pages.append(f"<!-- Seite {page_no} -->\n" + "\n".join(lines))
    return "\n".join(marked_pages)


def _token_blob(text: str) -> str:
    """Alle alphanumerischen Tokens klein geschrieben, ohne Trenner aneinandergereiht."""
    return "".join(WORD_RE.findall(text)).lower()


DIGIT_PREFIX_RE = re.compile(r"^\d+[a-zà-öø-ÿ]+$")


def _candidate_words(text: str) -> list[str]:
    """
    Wortliste (klein geschrieben, mindestens 4 Zeichen) - kurze Tokens wie
    Seitenzahlen oder einzelne Beträge sind zu unspezifisch für einen
    verlässlichen Abgleich und werden ignoriert. Tokens wie "121mba" (Ziffern
    direkt gefolgt von Buchstaben) werden ebenfalls verworfen: pypdf reiht die
    gedruckte Seitenzahl gelegentlich ohne Leerzeichen an das nächste Wort an
    (z. B. "121MBA" statt "121 MBA") - das sähe pro Seite wie ein jeweils
    anderes "fehlendes" Wort aus, ist aber dieselbe bekannte Seitenzahl-Lücke.
    """
    return [
        w.lower()
        for w in WORD_RE.findall(text)
        if len(w) >= 4 and not DIGIT_PREFIX_RE.match(w.lower())
    ]


def page_missing_words(chunk_pdf_path: Path, pages: list[tuple[int, str]]) -> list[tuple[int, list[str], int]]:
    """
    Liefert je Seite die Wörter, die im PDF-Rohtext (pypdf) vorkommen, aber im
    übergebenen (bereits bereinigten - Kopf-/Fußzeile o. Ä. entfernt) Text
    nicht als Teilstring auffindbar sind, sowie die Gesamtzahl geprüfter
    Wörter dieser Seite. `pages` sollte der bereinigte Text sein, sonst würden
    absichtlich entfernte, aber harmlose Wiederholungen wie "WS 2025/26" als
    fehlend gezählt. Der Abgleich prüft pro Wort, ob es als Teilstring im
    (leerzeichenfrei aneinandergereihten) Text vorkommt - pypdf reiht
    benachbarte Textläufe manchmal ohne Leerzeichen aneinander (z. B. "121MBA"
    statt "121 MBA"), ein reiner Mengenvergleich einzelner Wörter würde solche
    Fälle fälschlich als fehlend werten. Noch ohne Schwellwert-Filterung
    (siehe audit_page_text_coverage) und ohne Filterung systematisch
    wiederkehrender Lücken - das erfordert den Überblick über alle Seiten des
    Dokuments.
    """
    reader = PdfReader(str(chunk_pdf_path))
    result = []
    for (page_no, page_text), pdf_page in zip(pages, reader.pages):
        raw_words = _candidate_words(pdf_page.extract_text() or "")
        if len(raw_words) < MIN_RAW_WORDS:
            continue
        text_blob = _token_blob(page_text)
        missing = sorted({w for w in raw_words if w not in text_blob})
        if missing:
            result.append((page_no, missing, len(set(raw_words))))
    return result


def audit_page_text_coverage(
    pages_missing_words: list[tuple[int, list[str], int]], boilerplate_lines: set[str] = frozenset()
) -> list[tuple[int, list[str]]]:
    """
    Filtert aus den pro Seite roh ermittelten fehlenden Wörtern (siehe
    page_missing_words) diejenigen Wörter heraus, die Teil einer bereits als
    Kopf-/Fußzeile identifizierten, wiederkehrenden Textzeile sind (siehe
    boilerplate.find_boilerplate) - auch wenn Docling diese Zeile auf
    einzelnen Seiten gar nicht erst erfasst hat und die Boilerplate-Erkennung
    sie dort folglich nicht entfernen konnte. Das deckt die systematische
    Docling-Lücke ab (z. B. eine Kopf-/Fußzeile, die auf manchen Seiten gar
    nicht als Text erfasst wird - kein OCR-Fallback), ohne echte, nur
    zufällig wiederkehrende Einzelfunde zu verschlucken: Ein wiederkehrendes
    Label wie "Übung" (auf vielen Seiten, aber nie als identische Zeile mit
    identischer Nummer) ist *keine* Kopf-/Fußzeile und bleibt daher jedes Mal
    einzeln als Warnung erhalten - anders als ein reiner Seitenzahl-basierter
    Häufigkeits-Filter, der genau das fälschlich verschluckt hat.
    Ergänzt oder rekonstruiert nichts automatisch, liefert nur Hinweise zur
    manuellen Prüfung.
    """
    # pypdf reiht auch zwei separate, benachbarte Boilerplate-Zeilen (z. B.
    # "...Kostenrechnung" und "WS 2025/26") gelegentlich ohne Leerzeichen
    # aneinander ("KostenrechnungWS"). Damit ein Teilstring-Abgleich das noch
    # erkennt, wird der Blob auch aus allen paarweisen Zeilen-Kombinationen
    # (in beiden Reihenfolgen) gebildet, nicht nur aus den Einzelzeilen.
    lines = list(boilerplate_lines)
    pairs = [a + b for a in lines for b in lines if a != b]
    boilerplate_blob = _token_blob(" ".join(lines + pairs))

    warnings = []
    for page_no, missing, _total_words in pages_missing_words:
        remaining = [w for w in missing if w not in boilerplate_blob]
        if remaining:
            warnings.append((page_no, remaining))
    return warnings


def convert_chunk_pdf_to_markdown(
    converter: DocumentConverter, chunk_pdf_path: Path, chunk_md_path: Path, start_page: int
) -> tuple[str, list]:
    """
    Konvertiert eine einzelne Block-PDF mit Docling nach Markdown.
    Bilder werden neben der Markdown-Datei in `<chunk_md_stem>_artifacts/`
    abgelegt und relativ dazu referenziert. Die Seitenposition jedes Bildes
    wird zusätzlich in einer JSON-Datei gespeichert (Grundlage für die
    Kopf-/Fußzeilen-Erkennung, auch bei wiederverwendeten Blöcken/Resume).
    Jede Seite bekommt einen `<!-- Seite N -->`-Marker mit der echten
    PDF-Seitenzahl (siehe _mark_page_numbers). Fälschlich in zwei Elemente
    getrennte Wörter/Fragmente werden vorher zusammengeführt (siehe
    _merge_split_text_fragments).
    """
    result = converter.convert(str(chunk_pdf_path))
    document = result.document

    _merge_split_text_fragments(document)
    image_positions = _image_positions(document)

    artifacts_dir = Path(f"{chunk_md_path.stem}_artifacts")
    document.save_as_markdown(
        chunk_md_path,
        artifacts_dir=artifacts_dir,
        image_mode=ImageRefMode.REFERENCED,
        page_break_placeholder=PAGE_BREAK_SENTINEL,
    )

    docling_pages = chunk_md_path.read_text(encoding="utf-8").split(PAGE_BREAK_SENTINEL)
    md = sanitize_markdown(_mark_page_numbers(docling_pages, start_page))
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
