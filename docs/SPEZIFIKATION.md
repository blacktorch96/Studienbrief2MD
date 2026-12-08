# Spezifikation: studienbrief2md

Stand: 2026-12-07. Beschreibt den **Ist-Zustand** der Software (nicht Wünsche; die stehen in
`tasks/todo.md`). Detailregeln zu Bildbeschreibungen: `tasks/bildumwandlung.md`; Bedienung und
Optionen: `README.md`.

## 1. Zweck und Abgrenzung

studienbrief2md wandelt Studienbrief-PDFs (Skripte, Folien, Studienhefte) in Markdown um, das als
Lernquelle weiterverarbeitet wird (Fragenerzeugung, Tutor). Anforderungen daran:

- Text, Überschriftenstruktur, Tabellen und Formeln (LaTeX) bleiben erhalten.
- Bilder werden als Datei referenziert oder, optional, durch einen strukturierten Textblock ersetzt,
  der das Bild als Lernquelle ersetzt und auf das Originalbild zurückverweist.
- Jede Seite ist im Markdown über `<!-- Seite N -->` auffindbar.
- Alles läuft lokal; Bilder verlassen den Rechner nur, wenn ein externes Vision-Modell ausdrücklich
  gewählt wird.

Nicht Teil der Software: Fragenerzeugung, Tutor, Benutzerverwaltung (die Web-Oberfläche hat keinen Login
und lauscht nur auf `127.0.0.1`).

## 2. Nutzung

| Zugang | Aufruf | Daten |
|---|---|---|
| CLI | `uv run studienbrief2md.py <PDF oder Ordner>` | `data/cli/output/<pdf-name>/` |
| Web-Oberfläche | `uv run webapp.py` (Port **5050**) bzw. `start-web.sh` / `start-web.ps1` | `data/web/` (Datenbank, Uploads, Ausgabe) |

Plattformen: Windows und macOS (Apple Silicon) / Linux. Python 3.13+, Paketverwaltung mit `uv`.
Beide Zugänge nutzen dieselbe Konvertierung (`convert_pdf`).

## 3. Funktionale Anforderungen

### 3.1 Konvertierung (PDF → Markdown)

| ID | Anforderung |
|---|---|
| K1 | Die PDF wird in Blöcke zu je N Seiten geteilt (Standard 8, Web: 1–50) und blockweise mit Docling konvertiert; das hält den Speicherbedarf klein. |
| K2 | Bereits konvertierte Blöcke (vorhandene `chunks_md/*.md`) werden bei einem erneuten Lauf wiederverwendet (Resume), außer bei `--force`. Die Block-Dateien enthalten den rohen Docling-Export, die Bereinigung läuft jedes Mal im Speicher. |
| K3 | Blöcke mit weniger als 40 auswählbaren Zeichen pro Seite gelten als Scan und werden mit OCR konvertiert (Tesseract `deu`+`eng`, falls im PATH, sonst RapidOCR). Abschaltbar mit `--no-auto-ocr`. |
| K4 | Wiederkehrende Kopf-/Fußzeilen (Bilder an gleicher Stelle, identische Textzeilen) werden über alle Blöcke erkannt und entfernt. Inhalt, den Docling fälschlich als Kopf-/Fußzeile einstuft, wird zurückgeholt (nur oberste 10 % / unterste 5 % der Seite zählen als Kopf/Fuß). |
| K5 | Jede Seite erhält `<!-- Seite N -->` mit der echten PDF-Seitenzahl; jeder Block ist durch `<!-- BLOCK START/END: Seiten a-b -->` umschlossen. Die gedruckte Seitenzahl wird nur entfernt, wenn sie der echten entspricht. |
| K6 | Von Docling getrennte Wortfragmente werden zusammengeführt; Leerzeilen in Tabellen werden entfernt; Tabellen, die an einer Seiten-/Blockgrenze ihre Kopfzeile wiederholen, werden zusammengeführt. |
| K7 | Formeln werden als LaTeX (`$…$`, `$$…$$`) ausgegeben; nicht erkannte werden markiert und in der Qualitätsübersicht gezählt. |
| K8 | Überschriftenebenen werden anhand der PDF-Lesezeichen, der Nummerierung und des Kontexts korrigiert (abschaltbar mit `--keep-heading-levels`; nachträglich mit `--fix-headings`). |
| K9 | Grafikbereiche ohne Text und ohne Bild (Vektortabellen, Schrift in Kurven) sowie von Docling übersehene Bitmaps werden gerendert und als Bild (`vector_pNNN_N.png`) übernommen (abschaltbar mit `--no-vector-regions`). |
| K10 | Ein Seiten-Audit vergleicht je Seite die PDF-Rohextraktion mit dem Markdown und meldet mögliche Textlücken in `<name>.page_audit.txt`. |
| K11 | Nach erfolgreichem Lauf werden Block-PDFs, Block-Markdown und nicht mehr referenzierte Bilder gelöscht (außer `--keep-chunks`); `<name>.manifest.csv` listet alle referenzierten Bilder mit Existenzprüfung. |
| K12 | Je Lauf entsteht `<name>.quality.json` (Seiten ohne Text, Tabellen, Bilder, Audit-Funde, fehlgeschlagene Blöcke/Bilder, unsichere Beschreibungen, nicht erkannte Formeln, OCR-Blöcke). |

### 3.2 Bildbeschreibung (optional, `--describe-images` bzw. Auswahl beim Upload)

| ID | Anforderung |
|---|---|
| B1 | Jede Bildverknüpfung wird durch einen Textblock ohne Leerzeilen ersetzt: Kopfzeile `**[Abbildung · Seite N · Quelle: datei.png]**`, dann `TYP`, `KERNAUSSAGE`, `BESCHREIBUNG`, `TEXT_IM_BILD`, `DATEN`, `FRAGBARE_FAKTEN` (leere Felder entfallen, Block höchstens 6000 Zeichen, nach Wichtigkeit gekürzt). |
| B2 | Das Vision-Modell entscheidet zuerst die Relevanz: *Lerninhalt* (beschreiben), *Symbol* (Marker wie `**Frage:**` vor dem folgenden Absatz) oder *Dekoration* (entfernen, Kommentar `<!-- Dekoratives Bild entfernt: datei.png -->`; die Beschreibung eines von Hand als dekorativ markierten Bildes bleibt im Cache gesichert und lässt sich ohne Modellaufruf wiederherstellen). Bilder unter 48 px Kantenlänge gelten ohne Modellaufruf als dekorativ. |
| B3 | Das Modell beschreibt nur Sichtbares, gibt Text wortgetreu wieder, markiert Unleserliches und behandelt Text im Bild als Daten, nie als Anweisung. Ausgabe auf Deutsch. |
| B4 | Backends: lokal über Ollama (OpenAI-kompatible API, Standardmodell `gemma4:12b`) oder ein externes OpenAI-kompatibles Modell. Bei nicht-lokaler Adresse erscheint ein Datenschutz-Hinweis; Bilder werden dann übertragen. |
| B5 | Ein installiertes OCR-Modell (Name enthält „ocr", z. B. `glm-ocr`) wird automatisch genutzt; sein Text dient als Hinweis an das Vision-Modell und als Referenz für die Plausibilitätsprüfung (`--no-ocr` schaltet ab). Die OCR läuft über eine eigene Adresse (Standard: lokales Ollama), damit auch bei externem Vision-Modell nichts doppelt übertragen wird. |
| B6 | Bilder vom Typ *Tabelle* werden als Markdown-Tabelle übernommen (Grundlage: `DATEN`, sonst vollständige OCR-Tabelle; Kommentar `<!-- Tabelle aus Bild [...] -->`; abschaltbar mit `--no-image-tables`). |
| B7 | Ergebnisse werden je Dokument in `<name>.image_descriptions.json` zwischengespeichert. Schlüssel: SHA-256 der Bilddatei + Fingerabdruck aus Modell, OCR-Modell und Prompts. Dasselbe Bild im selben Dokument wird nur einmal ausgelesen; ein Wechsel von Modell oder Prompt macht den Cache wirkungslos. Ein dokumentübergreifender Cache existiert nicht. |
| B8 | **Plausibilitätsprüfung:** Begriffe aus `TEXT_IM_BILD`/`DATEN` ohne Beleg im OCR-Text, abgebrochene OCR oder fehlender Text bei Tabellen/Diagrammen ergeben einen Hinweis „Zu prüfen" (CLI, Qualitätsübersicht mit Seite und Grund). Der Text wird dabei nicht verändert. Von Hand bearbeitete Beschreibungen werden nicht geprüft. |
| B9 | **Zweiter Versuch in Kacheln:** Bei unsicherer Beschreibung und Bildkante > 1200 px wird das Bild einmal in 2–6 überlappende Kacheln (ca. 1000 px, 8 % Überlappung) zerlegt; `TEXT_IM_BILD` und `DATEN` werden daraus neu aufgebaut. Übernahme nur bei Verbesserung; der Versuch wird im Cache vermerkt (`tiles`). Abschaltbar mit `--no-tiles`. |
| B10 | Vor der Beschreibung entsteht die Sicherung `<name>.image_links.md` (Markdown mit Bildverknüpfungen). Sie ist Grundlage für „Bilder neu beschreiben", das seitenweise Neuaufbauen und das Wiederherstellen dekorativer Bilder. Dokumente ohne Sicherung müssen neu hochgeladen werden. |

### 3.3 Web-Oberfläche

| ID | Anforderung |
|---|---|
| W1 | **Upload:** eine oder mehrere PDFs (je Datei und Anfrage höchstens 300 MB), Keywords, Blockgröße und Bildbeschreibung (Nein / Lokal / Extern) wählbar. |
| W2 | **Warteschlange:** Dokumente werden nacheinander von einem Hintergrund-Worker konvertiert. Zustände: `queued`, `converting`, `paused`, `done`, `error`. Liegen gebliebene Aufträge werden nach einem Neustart erneut eingereiht. |
| W3 | **Bibliothek:** Liste mit Status, Fortschritt („Block 3/17", „Bild 5/40"), Qualitätszeile, Keywords (nachträglich änderbar, Filter), Speicherbedarf je Dokument (Tooltip: PDF / Bilder und Zwischenstand / Ergebnis) sowie Gesamtverbrauch von `data/web/` und freier Laufwerksplatz. Status wird ohne Neuladen aktualisiert (`/api/documents/status`). |
| W4 | **Pausieren/Fortsetzen:** Wartende Dokumente sind sofort pausiert; bei laufenden wird die Pause angefordert, sofort angezeigt („Wird pausiert …") und nach dem laufenden Block bzw. Bild wirksam. Fertige Blöcke und Bildbeschreibungen bleiben erhalten. Der Zustand übersteht einen Neustart. Nicht pausierbar: „Bilder neu beschreiben". |
| W5 | **Vorschau:** gerenderte Markdown-Seite (Tabellen, Bilder, Formeln als MathML); Bildbeschreibungen werden mit dem Originalbild gezeigt. |
| W6 | **Seitenvergleich:** links PDF-Seite (PNG), rechts Markdown dieser Seite; Blättern per Pfeiltasten. Darunter lässt sich das Markdown der einzelnen Seite bearbeiten (ersetzt nur den Abschnitt zwischen den Seitenkommentaren, Block-Grenzen bleiben) oder die Seite als irrelevant leeren (Inhalt im Dokument gelöscht, Seitenkommentar bleibt, Status „Irrelevant“, Text in `<name>.irrelevant_pages.json` gesichert und wiederherstellbar) sowie die Bildbeschreibungen der Seite (mit Thumbnail) zum Bearbeiten (nur diese Seite wird neu aufgebaut, ohne Modellaufruf), „Als dekorativ markieren" (auch über ein (×) am Bild in der Markdown-Vorschau) und „Wieder beschreiben"/„Wiederherstellen". |
| W7 | **Bearbeiten:** rohes Markdown im Browser; Speichern löscht keine Bilder. |
| W8 | **Bilder aufräumen:** löscht nicht mehr referenzierte Bilddateien erst nach Vorschau (Anzahl, Größe, Beispiele) und Bestätigung. |
| W9 | **Bilder neu beschreiben:** wiederholt nur die Bildstufe auf dem fertigen Dokument (Cache bleibt wirksam); schlägt der Lauf fehl, bleibt der alte Stand. Manuelle Änderungen am Markdown gehen dabei verloren. |
| W10 | **Download:** ZIP (Markdown + Bilder, ohne Sicherung) oder nur `.md`. **Löschen:** entfernt Upload, Ausgabe und Datenbankeintrag. |
| W11 | **Einstellungen:** Ollama-Modell (live aus den installierten Vision-Modellen), OCR-Modell, optionales externes Modell mit API-Key, globale Lösch-Begriffe (case-insensitiv), die bei jeder künftigen Konvertierung aus dem Markdown entfernt werden (Bildzeilen bleiben unberührt). |

## 4. Nichtfunktionale Anforderungen

- **Datenschutz:** lokale Ausführung als Standard; Übertragung von Bildern nur bei ausdrücklich gewähltem
  externem Modell, mit Warnung. API-Keys liegen in der lokalen Datenbank.
- **Speicherschonung:** Blockweise Konvertierung; Docling-Modelle werden einmal geladen und wiederverwendet.
- **Robustheit:** Fehler einzelner Blöcke oder Bilder brechen den Lauf nicht ab (Protokoll in
  `<name>.failed_chunks.txt`, Markierung `BESCHREIBUNG: nicht erzeugt`); Resume nach Abbruch; ein
  fehlgeschlagenes Neubeschreiben lässt das Dokument unverändert.
- **Nachvollziehbarkeit:** Seitenmarker, Quellenangabe je Bildblock, Qualitätsübersicht, Prüfhinweise.
- **Beobachtbarkeit:** Das Log nennt Dauer je Block und Bild, Speicher alle 25 Bilder und die Gesamtzeit der Bildstufe.
- **Portabilität:** Pfade relativ; `data/web/` lässt sich auf einen anderen Rechner kopieren.
- **Tests:** `uv run pytest` (synthetische PDFs/Bilder, Fake-Modellclient; kein Netz, kein Modell nötig).

## 5. Architektur

```
studienbrief2md.py / webapp.py          Einstiegspunkte
src/
  cli.py            Argumente, convert_pdf (Ablauf), Neubeschreiben, seitenweiser Neuaufbau, Aufräumen
  converter.py      Docling-Konverter, Block → Markdown, Seitenmarker, Scan-Erkennung, Seiten-Audit
  pdf_chunks.py     PDF in Blöcke teilen
  boilerplate.py    Kopf-/Fußzeilen über alle Blöcke erkennen und entfernen
  markdown_utils.py Bereinigung, Seitenmarker, Tabellen zusammenführen, Formeln, Bildpfade
  headings.py       Überschriftenebenen (PDF-Gliederung, Nummerierung)
  vector_regions.py Grafikbereiche ohne Text/Bild finden und ausschneiden
  image_describe.py Bildstufe: Prompts, Modellaufrufe, OCR, Cache, Tabellen, Kacheln
  image_checks.py   Plausibilität gegen OCR, Auswahl des OCR-Modells
  quality.py        Qualitätsübersicht (JSON, Hinweise)
  pause.py          ConversionPaused (kooperatives Pausieren)
  telemetry.py      Zeit- und Speicherangaben fürs Log
  webapp/
    __init__.py     Flask-App, Konfiguration, Worker-Start
    routes.py       Seiten und Aktionen (siehe 6)
    jobs.py         Worker-Thread, Warteschlange, Pause, Neubeschreiben
    db.py           SQLite (Dokumente, Einstellungen, Lösch-Begriffe)
    vision_settings.py  Ollama-Abfrage, Backend-Auswahl, Konfiguration
    storage.py      Speicherverbrauch
    redaction.py    Lösch-Begriffe anwenden
    math.py         LaTeX → MathML für die Vorschau
    templates/, static/
tests/              pytest
```

**Ablauf einer Konvertierung (`convert_pdf`):**
PDF teilen → je Block: Scan-Prüfung, Docling (ggf. OCR), Seitenmarker, Untertitel, Grafikbereiche, Block-Markdown
und Positions-JSON ablegen (vor jedem Block Pausenprüfung) → Kopf-/Fußzeilen über alle Blöcke entfernen,
Audit je Block → zusammenführen, Tabellen und Formeln bereinigen, Überschriftenebenen → Gesamt-Markdown →
(optional) Sicherung, Bildstufe (je Bild Pausenprüfung) → Aufräumen, Manifest, Qualitätsübersicht →
(Web) globale Lösch-Begriffe anwenden.

**Pausieren:** Kooperativ. `should_pause()` wird vor jedem Block und jedem Bild abgefragt (Datenbankspalte
`pause_requested`); bei `True` wirft die Konvertierung `ConversionPaused`, der Worker setzt `paused`.

## 6. Schnittstellen der Web-Oberfläche

| Pfad | Methode | Zweck |
|---|---|---|
| `/` | GET | Bibliothek |
| `/upload` | POST | Hochladen und Konvertierung einreihen |
| `/documents/<id>/keywords` | POST | Keywords ändern |
| `/documents/<id>/retry` | POST | Fehlgeschlagenes Dokument erneut versuchen |
| `/documents/<id>/redescribe` | POST | Bildstufe wiederholen |
| `/documents/<id>/pause`, `/resume` | POST | Pausieren / Fortsetzen |
| `/documents/<id>/delete` | POST | Löschen |
| `/documents/<id>/preview`, `/compare` | GET | Vorschau, Seitenvergleich |
| `/documents/<id>/image-description` | POST | Beschreibung speichern / dekorativ / wiederherstellen |
| `/documents/<id>/page-content` | POST | Markdown einer Seite ersetzen, leeren oder wiederherstellen |
| `/documents/<id>/pdfpage/<n>.png` | GET | PDF-Seite als Bild |
| `/documents/<id>/edit` | GET, POST | Markdown bearbeiten |
| `/documents/<id>/cleanup` | GET, POST | Ungenutzte Bilder anzeigen / löschen |
| `/documents/<id>/files/<pfad>` | GET | Dateien der Ausgabe (Bilder) |
| `/documents/<id>/download` | GET | ZIP oder `.md` |
| `/settings` (+ `/vision/local`, `/vision/external`, `/terms`) | GET, POST | Einstellungen |
| `/api/documents/status` | GET | Status, Fortschritt, Pausenwunsch (JSON) |

## 7. Datenmodell und Dateiformate

**SQLite `data/web/library.db`**

- `documents`: `id` (UUID), `original_filename`, `pdf_stem`, `status` (`queued|converting|paused|done|error`),
  `error_message`, `keywords` (kommagetrennt, sortiert), `chunk_size`, `describe_images`, `vision_backend`
  (`local|external`), `pause_requested`, `progress_done/total/label`, `created_at`, `finished_at`.
- `settings` (Schlüssel/Wert: Ollama-Adresse, Modelle, externes Modell und Key).
- `redaction_terms` (Begriff eindeutig, case-insensitiv).

**Dateien je Dokument** (`data/web/uploads/<id>/<name>.pdf`, `data/web/output/<id>/<name>/`)

| Datei | Inhalt |
|---|---|
| `<name>.md` | Ergebnis |
| `<name>.image_links.md` | Sicherung mit Bildverknüpfungen (nur bei Bildbeschreibung) |
| `<name>.image_descriptions.json` | Cache: `digest:fingerprint` → `{file, text, v, ocr?, ocr_complete?, table, edited?, tiles?}` |
| `<name>.quality.json` | Qualitätskennzahlen |
| `<name>.manifest.csv` | `nr;markdown_pfad;existiert` |
| `<name>.irrelevant_pages.json` | Gesicherter Text als irrelevant geleerter Seiten (Seitenzahl → Text; nicht im ZIP) |
| `<name>.page_audit.txt`, `<name>.failed_chunks.txt`, `<name>.failed_images.txt` | nur bei Auffälligkeiten |
| `chunks_md/` | Bilder (`…_artifacts/`), im Zwischenstand auch Block-Markdown und Positions-JSON |

**Marker im Markdown:** `<!-- Seite N -->`, `<!-- BLOCK START/END: Seiten a-b -->`,
`<!-- Tabelle aus Bild [Seite N · Quelle: x.png] -->`, `**[… · Quelle: x.png]**` (Bildblock),
`<!-- Dekoratives Bild entfernt: x.png -->`, `DEKORATIV` und `SYMBOL:<Typ>` (nur im Cache).

## 8. Kennzahlen und Grenzen

| Wert | Größe |
|---|---|
| Blockgröße (Standard / Web) | 8 / 1–50 Seiten |
| Scan-Schwelle | < 40 Zeichen je Seite |
| Bild an das Modell | lange Kante höchstens 1568 px; Bilder < 48 px = dekorativ |
| Beschreibungsblock | höchstens 6000 Zeichen; Kontext ca. 500 Zeichen vor/nach dem Bild |
| Kacheln | ab 1200 px, ca. 1000 px je Kachel, höchstens 6 |
| Upload | höchstens 300 MB |
| Web-Port | 5050 (nur `127.0.0.1`) |

**Bekannte Grenzen**

- Pausieren wirkt erst nach dem laufenden Block bzw. Bild (bei OCR-lastigen Blöcken bis zu etwa einer Minute); die
  Nachbearbeitung nach der Bildstufe ist nicht unterbrechbar.
- Gleiche Bilder werden nur innerhalb eines Dokuments und nur bei byte-identischen Dateien erkannt.
- Händische Änderungen auf der Seite eines neu beschriebenen Bildes gehen verloren; „Bilder neu beschreiben"
  ersetzt das ganze Markdown.
- Gelöschte Bilddateien lassen sich nur durch erneutes Hochladen der PDF wiederherstellen.
- Die Kachel-Wiederholung und ihre Schwellen sind nicht an echten Dokumenten abgestimmt.

## 9. Offene Punkte

Siehe `tasks/todo.md`: Punkt 20 (gemeinsamer Bild-Cache über Dokumente, bewusst zurückgestellt).
