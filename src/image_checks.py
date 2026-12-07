"""Plausibilitätsprüfung von Bildbeschreibungen und Auswahl des OCR-Modells.

Das Vision-Modell liest kleine Schrift in dichten Diagrammen gelegentlich falsch oder erfindet
Begriffe. Liegt ein OCR-Text vor (anderes Modell, anderes Fehlerbild), lässt sich prüfen, welche
Begriffe der Beschreibung dort nirgends vorkommen. Das ersetzt nichts, sondern markiert Bilder, die
ein Mensch ansehen sollte (siehe Qualitätsübersicht).
"""

import difflib
import json
import re
import urllib.request

FIELD_RE = re.compile(r"^(TYP|KERNAUSSAGE|BESCHREIBUNG|TEXT_IM_BILD|DATEN|FRAGBARE_FAKTEN):")
WORD_RE = re.compile(r"[A-Za-zÀ-ÖØ-öø-ÿ0-9]+")
MIN_WORD_LEN = 4  # kürzere Wörter sind zu unspezifisch (Artikel, Kürzel, Zahlen)
FUZZY_CUTOFF = 0.85  # Schreibabweichung, die noch als "gleiches Wort" gilt (OCR-Lesefehler)
MIN_OCR_CHARS = 60  # darunter ist der OCR-Text zu dünn für einen Vergleich
MIN_UNSUPPORTED = 3  # so viele nicht belegte Begriffe, ...
MIN_UNSUPPORTED_SHARE = 0.12  # ... und so viel Anteil an den geprüften Begriffen gelten als auffällig
MAX_LISTED = 8  # so viele Begriffe werden im Hinweis genannt

# Bildtypen, bei denen im Bild stehender Text zu erwarten ist
TEXT_TYPES = ("tabelle", "diagramm", "ablaufplan", "formel", "screenshot")

# OCR-fähige Modelle erkennt man am Namen (z. B. glm-ocr, deepseek-ocr, paddleocr-vl)
OCR_NAME_HINT = "ocr"


def pick_ocr_model(names: list[str]) -> str | None:
    """Wählt aus installierten Modellnamen das erste mit 'ocr' im Namen (alphabetisch, damit stabil)."""
    candidates = sorted(n for n in names if OCR_NAME_HINT in n.lower())
    return candidates[0] if candidates else None


def find_ocr_model(base_url: str, timeout: float = 3.0) -> str | None:
    """Fragt einen lokalen Ollama-Server (`.../v1` oder Hostadresse) nach installierten Modellen und
    liefert ein OCR-Modell. Bei jedem Problem (Server nicht erreichbar, andere API) None."""
    host = re.sub(r"/v1/?$", "", base_url.rstrip("/"))
    try:
        with urllib.request.urlopen(host + "/api/tags", timeout=timeout) as resp:
            data = json.loads(resp.read())
        return pick_ocr_model([m.get("name", "") for m in data.get("models", [])])
    except Exception:
        return None


def _fields(answer: str) -> dict[str, list[str]]:
    fields: dict[str, list[str]] = {}
    current = None
    for line in answer.splitlines():
        m = FIELD_RE.match(line)
        if m:
            current = m.group(1)
            fields[current] = [line[len(current) + 1:].strip()]
        elif current:
            fields[current].append(line)
    return fields


def _words(text: str) -> list[str]:
    result = []
    for w in WORD_RE.findall(text):
        w = w.casefold()
        if len(w) >= MIN_WORD_LEN and not w.isdigit():
            result.append(w)
    return result


def claimed_words(answer: str) -> list[str]:
    """Begriffe, die die Beschreibung als im Bild stehend ausgibt (TEXT_IM_BILD und DATEN)."""
    fields = _fields(answer)
    text = "\n".join(fields.get("TEXT_IM_BILD", []) + fields.get("DATEN", []))
    return _words(text)


def unsupported_words(answer: str, ocr: str) -> tuple[list[str], int]:
    """(Begriffe der Beschreibung ohne Beleg im OCR-Text, Zahl der geprüften verschiedenen Begriffe).

    Belegt gilt ein Begriff, wenn er im OCR-Text vorkommt (auch über Trennstriche hinweg zusammengesetzt)
    oder einem OCR-Wort bis auf einen Lesefehler gleicht."""
    claimed = list(dict.fromkeys(claimed_words(answer)))
    ocr_words = set(_words(ocr))
    blob = "".join(w.casefold() for w in WORD_RE.findall(ocr))
    by_initial: dict[str, list[str]] = {}
    for w in ocr_words:
        by_initial.setdefault(w[0], []).append(w)

    missing = []
    for w in claimed:
        if w in ocr_words or w in blob:
            continue
        if difflib.get_close_matches(w, by_initial.get(w[0], []), n=1, cutoff=FUZZY_CUTOFF):
            continue
        missing.append(w)
    return missing, len(claimed)


def uncertainty_reasons(answer: str, ocr: str = "", ocr_complete: bool = True) -> list[str]:
    """Gründe, warum ein Mensch die Beschreibung prüfen sollte (leer = unauffällig)."""
    reasons: list[str] = []
    fields = _fields(answer)
    typ = (fields.get("TYP") or [""])[0].casefold()
    has_text = bool("".join(fields.get("TEXT_IM_BILD", []) + fields.get("DATEN", [])).strip())

    if typ.startswith(TEXT_TYPES) and not has_text:
        reasons.append("kein Text/keine Daten aus dem Bild erfasst")

    if ocr and len(ocr) >= MIN_OCR_CHARS:
        if not ocr_complete:
            reasons.append("OCR abgebrochen (Bild sehr dicht, Text evtl. unvollständig)")
        else:
            missing, checked = unsupported_words(answer, ocr)
            if len(missing) >= MIN_UNSUPPORTED and checked and len(missing) / checked >= MIN_UNSUPPORTED_SHARE:
                listed = ", ".join(missing[:MAX_LISTED]) + (" …" if len(missing) > MAX_LISTED else "")
                reasons.append(f"Begriffe ohne Beleg im OCR-Text: {listed}")
    return reasons


def uncertainty_score(answer: str, ocr: str = "", ocr_complete: bool = True) -> int:
    """Vergleichswert für zwei Beschreibungen desselben Bildes (kleiner = besser): jeder Prüfhinweis zählt
    100, jeder nicht belegte Begriff 1."""
    score = 100 * len(uncertainty_reasons(answer, ocr, ocr_complete))
    if ocr and len(ocr) >= MIN_OCR_CHARS and ocr_complete:
        score += len(unsupported_words(answer, ocr)[0])
    return score
