import re

IMAGE_LINE_RE = re.compile(r"^!\[[^\]]*\]\(([^)]+)\)$")
NUMBERED_ITEM_RE = re.compile(r"^\d+[.)]\s+")
LETTERED_ITEM_RE = re.compile(r"^\s*-\s+([a-z])\)\s")
LETTERED_ITEM_INDENT = "    "
PAGE_MARKER_RE = re.compile(r"<!-- Seite (\d+) -->")
RAW_HTML_TAG_RE = re.compile(r"<(?=[A-Za-z/!?])")
COMMENT_LINE_RE = re.compile(r"^\s*<!--.*-->\s*$")
TABLE_ROW_RE = re.compile(r"^\|.*\|$")
TABLE_SEPARATOR_ROW_RE = re.compile(r"^\|[ \t:|-]+\|$")
# Übrig gebliebene Aufzählungszeichen aus dem Quell-PDF (z. B. "o" für einen
# Unterpunkt, "*" für eine Fußnotenmarkierung, oder ein Symbol aus einer
# Symbolschriftart wie Wingdings - solche Schriftarten haben keine echten
# Unicode-Zeichen und landen beim Text-Extrahieren als Codepoint aus dem
# Private-Use-Bereich, z. B. U+F0A7 für das quadratische Wingdings-Aufzählungs-
# zeichen), die Docling hinter seinem eigenen "-" als reinen Text stehen
# lässt, statt sie zu erkennen und zu entfernen. Der Private-Use-Bereich
# (U+E000-U+F8FF) kann komplett behandelt werden, da dort nie echter Fließtext
# steht. Erfordert zwingend Leerraum direkt danach, damit "- o)" (ein
# gebuchstabter Unterpunkt mit dem Buchstaben "o", siehe LETTERED_ITEM_RE)
# nicht versehentlich getroffen wird.
BULLET_GLYPHS = "oO*•◦▪▫‣·"
BULLET_ARTIFACT_RE = re.compile(
    rf"^(\s*)-[ \t]+(?:(?:[{re.escape(BULLET_GLYPHS)}]|[-])[ \t]+)?", re.MULTILINE
)


def escape_raw_html(md: str) -> str:
    """
    Escaped Tag-artige spitze Klammern ("<" direkt gefolgt von Buchstabe, "/",
    "!" oder "?") zu "&lt;". Studienbriefe zu Programmier-Themen enthalten
    Codebeispiele, die Docling als reinen Fließtext exportiert (ohne
    Code-Fences) - rohes HTML wie "<html> <head> ..." oder Platzhalter wie
    "<STDIN>"/"<tab>" würde von Markdown-Renderern sonst als echtes HTML
    interpretiert: Der Text verschwindet aus der Darstellung, und komplette
    HTML-Gerüste mitten im Dokument können das Rendering des gesamten
    Dokuments stören (beobachtet in MarkText: alle Bilder scheiterten mit
    "Load image failed"). Eigenständige Kommentarzeilen (unsere
    Seiten-/Block-Marker, Docling-Platzhalter) bleiben unangetastet.
    Idempotent, da "&lt;" selbst kein "<" mehr enthält.
    """
    return "\n".join(
        line if COMMENT_LINE_RE.match(line) else RAW_HTML_TAG_RE.sub("&lt;", line)
        for line in md.split("\n")
    )


def nest_lettered_sublists(md: str) -> str:
    """
    Docling exportiert gebuchstabte Unterpunkte ("- a) Text", "- b) Text", ...)
    immer als flache Aufzählungspunkte, auch wenn sie eigentlich Unterpunkte
    einer vorangehenden nummerierten Aufgabe ("2) ...") sind. Markdown kennt
    keine Buchstaben-Listensyntax, daher werden solche Läufe stattdessen
    eingerückt, damit sie als verschachtelte Unterliste des nummerierten
    Elternpunkts gerendert werden.

    Nur Buchstabenläufe, die direkt (ggf. durch Leerzeilen getrennt) auf
    einen nummerierten Punkt folgen und lückenlos bei "a)" beginnen, werden
    erkannt - freistehende Buchstabenlisten nach Fließtext (kein
    nummerierter Elternpunkt) bleiben unverändert, u. a. weil im Fließtext
    oft per Buchstabe auf einzelne Punkte verwiesen wird ("wie unter c)").
    """
    lines = md.split("\n")
    n = len(lines)
    i = 0
    while i < n:
        if NUMBERED_ITEM_RE.match(lines[i]):
            j = i + 1
            while j < n and lines[j].strip() == "":
                j += 1
            match = LETTERED_ITEM_RE.match(lines[j]) if j < n else None
            if match and match.group(1) == "a":
                expected = "a"
                k = j
                while k < n:
                    if lines[k].strip() == "":
                        k += 1
                        continue
                    match = LETTERED_ITEM_RE.match(lines[k])
                    if not match or match.group(1) != expected:
                        break
                    lines[k] = LETTERED_ITEM_INDENT + lines[k].lstrip()
                    expected = chr(ord(expected) + 1)
                    k += 1
                i = k
                continue
        i += 1
    return "\n".join(lines)


def collapse_table_row_gaps(md: str) -> str:
    """
    Docling fügt zwischen Tabellenzeilen gelegentlich eine Leerzeile ein (z. B.
    bei ungewöhnlichem Zeilenabstand im Quell-PDF) - sichtbar vor allem daran,
    dass eine reine Trennzeile ("|---|---|") isoliert zwischen zwei Leerzeilen
    steht. Allein stehend ist eine Trennzeile nie eine gültige Tabelle (dafür
    fehlt eine Kopfzeile) und würde als kaputter Absatz mit sichtbaren
    Bindestrichen gerendert; sie gehört erkennbar zur Kopfzeile davor und den
    Datenzeilen danach.

    Entfernt werden deshalb gezielt nur die Leerzeilen unmittelbar vor und
    nach einer so isolierten Trennzeile - nicht jede Leerzeile zwischen
    beliebigen Pipe-Zeilen. Das ist bewusst konservativ: zwei tatsächlich
    unterschiedliche, nur zufällig direkt aufeinanderfolgende Tabellen (eigene
    Kopf- und direkt angehängte Trennzeile je Tabelle) bleiben dadurch
    getrennt, weil ihre Trennzeile nie isoliert zwischen zwei Leerzeilen
    steht.
    """
    lines = md.split("\n")
    n = len(lines)
    drop: set[int] = set()

    for k in range(n):
        if not TABLE_SEPARATOR_ROW_RE.match(lines[k].strip()):
            continue

        before_start = k
        while before_start > 0 and lines[before_start - 1].strip() == "":
            before_start -= 1
        after_end = k + 1
        while after_end < n and lines[after_end].strip() == "":
            after_end += 1

        has_gap_before = before_start < k
        has_gap_after = after_end > k + 1
        has_header_before = before_start > 0 and TABLE_ROW_RE.match(lines[before_start - 1].strip())
        has_data_after = after_end < n and TABLE_ROW_RE.match(lines[after_end].strip())

        if has_gap_before and has_gap_after and has_header_before and has_data_after:
            drop.update(range(before_start, k))
            drop.update(range(k + 1, after_end))

    return "\n".join(line for idx, line in enumerate(lines) if idx not in drop)


def sanitize_markdown(md: str) -> str:
    """
    Leichte Bereinigung:
    - Windows-Zeilenenden normalisieren
    - Leerzeichen am Zeilenende entfernen
    - Leerzeilen zwischen Tabellenzeilen entfernen (siehe unten)
    - übermäßige Leerzeilen reduzieren
    - Backslashes in Bildpfaden (Windows) zu Markdown-tauglichen Slashes
    - "- 1) Text" / "- 1. Text" zu "1) Text" / "1. Text", damit Markdown es als
      echte nummerierte Liste erkennt statt als Aufzählungspunkt mit der
      Nummer als reinem Text
    - übrig gebliebene Aufzählungszeichen ("- o Text", "- * Text", doppelte
      Leerzeichen) hinter Doclings eigenem "-" zu einem einfachen "- "
      vereinheitlichen (siehe BULLET_ARTIFACT_RE)
    - Buchstaben-Unterpunkte ("- a)", "- b)", ...), die direkt auf einen
      nummerierten Punkt folgen, werden als dessen Unterliste eingerückt
    - Tag-artiges "<" (rohe HTML-/Code-Beispiele) zu "&lt;" (siehe
      escape_raw_html)
    """
    md = md.replace("\r\n", "\n").replace("\r", "\n")
    md = re.sub(r"[ \t]+$", "", md, flags=re.MULTILINE)
    md = escape_raw_html(md)
    md = collapse_table_row_gaps(md)
    md = re.sub(r"\n{3,}", "\n\n", md)
    md = re.sub(r"(!\[[^\]]*\]\()([^)]+)(\))", lambda m: m.group(1) + m.group(2).replace("\\", "/") + m.group(3), md)
    md = re.sub(r"^(\s*)-\s+(\d+[.)]\s+)", r"\1\2", md, flags=re.MULTILINE)
    md = BULLET_ARTIFACT_RE.sub(r"\1- ", md)
    md = nest_lettered_sublists(md)
    return md.strip() + "\n"


def prefix_image_paths(md: str, prefix: str) -> str:
    """
    Stellt allen lokalen Bildpfaden ein Präfix voran (z. B. "chunks_md/"),
    damit sie auch aus einem übergeordneten Ordner heraus noch auf die
    Bilddateien zeigen, die relativ zum ursprünglichen Block abgelegt wurden.
    """
    return re.sub(
        r"(!\[[^\]]*\]\()([^)]+)(\))",
        lambda m: m.group(1) + prefix + m.group(2) + m.group(3),
        md,
    )


def used_image_paths(md: str) -> list[str]:
    """Liefert alle im Markdown referenzierten (relativen) Bildpfade."""
    paths = []
    for line in md.splitlines():
        match = IMAGE_LINE_RE.match(line.strip())
        if match:
            paths.append(match.group(1))
    return paths


def split_by_page_marker(md: str) -> list[tuple[int, str]]:
    """Liefert (Seitenzahl, Text) je `<!-- Seite N -->`-Marker im Markdown."""
    matches = list(PAGE_MARKER_RE.finditer(md))
    pages = []
    for idx, match in enumerate(matches):
        start = match.end()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(md)
        pages.append((int(match.group(1)), md[start:end]))
    return pages


def wrap_block(chunk_md: str, start_page: int, end_page: int) -> str:
    return (
        f"\n\n<!-- BLOCK START: Seiten {start_page}-{end_page} -->\n\n"
        f"{chunk_md}\n"
        f"\n<!-- BLOCK ENDE: Seiten {start_page}-{end_page} -->\n"
    )
