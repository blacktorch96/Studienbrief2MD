from markdown_utils import IMAGE_LINE_RE

BOILERPLATE_MIN_CHUNK_RATIO = 0.4  # ab diesem Anteil unterschiedlicher Blöcke gilt ein Bild/eine Textzeile als Kopf-/Fußzeile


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
    """
    Entfernt zuvor per find_boilerplate() erkannte Kopf-/Fußzeilen-Zeilen.
    Die Positionsliste ist über die Reihenfolge 1:1 den Bildzeilen des *rohen*
    Block-Markdowns zugeordnet. Stimmen die Anzahlen nicht überein (z. B. ein
    Block-Markdown aus einem älteren Lauf, das bereits bereinigt auf der
    Platte lag), wäre jede Index-Zuordnung verschoben - dann werden lieber
    gar keine Bilder entfernt als die falschen (Inhaltsbilder). Textzeilen
    sind davon unabhängig und werden immer gefiltert.
    """
    lines = md.splitlines()
    num_image_lines = sum(1 for line in lines if IMAGE_LINE_RE.match(line.strip()))
    strip_images = num_image_lines == len(image_positions)

    kept_lines = []
    image_idx = 0
    for line in lines:
        stripped = line.strip()
        if IMAGE_LINE_RE.match(stripped):
            position = image_positions[image_idx] if strip_images else None
            image_idx += 1
            if position is not None and position in boilerplate_positions:
                continue
        elif stripped in boilerplate_lines:
            continue
        kept_lines.append(line)
    return "\n".join(kept_lines)
