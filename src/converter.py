import functools
import json
import re
import shutil
from pathlib import Path

import docling_core.transforms.serializer.markdown as _md_serializer
import docling_core.types.doc.document as _doc_module
import pdfplumber
from pypdf import PdfReader
from tabulate import tabulate as _tabulate

from docling.datamodel.base_models import InputFormat
from docling.datamodel.pipeline_options import PdfPipelineOptions, TesseractCliOcrOptions
from docling.document_converter import DocumentConverter, PdfFormatOption
from docling_core.types.doc.base import CoordOrigin, ImageRefMode
from docling_core.types.doc.document import ContentLayer

from markdown_utils import PAGE_MARKER_RE, sanitize_markdown
from vector_regions import find_regions, save_crops

POSITION_BUCKET_SIZE = 0.02  # Rasterung der auf die Seitengröße normierten Bildposition (2 % Toleranz)
LOGO_MAX_RELATIVE_SIZE = 0.2  # nur kleine Bilder (Icons/Logos) kommen als Kopf-/Fußzeile in Frage

# Sentinel, den Docling an echten Seitenumbrüchen einfügt (siehe
# _mark_page_numbers) - ein Steuerzeichen, das in echtem PDF-Text nicht vorkommt.
PAGE_BREAK_SENTINEL = "\x00STUDIENBRIEF2MD_PAGE_BREAK\x00"
BARE_NUMBER_LINE_RE = re.compile(r"^\d+$")

MAX_FRAGMENT_GAP = 1.0  # Punkte - fast lückenlos aneinanderstoßende Textfragmente gelten als getrenntes Wort

# Nur Text ganz oben/unten auf der Seite gilt als plausible Kopf-/Fußzeile -
# alles, was Docling weiter innen liegend trotzdem als Furniture einstuft,
# wird als Fehlklassifikation behandelt (siehe _restore_stray_furniture).
# Gemessen am Referenzdokument: echte Fußzeile bei ~2,4 % der Seitenhöhe,
# tiefstes fälschlich als Fußzeile eingestuftes Inhalts-Label (Oberkante) bei
# ~7 % - daher 5 % als Trennlinie. Der Seitenkopf liegt bei ~96,5 %, oben
# reicht also ein großzügigeres Band.
FOOTER_BAND = 0.05
HEADER_BAND = 0.1

WORD_RE = re.compile(r"[A-Za-zÀ-ÖØ-öø-ÿ0-9]+")
MIN_RAW_WORDS = 5  # Seiten mit weniger Text (z. B. reine Bildseiten) werden nicht geprüft
PICTURE_BOX_MARGIN = 5.0  # Punkte Toleranz beim Test, ob ein Wort innerhalb einer Bild-Region liegt

# Docling rendert Tabellen intern über tabulate(), das Zellinhalte standardmäßig
# als Zahl parst. Dabei wird z. B. "200.000" (deutsche Tausendertrennung) als
# Float 200.0 gelesen und zu "200" verkürzt. tabulate() bietet dafür zwar
# disable_numparse=True, Docling ruft es aber ohne dieses Flag auf - daher wird
# hier fest auf "nicht parsen" umgestellt, da unsere Tabellen ohnehin bereits
# fertig formatierten Text enthalten.
_tabulate_no_numparse = functools.partial(_tabulate, disable_numparse=True)
_md_serializer.tabulate = _tabulate_no_numparse
_doc_module.tabulate = _tabulate_no_numparse


SCAN_MIN_CHARS_PER_PAGE = 40  # darunter im Durchschnitt: Seiten ohne (brauchbaren) Textlayer = vermutlich Scan


def pdf_chars_per_page(pdf_path: Path) -> float:
    """Durchschnittliche Zahl auswählbarer Textzeichen pro Seite (ohne Leerraum); 0 bei leerer/unlesbarer PDF."""
    try:
        reader = PdfReader(str(pdf_path))
        counts = [len(re.sub(r"\s+", "", page.extract_text() or "")) for page in reader.pages]
    except Exception:
        return 0.0
    return sum(counts) / len(counts) if counts else 0.0


def looks_scanned(pdf_path: Path) -> bool:
    """Hat die (Block-)PDF kaum auswählbaren Text, ist sie vermutlich ein Scan und braucht OCR."""
    return pdf_chars_per_page(pdf_path) < SCAN_MIN_CHARS_PER_PAGE


def build_docling_converter(ocr: bool = False) -> DocumentConverter:
    """
    Docling-Konfiguration:
    - OCR aus (Studienbriefe enthalten eingebetteten Text); mit ocr=True für Scans
      (Vollseiten-OCR, siehe looks_scanned)
    - Bilder/Grafiken werden gerendert und als Dateien referenziert
    - Formeln werden erkannt und als LaTeX ausgegeben
    """
    pipeline_options = PdfPipelineOptions()
    pipeline_options.do_ocr = ocr
    if ocr:
        if shutil.which("tesseract"):
            # Tesseract erkennt Deutsch mit Leerzeichen deutlich besser als die Standard-Engine (RapidOCR)
            pipeline_options.ocr_options = TesseractCliOcrOptions(lang=["deu", "eng"], force_full_page_ocr=True)
        else:
            pipeline_options.ocr_options.force_full_page_ocr = True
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


@functools.cache
def get_ocr_converter() -> DocumentConverter:
    """Docling-Konverter mit OCR; wird erst beim ersten Scan gebaut (lädt dann die OCR-Modelle)."""
    return build_docling_converter(ocr=True)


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


def _picture_boxes(document) -> dict[int, list[list[float]]]:
    """
    Liefert je Seite (blocklokale Seitennummer, 1-basiert) die vollständigen
    Bounding-Boxen aller Bilder als [l, t, r, b] in PDF-Punkten mit Ursprung
    unten links - Grundlage für den positionsbasierten Test, ob ein laut
    Seiten-Audit fehlendes Wort innerhalb einer Bild-Region liegt und damit
    im gerenderten Bild noch sichtbar ist (siehe page_missing_words). Anders
    als _image_positions ohne Größenfilter und ohne Rasterung, da hier auch
    (gerade) große Diagramme relevant sind und die Boxen mit
    pypdf-Textkoordinaten verglichen werden.
    """
    boxes: dict[int, list[list[float]]] = {}
    for picture in document.pictures:
        if not picture.prov:
            continue
        prov = picture.prov[0]
        bbox = prov.bbox
        page = document.pages.get(prov.page_no)
        if bbox.coord_origin == CoordOrigin.TOPLEFT and page and page.size and page.size.height:
            bbox = bbox.to_bottom_left_origin(page.size.height)
        boxes.setdefault(prov.page_no, []).append([bbox.l, bbox.t, bbox.r, bbox.b])
    return boxes


def _point_in_any_box(x: float, y: float, boxes: list[list[float]], margin: float = PICTURE_BOX_MARGIN) -> bool:
    """Liegt der Punkt (in PDF-Punkten, Ursprung unten links) in einer der Boxen [l, t, r, b]?"""
    return any(l - margin <= x <= r + margin and b - margin <= y <= t + margin for l, t, r, b in boxes)


def _word_positions(plumber_page) -> dict[str, list[tuple[float, float]]]:
    """
    Mittelpunkt-Koordinaten (PDF-Punkte, Ursprung unten links) je Wort einer
    Seite, ermittelt über pdfplumber. pypdf wäre hier naheliegender (wird für
    den Fehlend-Abgleich ohnehin benutzt), liefert im visitor_text-Callback
    für Text in bestimmten Grafik-Kontexten aber eine Null-Textmatrix, also
    keine brauchbare Position - pdfplumber (pdfminer-basiert) gibt dagegen
    echte Wort-Bounding-Boxen. Der Mittelpunkt ist für den Ist-im-Bild-Test
    robuster als die linke Grundlinie (ein am Bildrand beginnendes Label
    kippt nicht wegen 1-2 Punkten Überstand aus der Box).
    """
    positions: dict[str, list[tuple[float, float]]] = {}
    height = plumber_page.height
    for word in plumber_page.extract_words():
        x = (word["x0"] + word["x1"]) / 2
        y = height - (word["top"] + word["bottom"]) / 2
        for token in _candidate_words(word["text"]):
            positions.setdefault(token, []).append((x, y))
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


def _restore_stray_furniture(document) -> None:
    """
    Hebt Text-Elemente, die Docling fälschlich als Kopf-/Fußzeile (Furniture)
    eingestuft hat, zurück in den Body, damit sie im Markdown-Export erscheinen
    (der Export gibt nur den Body-Layer aus). Docling klassifiziert
    gelegentlich echten Inhalt als page_footer, obwohl er weit oberhalb der
    tatsächlichen Fußzeile liegt - bestätigter Fall: das Label "Übung 16"
    neben einem Icon bei ~16 % der Seitenhöhe, während die echte Fußzeile bei
    ~2 % liegt. Entschieden wird rein über die vertikale Position: nur was
    tatsächlich im Kopf- bzw. Fußzeilenband der Seite liegt (HEADER_BAND
    bzw. FOOTER_BAND), bleibt Furniture. Zurückgeholte Elemente
    durchlaufen anschließend die normale Boilerplate-Erkennung, würden also
    bei dokumentweiter Wiederholung trotzdem noch entfernt.
    """
    for item, _level in document.iterate_items(included_content_layers={ContentLayer.FURNITURE}):
        if not hasattr(item, "text") or not getattr(item, "prov", None):
            continue
        prov = item.prov[0]
        page = document.pages.get(prov.page_no)
        if not page or not page.size or not page.size.height:
            continue
        height = page.size.height
        in_footer_band = prov.bbox.t / height <= FOOTER_BAND
        in_header_band = prov.bbox.b / height >= 1 - HEADER_BAND
        if not in_footer_band and not in_header_band:
            item.content_layer = ContentLayer.BODY


IMAGE_MD_LINE_RE = re.compile(r"^!\[[^\]]*\]\(([^)]+)\)$")


def _picture_captions(document) -> list[str]:
    """Bildunterschrift je Bild (Reihenfolge wie beim Markdown-Export) laut Doclings Caption-Verknüpfung, sonst ''."""
    captions = []
    for picture in document.pictures:
        try:
            text = picture.caption_text(document)
        except Exception:
            text = ""
        # Alt-Text darf keine Zeilenumbrüche/eckigen Klammern enthalten
        text = re.sub(r"[\[\]\r\n]+", " ", text or "")
        captions.append(re.sub(r"\s+", " ", text).strip()[:200])
    return captions


def _put_captions_into_alt_text(md: str, captions: list[str]) -> str:
    """Schreibt die Docling-Bildunterschrift in den Alt-Text der Bildzeilen (`![Abbildung 1.2 Titel](pfad)`).
    Der Alt-Text überlebt Zusammenführen/Bereinigen und dient später der Bildbeschreibung als verlässliche
    Zuordnung - robuster als die Textsuche in Nachbarzeilen. Bildzeilen und Reihenfolge bleiben gleich."""
    if not any(captions):
        return md
    out, idx = [], 0
    for line in md.split("\n"):
        m = IMAGE_MD_LINE_RE.match(line.strip())
        if m and not line.startswith(" "):
            caption = captions[idx] if idx < len(captions) else ""
            idx += 1
            if caption:
                line = f"![{caption}]({m.group(1)})"
        out.append(line)
    return "\n".join(out)


def _insert_vector_images(md: str, start_page: int, saved: dict[int, list[Path]], rel_dir: str, positions: list):
    """Fügt die Ausschnitte (siehe vector_regions) als Bildzeilen ans Ende ihrer Seite ein und ergänzt
    die Positionsliste um passende `None`-Einträge, damit sie weiter 1:1 zu den Bildzeilen passt."""
    by_marker = {start_page + page - 1: paths for page, paths in saved.items()}
    positions = list(positions)
    out: list[str] = []
    images_so_far = 0
    current_page: int | None = None

    def flush() -> None:
        nonlocal images_so_far
        for path in by_marker.pop(current_page, []) if current_page is not None else []:
            out.extend(["", f"![Image]({rel_dir}/{path.name})", ""])
            positions.insert(images_so_far, None)
            images_so_far += 1

    for line in md.split("\n"):
        marker = PAGE_MARKER_RE.match(line.strip())
        if marker:
            flush()
            current_page = int(marker.group(1))
        elif IMAGE_MD_LINE_RE.match(line.strip()) and not line.startswith(" "):
            images_so_far += 1
        out.append(line)
    flush()
    return "\n".join(out), positions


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


def page_missing_words(
    chunk_pdf_path: Path,
    pages: list[tuple[int, str]],
    picture_boxes: dict[int, list[list[float]]] | None = None,
) -> list[tuple[int, list[str], list[str], int]]:
    """
    Liefert je Seite die Wörter, die im PDF-Rohtext (pypdf) vorkommen, aber im
    übergebenen (bereits bereinigten - Kopf-/Fußzeile o. Ä. entfernt) Text
    nicht als Teilstring auffindbar sind - getrennt danach, ob das Wort
    innerhalb einer von Docling erkannten Bild-Region liegt (dann ist es im
    gerenderten Bild noch sichtbar, nur nicht als durchsuchbarer Text) oder
    außerhalb (echter Verlust-Kandidat) - sowie die Gesamtzahl geprüfter
    Wörter. Die Wortposition kommt aus pdfplumber (siehe _word_positions);
    ein Wort gilt nur dann als "im Bild", wenn *alle* seine Vorkommen auf der
    Seite in einer Bild-Box liegen (fehlt die Positionsangabe, z. B. weil
    pypdf zwei Läufe zu einem Kunstwort verklebt hat, das pdfplumber so nicht
    kennt, zählt es konservativ als außerhalb). Ohne `picture_boxes` (z. B.
    Resume über eine Sidecar-Datei im alten Format) landen alle Wörter bei
    "außerhalb".

    `pages` sollte der bereinigte Text sein, sonst würden absichtlich
    entfernte, aber harmlose Wiederholungen wie "WS 2025/26" als fehlend
    gezählt. Der Abgleich prüft pro Wort, ob es als Teilstring im
    (leerzeichenfrei aneinandergereihten) Text vorkommt - pypdf reiht
    benachbarte Textläufe manchmal ohne Leerzeichen aneinander (z. B.
    "121MBA" statt "121 MBA"), ein reiner Mengenvergleich einzelner Wörter
    würde solche Fälle fälschlich als fehlend werten. Noch ohne Filterung
    wiederkehrender Lücken - das erfordert den Überblick über alle Seiten
    des Dokuments (siehe audit_page_text_coverage).
    """
    reader = PdfReader(str(chunk_pdf_path))
    result = []
    with pdfplumber.open(chunk_pdf_path) as plumber_pdf:
        for page_idx, ((page_no, page_text), pdf_page, plumber_page) in enumerate(
            zip(pages, reader.pages, plumber_pdf.pages), start=1
        ):
            raw_words = _candidate_words(pdf_page.extract_text() or "")
            if len(raw_words) < MIN_RAW_WORDS:
                continue
            text_blob = _token_blob(page_text)
            missing = sorted({w for w in raw_words if w not in text_blob})
            if not missing:
                continue

            word_positions = _word_positions(plumber_page)
            boxes = (picture_boxes or {}).get(page_idx, [])
            outside, in_image = [], []
            for word in missing:
                positions = word_positions.get(word, [])
                if boxes and positions and all(_point_in_any_box(x, y, boxes) for x, y in positions):
                    in_image.append(word)
                else:
                    outside.append(word)
            result.append((page_no, outside, in_image, len(set(raw_words))))
    return result


RUNNING_TITLE_MIN_PAGES = 3  # ab so vielen Seiten in einem Cluster gilt ein Wort als laufender Abschnittstitel
RUNNING_TITLE_MAX_GAP = 3  # Lücke zwischen zwei Seiten, die noch als "derselbe Cluster" zählt


def _cluster_pages(pages: list[int], max_gap: int = RUNNING_TITLE_MAX_GAP) -> list[list[int]]:
    """Gruppiert eine Seitenliste in Cluster, deren Lücken jeweils höchstens max_gap betragen."""
    pages = sorted(pages)
    clusters: list[list[int]] = []
    for page_no in pages:
        if clusters and page_no - clusters[-1][-1] <= max_gap:
            clusters[-1].append(page_no)
        else:
            clusters.append([page_no])
    return clusters


def audit_page_text_coverage(
    pages_missing_words: list[tuple[int, list[str], list[str], int]], boilerplate_lines: set[str] = frozenset()
) -> tuple[list[tuple[int, list[str]]], list[tuple[str, list[int]]], list[tuple[int, list[str]]]]:
    """
    Filtert aus den pro Seite roh ermittelten fehlenden Wörtern (siehe
    page_missing_words) diejenigen Wörter heraus, die Teil einer bereits als
    Kopf-/Fußzeile identifizierten, wiederkehrenden Textzeile sind (siehe
    boilerplate.find_boilerplate) - auch wenn Docling diese Zeile auf
    einzelnen Seiten gar nicht erst erfasst hat und die Boilerplate-Erkennung
    sie dort folglich nicht entfernen konnte (dokumentweite Kopf-/Fußzeile).

    Wörter, die laut Positionsabgleich innerhalb einer Bild-Region liegen
    (siehe page_missing_words), landen direkt in der niedrig priorisierten
    Kategorie "vermutlich als Bild sichtbar" - der Inhalt ist im gerenderten
    Bild noch zu sehen, nur nicht als durchsuchbarer Text (bestätigter Fall:
    eine Organisationsstruktur-Grafik). Eine Seite kann dadurch sowohl
    Einzelfunde (Wörter außerhalb jeder Bild-Region) als auch
    Im-Bild-Hinweise haben.

    Für die übrigen Wörter gibt es noch ein *lokales* Wiederholungsmuster:
    ein laufender Abschnitts-/Themen-Titel, der nur innerhalb eines
    Themenblocks wiederkehrt (z. B. "Güterverkehr" auf mehreren
    aufeinanderfolgenden Seiten) und deshalb nie die dokumentweite
    Boilerplate-Schwelle erreicht. Solche Wörter werden erkannt, indem für
    jedes fehlende Wort die Seiten geclustert werden, auf denen es fehlt
    (siehe _cluster_pages) - ein Cluster aus RUNNING_TITLE_MIN_PAGES oder
    mehr benachbarten Seiten gilt als laufender Titel und wird zu einer
    einzigen zusammengefassten Notiz verdichtet, statt auf jeder betroffenen
    Seite einzeln aufzutauchen.

    Ein Wort, das nur vereinzelt/nicht geclustert auftaucht (z. B. "Übung" -
    auf vielen Seiten, aber nie als benachbarte Folge, weil jede Seite ein
    eigenständiges Label mit eigener Nummer hat), bleibt auf jeder Seite
    einzeln als Warnung erhalten.

    Liefert (Einzelfunde, laufende Titel, vermutlich in Bild enthalten).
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

    word_pages: dict[str, list[int]] = {}
    per_page: dict[int, list[str]] = {}
    per_page_in_image: dict[int, list[str]] = {}
    for page_no, outside, in_image, _total_words in pages_missing_words:
        in_image = [w for w in in_image if w not in boilerplate_blob]
        if in_image:
            per_page_in_image[page_no] = in_image
        remaining = [w for w in outside if w not in boilerplate_blob]
        if remaining:
            per_page[page_no] = remaining
            for word in remaining:
                word_pages.setdefault(word, []).append(page_no)

    running_titles = []
    clustered_pages: dict[int, set[str]] = {}
    for word, pages in word_pages.items():
        for cluster in _cluster_pages(pages):
            if len(cluster) >= RUNNING_TITLE_MIN_PAGES:
                running_titles.append((word, cluster))
                for page_no in cluster:
                    clustered_pages.setdefault(page_no, set()).add(word)

    warnings = []
    for page_no in sorted(per_page):
        remaining = [w for w in per_page[page_no] if w not in clustered_pages.get(page_no, set())]
        if remaining:
            warnings.append((page_no, remaining))

    likely_in_image = [(page_no, per_page_in_image[page_no]) for page_no in sorted(per_page_in_image)]
    return warnings, sorted(running_titles), likely_in_image


def convert_chunk_pdf_to_markdown(
    converter: DocumentConverter,
    chunk_pdf_path: Path,
    chunk_md_path: Path,
    start_page: int,
    detect_vector: bool = True,
) -> tuple[str, list, dict[int, list[list[float]]]]:
    """
    Konvertiert eine einzelne Block-PDF mit Docling nach Markdown.
    Bilder werden neben der Markdown-Datei in `<chunk_md_stem>_artifacts/`
    abgelegt und relativ dazu referenziert. Die gerasterte Seitenposition
    jedes Bildes (Grundlage für die Kopf-/Fußzeilen-Erkennung) und die
    vollständigen Bild-Boxen je Seite (Grundlage für den Seiten-Audit, siehe
    page_missing_words) werden zusätzlich in einer JSON-Datei gespeichert,
    damit beides auch bei wiederverwendeten Blöcken/Resume vorliegt.
    Jede Seite bekommt einen `<!-- Seite N -->`-Marker mit der echten
    PDF-Seitenzahl (siehe _mark_page_numbers). Fälschlich als Kopf-/Fußzeile
    eingestufter Inhalt wird zurückgeholt (siehe _restore_stray_furniture),
    fälschlich in zwei Elemente getrennte Wörter/Fragmente werden
    zusammengeführt (siehe _merge_split_text_fragments).
    """
    result = converter.convert(str(chunk_pdf_path))
    document = result.document

    _restore_stray_furniture(document)
    _merge_split_text_fragments(document)
    image_positions = _image_positions(document)
    picture_boxes = _picture_boxes(document)

    artifacts_dir = Path(f"{chunk_md_path.stem}_artifacts")
    artifacts_dir_abs = chunk_md_path.parent / artifacts_dir
    document.save_as_markdown(
        chunk_md_path,
        artifacts_dir=artifacts_dir,
        image_mode=ImageRefMode.REFERENCED,
        page_break_placeholder=PAGE_BREAK_SENTINEL,
    )

    docling_pages = chunk_md_path.read_text(encoding="utf-8").split(PAGE_BREAK_SENTINEL)
    md = _mark_page_numbers(docling_pages, start_page)
    md = _put_captions_into_alt_text(md, _picture_captions(document))
    if detect_vector:
        # Sichtbare Inhalte ohne Text und ohne Bild (Vektortabellen, Schrift in Kurven) als Bild retten
        try:
            saved = save_crops(
                chunk_pdf_path, find_regions(chunk_pdf_path, picture_boxes), artifacts_dir_abs, page_offset=start_page - 1
            )
            if saved:
                md, image_positions = _insert_vector_images(md, start_page, saved, artifacts_dir.name, image_positions)
                print(f"  {sum(len(v) for v in saved.values())} Grafikbereich(e) ohne Text auf Seite(n) "
                      f"{', '.join(str(start_page + p - 1) for p in sorted(saved))} als Bild übernommen.")
        except Exception as e:
            print(f"  Warnung: Grafikbereiche konnten nicht geprüft werden ({e})")
    md = sanitize_markdown(md)
    chunk_md_path.write_text(md, encoding="utf-8")

    positions_path = chunk_md_path.with_suffix(".positions.json")
    positions_path.write_text(
        json.dumps({"image_positions": image_positions, "picture_boxes": picture_boxes}), encoding="utf-8"
    )

    return md, image_positions, picture_boxes


def load_chunk_positions(chunk_md_path: Path) -> tuple[list, dict[int, list[list[float]]]]:
    """
    Lädt die Positions-Sidecar-Datei eines Blocks: (gerasterte Bildpositionen,
    Bild-Boxen je Seite). Sidecar-Dateien im alten Format (reine Liste, vor
    Einführung der Bild-Boxen) werden weiterhin gelesen - die Bild-Boxen sind
    dann leer, der Seiten-Audit stuft fehlende Wörter dieser Blöcke also
    konservativ als Einzelfunde statt als "im Bild sichtbar" ein.
    """
    positions_path = chunk_md_path.with_suffix(".positions.json")
    if not positions_path.exists():
        return [], {}
    raw = json.loads(positions_path.read_text(encoding="utf-8"))
    if isinstance(raw, list):
        positions, boxes = raw, {}
    else:
        positions = raw.get("image_positions", [])
        boxes = {int(page_no): box_list for page_no, box_list in raw.get("picture_boxes", {}).items()}
    return [tuple(p) if p is not None else None for p in positions], boxes
