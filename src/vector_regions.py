"""Sichtbare Inhalte ohne Text und ohne Bild finden (Vektorgrafiken, in Pfade umgewandelte Schrift).

Docling liest Text aus dem Textlayer und erkennt Bilder (eingebettete Bitmaps bzw. Layout-Regionen).
Tabellen oder Diagramme, die als Vektorzeichnung oder mit in Kurven umgewandelter Schrift in die
PDF eingefügt wurden (typisch: aus Excel/PowerPoint eingefügte Tabellen), landen dadurch weder als
Text noch als Bild im Markdown - die Seite wirkt leer. Dieses Modul rendert die Seite, blendet alles
aus, was Text oder Bild ist, und meldet zusammenhängende Restflächen mit sichtbarem Inhalt. Die
Aufrufer speichern sie als Bild (Bildbeschreibung/OCR kann daraus eine Tabelle machen).
"""

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pdfplumber
import pypdfium2 as pdfium
from scipy import ndimage

DETECT_SCALE = 1.0  # Rendern zur Erkennung: 1 Pixel = 1 PDF-Punkt
CROP_SCALE = 2.0  # Auflösung des gespeicherten Ausschnitts
INK_THRESHOLD = 231  # Pixel mit einem Farbkanal darunter gelten als "Tinte" (fast weißer Hintergrund bleibt unberücksichtigt)
CELL = 12  # Rasterzelle in Punkten
CELL_MIN_INK = 0.2  # Mindestanteil Tinte, damit eine Zelle als Inhalt zählt (dünne Rahmenlinien fallen heraus)
MIN_CELLS = 40  # Mindestgröße einer Fläche (ca. 75 x 75 Punkte)
MIN_FILL = 0.3  # Mindestanteil belegter Zellen im umschließenden Rechteck (sonst Linien/Rahmen)
HEADER_FRACTION = 0.14  # Kopf-/Fußbereich der Seite wird ignoriert (Logos, Trennlinien)
FOOTER_FRACTION = 0.08
TEXT_MARGIN = 2.0  # Puffer um Textwörter und Bilder
REGION_MARGIN = 8.0  # Rand um den gespeicherten Ausschnitt
MAX_WORDS_IN_REGION = 1  # enthält die Fläche mehr Textwörter, ist es dekorative Form um Text und keine Grafik
MAX_REGIONS_PER_PAGE = 3
BITMAP_MIN_EDGE = 30.0  # eingebettete Bitmaps unter dieser Kantenlänge (Punkte) gelten als Zierrat
BITMAP_MAX_ASPECT = 12.0  # Streifen/Linien
BITMAP_MERGE_GAP = 6.0  # Bitmaps mit höchstens so viel Abstand gelten als zusammengehörig


@dataclass
class Region:
    page: int  # 1-basiert (blocklokal)
    box: tuple[float, float, float, float]  # l, top, r, bottom in PDF-Punkten, Ursprung oben links


def _mask_box(mask: np.ndarray, l: float, t: float, r: float, b: float, margin: float = TEXT_MARGIN) -> None:
    h, w = mask.shape
    x0, x1 = max(0, int(l - margin)), min(w, int(r + margin) + 1)
    y0, y1 = max(0, int(t - margin)), min(h, int(b + margin) + 1)
    if x1 > x0 and y1 > y0:
        mask[y0:y1, x0:x1] = False


def find_regions(
    pdf_path: Path, picture_boxes: dict[int, list[list[float]]] | None = None
) -> list[Region]:
    """Sucht je Seite Flächen mit sichtbarem Inhalt, der weder Text noch Docling-Bild ist.

    `picture_boxes`: Bild-Boxen je Seite wie von converter._picture_boxes ([l, t, r, b], Ursprung unten links)."""
    regions: list[Region] = []
    pdf = pdfium.PdfDocument(str(pdf_path))
    try:
        with pdfplumber.open(pdf_path) as plumber_pdf:
            for index, plumber_page in enumerate(plumber_pdf.pages):
                page_no = index + 1
                image = pdf[index].render(scale=DETECT_SCALE).to_pil().convert("RGB")
                ink = np.asarray(image).min(axis=2) < INK_THRESHOLD
                height, width = ink.shape

                ink[: int(height * HEADER_FRACTION), :] = False
                ink[int(height * (1 - FOOTER_FRACTION)):, :] = False
                words = plumber_page.extract_words()
                for w in words:
                    _mask_box(ink, w["x0"], w["top"], w["x1"], w["bottom"])
                for l, t, r, b in (picture_boxes or {}).get(page_no, []):
                    # Docling-Boxen: Ursprung unten links -> oben links
                    _mask_box(ink, l, height - t, r, height - b, margin=3 * TEXT_MARGIN)

                found = [tuple(float(v) for v in box) for box in _regions_on_page(ink, words)]
                docling_boxes = [(l, height - t, r, height - b) for l, t, r, b in (picture_boxes or {}).get(page_no, [])]
                for box in _bitmap_regions(plumber_page, words, docling_boxes, found):
                    found.append(box)
                regions.extend(Region(page_no, box) for box in found[:MAX_REGIONS_PER_PAGE + 2])
    finally:
        pdf.close()
    return regions


def _area(box) -> float:
    return max(0.0, box[2] - box[0]) * max(0.0, box[3] - box[1])


def _overlap(a, b) -> float:
    """Fläche der Überschneidung zweier Boxen (l, top, r, bottom)."""
    return _area((max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])))


def _bitmap_regions(plumber_page, words: list[dict], docling_boxes: list, vector_boxes: list) -> list[tuple]:
    """Eingebettete Bitmaps (z. B. als Bild eingefügte Tabelle), die Docling nicht als Bild erkannt hat.
    Helle Bitmaps mit wenig Tinte (graue Linien, schlanke Schrift) fallen durch die Tinten-Erkennung."""
    height = float(plumber_page.height)
    boxes: list[list[float]] = []
    for img in plumber_page.images:
        box = [float(img["x0"]), float(img["top"]), float(img["x1"]), float(img["bottom"])]
        w, h = box[2] - box[0], box[3] - box[1]
        if min(w, h) < BITMAP_MIN_EDGE or max(w, h) / max(min(w, h), 1.0) > BITMAP_MAX_ASPECT:
            continue  # Linien, Trennbalken
        center_y = (box[1] + box[3]) / 2
        if center_y < height * HEADER_FRACTION or center_y > height * (1 - FOOTER_FRACTION):
            continue  # Kopf-/Fußbereich (Logo)
        if any(_overlap(box, d) >= 0.5 * min(_area(box), _area(d)) for d in docling_boxes):
            continue  # Docling kennt das Bild bereits (dessen Box kann kleiner sein als das Bitmap mit Weißrand)
        boxes.append(box)

    # Aneinandergrenzende Bitmaps (Tabelle aus Teilbildern) zusammenfassen
    merged = True
    while merged:
        merged = False
        for i in range(len(boxes)):
            for j in range(i + 1, len(boxes)):
                a, b = boxes[i], boxes[j]
                if a[0] - BITMAP_MERGE_GAP <= b[2] and b[0] - BITMAP_MERGE_GAP <= a[2] and a[1] - BITMAP_MERGE_GAP <= b[3] and b[1] - BITMAP_MERGE_GAP <= a[3]:
                    boxes[i] = [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]
                    del boxes[j]
                    merged = True
                    break
            if merged:
                break

    result = []
    for box in boxes:
        if any(_overlap(box, v) >= 0.3 * _area(box) for v in vector_boxes):
            continue  # liegt schon in einer Vektorfläche (z. B. Hintergrundstreifen einer Tabelle)
        inside = sum(
            1 for w in words if box[0] <= (w["x0"] + w["x1"]) / 2 <= box[2] and box[1] <= (w["top"] + w["bottom"]) / 2 <= box[3]
        )
        if inside > MAX_WORDS_IN_REGION:
            continue
        pad = REGION_MARGIN / 2
        result.append((max(0.0, box[0] - pad), max(0.0, box[1] - pad), min(float(plumber_page.width), box[2] + pad), min(height, box[3] + pad)))
    return result


def _regions_on_page(ink: np.ndarray, words: list[dict]) -> list[tuple[float, float, float, float]]:
    height, width = ink.shape
    rows, cols = height // CELL, width // CELL
    if rows < 2 or cols < 2:
        return []
    trimmed = ink[: rows * CELL, : cols * CELL]
    density = trimmed.reshape(rows, CELL, cols, CELL).mean(axis=(1, 3))
    cells = density >= CELL_MIN_INK
    if not cells.any():
        return []

    # Lücken von einer Zelle überbrücken (weiße Tabellenzeilen, Zeilenabstände)
    bridged = ndimage.binary_dilation(cells, structure=np.ones((3, 3), dtype=bool))
    labels, count = ndimage.label(bridged, structure=np.ones((3, 3), dtype=bool))

    found = []
    for label in range(1, count + 1):
        component = (labels == label) & cells
        n = int(component.sum())
        if n < MIN_CELLS:
            continue
        ys, xs = np.where(component)
        y0, y1, x0, x1 = ys.min(), ys.max() + 1, xs.min(), xs.max() + 1
        if n / ((y1 - y0) * (x1 - x0)) < MIN_FILL:
            continue
        box = (
            max(0.0, x0 * CELL - REGION_MARGIN),
            max(0.0, y0 * CELL - REGION_MARGIN),
            min(float(width), x1 * CELL + REGION_MARGIN),
            min(float(height), y1 * CELL + REGION_MARGIN),
        )
        inside = sum(
            1 for w in words if box[0] <= (w["x0"] + w["x1"]) / 2 <= box[2] and box[1] <= (w["top"] + w["bottom"]) / 2 <= box[3]
        )
        if inside > MAX_WORDS_IN_REGION:
            continue
        found.append((n, box))
    found.sort(reverse=True)
    return [box for _, box in found[:MAX_REGIONS_PER_PAGE]]


def save_crops(
    pdf_path: Path, regions: list[Region], target_dir: Path, page_offset: int = 0
) -> dict[int, list[Path]]:
    """Rendert jede Region als PNG (`vector_p015_1.png`) nach target_dir; Ergebnis je (blocklokaler) Seite.
    `page_offset` macht die Seitenzahl im Dateinamen dokumentweit eindeutig (Blockstart - 1) - sonst
    hießen Ausschnitte verschiedener Blöcke gleich und würden in der Vorschau verwechselt."""
    target_dir.mkdir(parents=True, exist_ok=True)
    saved: dict[int, list[Path]] = {}
    pdf = pdfium.PdfDocument(str(pdf_path))
    try:
        for region in regions:
            page = pdf[region.page - 1]
            n = len(saved.get(region.page, [])) + 1
            image = page.render(scale=CROP_SCALE).to_pil().convert("RGB")
            l, t, r, b = (round(v * CROP_SCALE) for v in region.box)
            out = target_dir / f"vector_p{region.page + page_offset:03d}_{n}.png"
            image.crop((l, t, r, b)).save(out)
            saved.setdefault(region.page, []).append(out)
    finally:
        pdf.close()
    return saved
