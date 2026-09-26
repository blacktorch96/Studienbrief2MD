import re

from markdown_utils import IMAGE_LINE_RE


def apply_redactions(text: str, terms: list[str]) -> str:
    """
    Entfernt jeden der vorgegebenen Begriffe case-insensitiv aus dem Text
    (z. B. Namen, E-Mail-Adressen). Ein angrenzendes Leerzeichen wird nach
    Möglichkeit mitentfernt, damit an der Löschstelle keine doppelten
    Leerzeichen zurückbleiben; verbleibende Fälle werden danach eingesammelt.

    Reine Bildzeilen (`![...](pfad)`) bleiben unangetastet, auch wenn ein
    Begriff zufällig Teil des Bildpfads ist (der vom PDF-Dateinamen abgeleitet
    ist) - sonst würden Bildverweise auf nicht mehr existierende Pfade zeigen
    und die Bilder verschwänden aus der Vorschau.
    """
    patterns = []
    for term in terms:
        term = term.strip()
        if not term:
            continue
        escaped = re.escape(term)
        patterns.append(re.compile(rf"{escaped}[ \t]|[ \t]{escaped}|{escaped}", re.IGNORECASE))
    if not patterns:
        return text

    lines = text.split("\n")
    for i, line in enumerate(lines):
        if IMAGE_LINE_RE.match(line.strip()):
            continue
        for pattern in patterns:
            line = pattern.sub("", line)
        line = re.sub(r"[ \t]{2,}", " ", line)
        lines[i] = line.rstrip(" \t")
    return "\n".join(lines)
