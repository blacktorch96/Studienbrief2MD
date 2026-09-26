# studienbrief2md

Konvertiert Studienbrief-PDFs (Vorlesungsskripte, Foliensätze, Studienhefte) in
Markdown-Dateien – inklusive Tabellen, Bildern/Grafiken und (soweit erkennbar)
Formeln als LaTeX. Nutzt [Docling](https://github.com/docling-project/docling)
zur Analyse und verarbeitet PDFs blockweise, damit auch große/umfangreiche
Dokumente speicherschonend konvertiert werden können.

## Voraussetzungen

- Python 3.13+
- [uv](https://docs.astral.sh/uv/) als Paketmanager

## Installation

```bash
uv sync
```

## Verwendung

```bash
# Einzelne PDF konvertieren
uv run studienbrief2md.py data/BK_Bufue_WS202526.pdf

# Alle PDFs in einem Ordner konvertieren (nicht rekursiv)
uv run studienbrief2md.py data/
```

`studienbrief2md.py` ist nur der dünne Einstiegspunkt im Projektroot; die
eigentliche Implementierung liegt in `src/` (siehe
[Projektstruktur](#projektstruktur)).

### Optionen

| Option | Standard | Beschreibung |
|---|---|---|
| `input` | – | PDF-Datei oder Ordner mit PDF-Dateien |
| `-o`, `--output-dir` | `output_docling` | Ausgabeordner |
| `-c`, `--chunk-size` | `8` | Seiten pro Block (kleiner = speicherschonender, aber langsamer) |
| `--keep-chunks` | aus | Block-Zwischendateien (PDFs, Markdown, Positions-JSON) und nicht verwendete Bilder zu Testzwecken behalten |
| `--force` | aus | Bereits konvertierte Blöcke erneut verarbeiten statt sie wiederzuverwenden |
| `--prune-images` | aus | Nicht konvertieren, sondern aufräumen: Bilder unter `chunks_md/` löschen, die im Markdown nicht mehr referenziert werden (siehe unten) |

## Ausgabestruktur

Pro PDF entsteht ein eigener Unterordner unter `output_dir`. Im Standardfall
(ohne `--keep-chunks`) bleibt nach einem erfolgreichen Lauf nur das Ergebnis
übrig:

```
output_docling/
  <pdf-name>/
    <pdf-name>.md                      # fertiges Gesamtdokument (das Ergebnis)
    <pdf-name>.manifest.csv            # Liste aller referenzierten Bilder + Existenzprüfung
    <pdf-name>.page_audit.txt          # nur bei Auffälligkeiten (evtl. fehlender Text)
    <pdf-name>.failed_chunks.txt       # nur bei Fehlern
    chunks_md/
      <pdf-name>_pages_0001_0008_artifacts/   # nur die tatsächlich verwendeten Bilder
```

Mit `--keep-chunks` bleiben zusätzlich die Zwischendateien erhalten (z. B.
für Debugging oder um Resume über einen abgeschlossenen Lauf hinaus nutzen
zu können):

```
output_docling/
  <pdf-name>/
    <pdf-name>.md
    chunks_pdf/                        # Block-PDFs
    chunks_md/
      <pdf-name>_pages_0001_0008.md            # Markdown pro Block (roher Docling-Export, unbereinigt)
      <pdf-name>_pages_0001_0008.positions.json # Bildpositionen/-boxen (Resume-Grundlage)
      <pdf-name>_pages_0001_0008_artifacts/     # alle extrahierten Bilder, auch entfernte (z. B. Logos)
```

## Hinweise

- **Aufräumen**: Nach einem erfolgreichen Lauf werden Block-PDFs,
  Block-Markdown-Dateien, Positions-JSON-Dateien sowie nicht verwendete
  Bilder (z. B. als Kopf-/Fußzeile erkannte und entfernte Logos) automatisch
  gelöscht — übrig bleiben nur das fertige `<pdf-name>.md` und die darin
  tatsächlich referenzierten Bilder. Mit `--keep-chunks` bleibt alles
  erhalten, etwa zu Testzwecken.
- **Resume**: Ein erneuter Lauf überspringt bereits konvertierte Blöcke
  (erkennbar an vorhandenen `.md`-Dateien in `chunks_md/`). Die Block-Dateien
  enthalten dabei bewusst den *rohen* Docling-Export - die Bereinigung
  (Kopf-/Fußzeilen, HTML-Escaping etc.) passiert bei jedem Lauf neu im
  Speicher, damit die gespeicherten Bildpositionen zur Bildreihenfolge im
  Block passen. Das funktioniert nur, solange diese Dateien noch existieren — nach einem *erfolgreich
  abgeschlossenen* Standardlauf sind sie bereits aufgeräumt (siehe oben), ein
  erneuter Lauf konvertiert dann komplett neu. Bei einem *abgebrochenen* Lauf
  (Absturz, Ctrl+C) findet das Aufräumen nie statt, Resume greift also genau
  dann, wenn es gebraucht wird. Mit `--force` erzwingt man ohnehin eine
  komplette Neukonvertierung.
- **Bilder**: Werden als PNG-Dateien neben der jeweiligen Block-Markdown-Datei
  in `chunks_md/` abgelegt. Die Bildpfade im fertigen `<pdf-name>.md` sind
  entsprechend um `chunks_md/` ergänzt, damit sie auch von dort aus auflösen.
- **Bild-Manifest**: `<pdf-name>.manifest.csv` listet jedes im Gesamtdokument
  referenzierte Bild (fortlaufende Nummer, relativer Pfad, ob die Datei
  tatsächlich existiert) — Format `nr;markdown_pfad;existiert`. Wird nach dem
  Aufräumen geschrieben, dient also auch als Kontrolle, dass alle
  Bildverweise im Ergebnis gültig sind.
- **Kopf-/Fußzeilen-Erkennung**: Bilder und Textzeilen, die auf einem großen
  Anteil der Blöcke an derselben Stelle bzw. identisch auftauchen (z. B. ein
  Logo oben rechts, Kursname, Semesterangabe), werden automatisch aus der
  Ausgabe entfernt. Diagramme, die nur innerhalb eines einzelnen Themenblocks
  wiederholt vorkommen (z. B. durch Folienanimationen), bleiben erhalten.
  Bilder werden dabei über ihre auf die Seitengröße normierte Position
  erkannt, nicht über den Bildinhalt, da Docling optisch identische Grafiken
  pro Seite leicht unterschiedlich zuschneidet.

  Die Gegenrichtung wird ebenfalls korrigiert: Docling stuft gelegentlich
  echten Inhalt als Fußzeile ein (z. B. ein "Übung 16"-Label neben einem
  Icon) und würde ihn damit still aus dem Export ausschließen. Als
  Kopf-/Fußzeile akzeptiert wird deshalb nur Text, der tatsächlich ganz
  oben/unten auf der Seite liegt (oberste 10 % bzw. unterste 5 % der
  Seitenhöhe) - alles andere wird in den Inhalt zurückgeholt und durchläuft
  dann normal die oben beschriebene Wiederholungs-Erkennung.
- **Seitenzahlen**: Jede Seite bekommt einen `<!-- Seite N -->`-Kommentar mit
  der tatsächlichen PDF-Seitenzahl (aus der eigenen Block-Aufteilung
  berechnet, nicht aus der auf der Seite gedruckten Fußzeilen-Nummer
  extrahiert). Die gedruckte Seitenzahl wird dabei aus dem Fließtext entfernt,
  sofern sie exakt der echten Seitenzahl entspricht - andere freistehende
  Zahlen (z. B. Beträge in Buchungssätzen) bleiben unangetastet, da sie i. d. R.
  nicht mit der aktuellen Seitenzahl übereinstimmen. Über die Kommentare im
  Quelltext bleiben die Seitengrenzen trotzdem auffindbar.
- **Formeln**: Docling erkennt eingebettete Formelgrafiken und wandelt sie in
  LaTeX um. Ist im Quelldokument reiner Text statt einer Formelgrafik
  vorhanden, bleibt dieser unverändert als Text erhalten.
- **Getrennte Wortfragmente**: Docling zerlegt gelegentlich ein einzelnes Wort
  in zwei Elemente, wenn im PDF eine ungewöhnliche Lücke zwischen zwei
  Textläufen liegt (z. B. "Waren" / "rohertrag" statt "Warenrohertrag").
  Solche lückenlos aneinandergrenzenden Fragmente auf derselben Zeile werden
  automatisch zusammengeführt.
- **Seiten-Audit** (`<pdf-name>.page_audit.txt`): Vergleicht pro Seite die aus
  dem PDF roh extrahierte Textmenge mit dem Ergebnis und warnt, wenn Wörter zu
  fehlen scheinen - z. B. weil Docling Textlabels in einem komplexen Diagramm
  als Teil des Bildes statt als Text einordnet (kein OCR-Fallback), oder
  Inhalt fälschlich als Kopf-/Fußzeile einstuft (Letzteres wird inzwischen
  automatisch korrigiert, siehe Kopf-/Fußzeilen-Erkennung oben). Drei
  Abschnitte nach Priorität:
  - **Einzelfunde** (hoch): vereinzelte, nicht wiederkehrende Verluste wie ein
    einzelnes Badge-Label.
  - **Vermutlich laufende Abschnittstitel** (niedrig): ein Wort, das auf
    mehreren *benachbarten* Seiten fehlt (z. B. ein Kapitel-/Abschnittstitel,
    der nur in einem Themenblock läuft und den Docling dort inkonsistent
    erfasst), wird zu einer Notiz pro Cluster zusammengefasst statt auf jeder
    Seite einzeln aufzutauchen.
  - **Vermutlich als Bild/Diagramm sichtbar** (niedrig): Wörter, deren
    Position im PDF innerhalb einer von Docling erkannten Bild-Region liegt
    (typisch: Textlabels in einem Diagramm, das als Ganzes zum Bild wurde) -
    der Inhalt ist im gerenderten Bild noch sichtbar, nur nicht
    durchsuchbar. Der Abgleich erfolgt geometrisch (Wortposition gegen
    Bild-Bounding-Box), eine Seite kann daher zusätzlich echte Einzelfunde
    außerhalb der Bilder haben.

  Ergänzt oder rekonstruiert nichts automatisch - nur ein Hinweis zur
  manuellen Prüfung. Wird nur geschrieben, wenn es Auffälligkeiten gibt.
- **Aufräumen nach manueller Nacharbeit** (`--prune-images`): Wer das
  fertige Markdown von Hand kürzt (Texte und Bildreferenzen löscht), kann
  anschließend die verwaisten Bilddateien entfernen lassen:

  ```bash
  uv run studienbrief2md.py --prune-images output_docling/<pdf-name>/<pdf-name>.md
  # oder gleichwertig: den Dokumentordner angeben
  uv run studienbrief2md.py --prune-images output_docling/<pdf-name>
  ```

  Gelöscht werden ausschließlich Dateien mit Bild-Endung unterhalb von
  `chunks_md/` (per aufgelöstem Pfad geprüft), die im Markdown nicht mehr
  referenziert sind - Block-Markdowns, Positions-JSONs und alles außerhalb
  von `chunks_md/` bleiben unangetastet. Leer gewordene Unterordner werden
  entfernt, das Bild-Manifest wird neu geschrieben. Hinweis: Nach einem
  `--keep-chunks`-Lauf zählen auch die absichtlich behaltenen, im Dokument
  nie referenzierten Bilder (z. B. entfernte Logos) als verwaist und werden
  mit gelöscht.
- **Erster Lauf**: Docling lädt beim ersten Aufruf benötigte Modelle
  (Layout-, Tabellen- und Formelerkennung) von Hugging Face herunter und
  cached sie lokal. Das kann etwas dauern.
- `data/` und `output_docling/` sind in `.gitignore` ausgeschlossen, da
  Studienbriefe in der Regel urheberrechtlich geschützt sind.

## Web-Oberfläche

Alternative zur CLI: eine lokale Flask-Seite zum Hochladen, Konvertieren,
Verschlagworten, Vorschauen und Herunterladen von Studienbriefen.

```bash
uv run webapp.py
```

Danach `http://127.0.0.1:5000` im Browser öffnen. Hochgeladene PDFs werden
sequenziell (ein Dokument nach dem anderen) im Hintergrund konvertiert;
die Übersichtsseite zeigt den Status live an und meldet sich, sobald ein
Dokument fertig ist. Fertige Dokumente lassen sich mit Keywords versehen,
über diese filtern, als gerendertes Markdown in der Vorschau ansehen und
als ZIP (Markdown + Bilder) oder als reine `.md`-Datei herunterladen.

Läuft rein lokal ohne Login. Eigene Daten liegen unter `webapp_data/`
(ebenfalls in `.gitignore`, siehe oben) - unabhängig von `data/` und
`output_docling/`, sodass sich CLI und Web-Oberfläche nicht in die Quere
kommen.

## Projektstruktur

```
studienbrief2md.py    # CLI-Einstiegspunkt (uv run studienbrief2md.py ...)
webapp.py              # Web-Einstiegspunkt (uv run webapp.py)
src/
  cli.py              # Argumente, Haupt-Ablauf pro PDF (convert_pdf)
  pdf_chunks.py        # PDF in Block-PDFs aufteilen
  converter.py          # Docling-Konfiguration, Block-Konvertierung, Bildpositionen
  boilerplate.py         # Erkennung/Entfernung wiederkehrender Kopf-/Fußzeilen
  markdown_utils.py       # Markdown-Bereinigung, Block-Marker
  webapp/               # Flask-App (siehe Abschnitt "Web-Oberfläche")
    __init__.py           # create_app(): DB-Init, Worker-Start, Blueprint
    db.py                  # SQLite-Metadaten (Status, Keywords, ...)
    jobs.py                 # Konvertierungs-Queue + Hintergrund-Worker
    routes.py                # Views (Upload, Liste, Vorschau, Download)
```

`studienbrief2md.py` und `webapp.py` fügen `src/` vorne in `sys.path` ein
und importieren von dort - `src/` ist kein eigenständig installiertes
Package, sondern wird nur zur Laufzeit auf den Modulsuchpfad gelegt.

## Weitere Skripte

`hello.py`, `hello_so.py` und `kitest.py` sind frühe Experimente
(einfache Docling-Konvertierung ohne Blockbildung bzw. Test einer lokalen
LLM-Anbindung über LM Studio) und nicht Teil des eigentlichen Tools.
