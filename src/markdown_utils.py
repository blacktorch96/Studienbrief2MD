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
# zeichen). Der Private-Use-Bereich (U+E000-U+F8FF) kann komplett behandelt
# werden, da dort nie echter Fließtext steht. Die Grenzen werden bewusst über
# chr() statt als literales Zeichen im Quelltext eingebunden, da Zeichen aus
# diesem Bereich in den meisten Schriftarten unsichtbar sind (siehe auch die
# Escape-Sequenz unten) und im Editor sonst nicht erkennbar wären.
BULLET_GLYPHS = "oO*•◦▪▫‣·"
# Manche Symbole aus Wingdings/Symbol-Schriftarten haben eine erkennbare
# Bedeutung (z. B. ein Pfeil oder Plus-Minus), die mitten im Satz oder in
# einer Tabellenzelle steht - anders als reine Aufzaehlungszeichen sollen
# diese nicht ersatzlos geloescht, sondern durch das entsprechende echte
# Unicode-Zeichen ersetzt werden. Nur die konkret in echten Dokumenten
# beobachteten Codepoints sind hier hinterlegt (nicht abschliessend -
# weitere koennen bei Bedarf ergaenzt werden).
KNOWN_SYMBOL_REPLACEMENTS = {
    chr(0xF0E0): "→",  # Wingdings-Pfeil nach rechts -> "→"
    chr(0xF0B1): "±",  # Symbol-Schriftart Plus-Minus -> "±"
}


def replace_known_symbol_glyphs(md: str) -> str:
    """
    Ersetzt konkret bekannte Symbolschriftart-Zeichen (siehe
    KNOWN_SYMBOL_REPLACEMENTS) ueberall im Text - auch mitten im Satz oder
    in Tabellenzellen - durch ihr echtes Unicode-Aequivalent. Laeuft vor
    der generischen Aufzaehlungszeichen-Bereinigung, damit diese bekannten
    Symbole nicht als Listenartefakt geloescht werden.
    """
    for glyph, replacement in KNOWN_SYMBOL_REPLACEMENTS.items():
        md = md.replace(glyph, replacement)
    return md


_PUA_RANGE = chr(0xE000) + "-" + chr(0xF8FF)
GLYPH_CLASS = rf"(?:[{re.escape(BULLET_GLYPHS)}]|[{_PUA_RANGE}])"
# Fall 1: Docling lässt das Glyph hinter seinem eigenen "-" als reinen Text
# stehen, statt es zu erkennen und zu entfernen. Erfordert zwingend Leerraum
# direkt danach, damit "- o)" (ein gebuchstabter Unterpunkt mit dem
# Buchstaben "o", siehe LETTERED_ITEM_RE) nicht versehentlich getroffen wird.
BULLET_ARTIFACT_RE = re.compile(rf"^(\s*)-[ \t]+(?:{GLYPH_CLASS}[ \t]+)?", re.MULTILINE)
# Fall 2/3: Docling erkennt den Listenpunkt manchmal gar nicht als Liste,
# sondern hält das Glyph für eine eigene Überschrift ("## <Glyph>", ggf. ganz
# ohne Titeltext) oder lässt es als Präfix vor einem gewöhnlichen Absatz
# stehen (siehe clean_stray_glyphs). Steht das Glyph ganz am Zeilenende,
# folgt kein Leerraum mehr - daher zusätzlich "$" als Terminator zugelassen.
HEADING_LINE_RE = re.compile(r"^(#{1,6})[ \t]+(.*)$")
BARE_GLYPH_PREFIX_RE = re.compile(rf"^(\s*){GLYPH_CLASS}(?:[ \t]+|$)")
# Fall 4: dasselbe Artefakt hinter einem nummerierten Listenpunkt
# ("2. <Glyph> Text") statt hinter "-".
NUMBERED_GLYPH_RE = re.compile(rf"^(\s*\d+[.)][ \t]+){GLYPH_CLASS}(?:[ \t]+|$)", re.MULTILINE)


def clean_stray_glyphs(md: str) -> str:
    """
    Ergänzt BULLET_ARTIFACT_RE um zwei weitere Fälle, in denen Docling ein
    Aufzählungszeichen aus dem Quell-PDF (siehe dort) nicht als Listenpunkt
    erkennt:
    - als eigene Überschrift ("## <Glyph> Titel" oder auch ganz ohne
      Titeltext, nur "## <Glyph>") - das Glyph wird aus dem Titel entfernt;
      bleibt danach kein Titeltext übrig, wird die Überschrift komplett
      verworfen, da eine Überschrift ohne Titel nie beabsichtigt ist
    - als Präfix vor einem gewöhnlichen Absatz ("<Glyph> Text") - das Glyph
      wird entfernt, der Text bleibt als normaler Absatz erhalten
    - als Präfix hinter einem nummerierten Listenpunkt ("2. <Glyph> Text")
      - das Glyph wird entfernt, die Nummerierung bleibt erhalten
    """
    md = NUMBERED_GLYPH_RE.sub(r"\1", md)
    lines = md.split("\n")
    out = []
    for line in lines:
        heading_match = HEADING_LINE_RE.match(line)
        if heading_match:
            hashes, title = heading_match.groups()
            title = BARE_GLYPH_PREFIX_RE.sub(r"\1", title)
            if title.strip():
                out.append(f"{hashes} {title}")
            continue
        out.append(BARE_GLYPH_PREFIX_RE.sub(r"\1", line))
    return "\n".join(out)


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
    - Aufzählungszeichen, die Docling gar nicht als Liste erkannt hat,
      sondern als eigene (ggf. leere) Überschrift, als Präfix vor einem
      gewöhnlichen Absatz oder hinter einer Nummerierung stehen lässt
      (siehe clean_stray_glyphs)
    - bekannte Symbolschriftart-Zeichen mit erkennbarer Bedeutung (Pfeil,
      Plus-Minus, ...) werden durch ihr echtes Unicode-Zeichen ersetzt statt
      geloescht, auch mitten im Satz (siehe replace_known_symbol_glyphs)
    - Buchstaben-Unterpunkte ("- a)", "- b)", ...), die direkt auf einen
      nummerierten Punkt folgen, werden als dessen Unterliste eingerückt
    - Tag-artiges "<" (rohe HTML-/Code-Beispiele) zu "&lt;" (siehe
      escape_raw_html)
    """
    md = md.replace("\r\n", "\n").replace("\r", "\n")
    md = re.sub(r"[ \t]+$", "", md, flags=re.MULTILINE)
    md = escape_raw_html(md)
    md = replace_known_symbol_glyphs(md)
    md = collapse_table_row_gaps(md)
    md = clean_stray_glyphs(md)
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
