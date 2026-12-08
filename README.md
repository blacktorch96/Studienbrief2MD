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

Ausführliche Schritte für macOS und Windows (inkl. Tesseract und Ollama):

### macOS (Apple Silicon, z. B. MacBook Pro M1)

Läuft nativ auf arm64; Docling nutzt automatisch die GPU (MPS). Alle Schritte
im Terminal, mit [Homebrew](https://brew.sh) (falls noch nicht vorhanden:
Installationsbefehl von der Homepage ausführen).

1. **Projekt holen** (Git oder Ordner kopieren) und hineinwechseln:
   ```bash
   git clone <Repository-URL> studienbrief2md && cd studienbrief2md
   ```
2. **uv installieren** (lädt bei `uv sync` automatisch Python 3.13):
   ```bash
   brew install uv
   ```
3. **Abhängigkeiten installieren** (beim ersten Mal groß: PyTorch, Docling):
   ```bash
   uv sync
   ```
4. **Tesseract für OCR bei Scans installieren** (optional, aber empfohlen;
   ohne Tesseract nutzt Docling RapidOCR, das Deutsch schlechter erkennt):
   ```bash
   brew install tesseract tesseract-lang
   tesseract --list-langs     # muss deu und eng enthalten
   ```
   Das Programm findet Tesseract über den PATH; weitere Einstellungen sind
   nicht nötig.
5. **Ollama für Bildbeschreibungen installieren** (optional):
   ```bash
   brew install --cask ollama      # oder Installer von https://ollama.com
   ollama pull gemma4:12b          # Standardmodell; benötigt ca. 9 GB RAM
   ```
   Ollama danach einmal starten (Programm öffnen); es lauscht auf
   `localhost:11434`. Bei 8 GB RAM ein kleineres Vision-Modell wählen
   (Web-Oberfläche → Einstellungen). Alternativ ein externes Modell per API.
6. **Starten**:
   ```bash
   ./start-web.sh       # Web-Oberfläche auf http://127.0.0.1:5050
   # oder CLI:
   uv run studienbrief2md.py data/cli/input/MeinBrief.pdf
   ```
   Falls „Permission denied" erscheint: `chmod +x start-web.sh`.

Hinweise: Port 5000 ist unter macOS durch den AirPlay-Empfänger belegt, deshalb
läuft die Web-Oberfläche auf 5050. Der erste Start lädt die Docling-Modelle
(einige hundert MB) und dauert entsprechend länger.

### Windows

1. [uv](https://docs.astral.sh/uv/) installieren (`winget install astral-sh.uv`).
2. `uv sync` im Projektordner.
3. Tesseract (optional): Installer von
   [UB Mannheim](https://github.com/UB-Mannheim/tesseract/wiki) ausführen,
   dabei die Sprache „German" mitinstallieren und den Installationsordner
   (z. B. `C:\Program Files\Tesseract-OCR`) zum PATH hinzufügen. Prüfen mit
   `tesseract --list-langs` in einem neuen Terminal.
4. Ollama (optional): Installer von https://ollama.com, dann
   `ollama pull gemma4:12b`.
5. Starten mit `.\start-web.ps1` (http://127.0.0.1:5050).

### Daten auf einen anderen Rechner übernehmen

Der Ordner `data/web/` (Datenbank, Uploads, Ausgabe) lässt sich kopieren; die
Pfade darin sind relativ. Nicht getestet: Dokumente, die gerade konvertiert
wurden, vorher fertig laufen oder pausieren lassen.

## Verwendung

```bash
# Einzelne PDF konvertieren
uv run studienbrief2md.py data/cli/input/BK_Bufue_WS202526.pdf

# Alle PDFs in einem Ordner konvertieren (nicht rekursiv)
uv run studienbrief2md.py data/cli/input/
```

`studienbrief2md.py` ist nur der dünne Einstiegspunkt im Projektroot; die
eigentliche Implementierung liegt in `src/` (siehe
[Projektstruktur](#projektstruktur)).

### Optionen

| Option | Standard | Beschreibung |
|---|---|---|
| `input` | – | PDF-Datei oder Ordner mit PDF-Dateien |
| `-o`, `--output-dir` | `data/cli/output` | Ausgabeordner |
| `-c`, `--chunk-size` | `8` | Seiten pro Block (kleiner = speicherschonender, aber langsamer) |
| `--keep-chunks` | aus | Block-Zwischendateien (PDFs, Markdown, Positions-JSON) und nicht verwendete Bilder zu Testzwecken behalten |
| `--force` | aus | Bereits konvertierte Blöcke erneut verarbeiten statt sie wiederzuverwenden |
| `--keep-heading-levels` | aus | Überschriftenebenen nicht korrigieren (siehe „Überschriftenebenen") |
| `--no-auto-ocr` | aus | Scans nicht automatisch mit OCR konvertieren (siehe Abschnitt Scans und OCR) |
| `--no-vector-regions` | aus | Grafikbereiche ohne Text und Bild (Vektortabellen u. Ä.) nicht als Bild übernehmen (siehe Abschnitt Grafikbereiche) |
| `--no-ocr` | aus | Kein OCR-Modell für die Bildbeschreibung nutzen (Standard: automatisch, falls ein OCR-Modell in Ollama installiert ist) |
| `--no-image-tables` | aus | Tabellen in Bildern nicht in Markdown-Tabellen umwandeln (nur mit `--describe-images`) |
| `--no-tiles` | aus | Unsichere Beschreibungen großer Bilder nicht in Kacheln wiederholen (nur mit `--describe-images`) |
| `--fix-headings` | aus | Nicht konvertieren, sondern Überschriftenebenen eines fertigen Markdowns korrigieren |
| `--prune-images` | aus | Nicht konvertieren, sondern aufräumen: Bilder unter `chunks_md/` löschen, die im Markdown nicht mehr referenziert werden (siehe unten) |

## Ausgabestruktur

Pro PDF entsteht ein eigener Unterordner unter `output_dir`. Im Standardfall
(ohne `--keep-chunks`) bleibt nach einem erfolgreichen Lauf nur das Ergebnis
übrig:

```
data/cli/output/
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
data/cli/output/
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
- **Tabellen mit Leerzeilen**: Docling fügt zwischen Tabellenzeilen gelegentlich
  eine Leerzeile ein (erkennbar an einer isoliert stehenden Trennzeile
  `|---|---|`), wodurch die Tabelle sonst als kaputter Text statt als Tabelle
  gerendert würde. Wird automatisch wieder zusammengeführt - zwei tatsächlich
  unterschiedliche, nur zufällig direkt aufeinanderfolgende Tabellen bleiben
  dabei bewusst getrennt.
- **Aufzählungszeichen-Artefakte**: Übrig gebliebene Aufzählungszeichen aus
  dem Quell-PDF (z. B. "o", "*" oder ein Symbol aus einer Symbolschriftart
  wie Wingdings, das beim Text-Extrahieren als Zeichen aus dem
  Private-Use-Bereich landet) werden hinter `-`-Listenpunkten, nummerierten
  Punkten oder eigenen (dadurch oft leeren) Überschriften entfernt. Bekannte
  Symbole mit erkennbarer Bedeutung (z. B. ein Pfeil oder Plus-Minus) werden
  stattdessen - auch mitten im Satz oder in Tabellenzellen - durch ihr echtes
  Unicode-Zeichen ersetzt (aktuell nur die konkret beobachteten Fälle, siehe
  `KNOWN_SYMBOL_REPLACEMENTS` in `markdown_utils.py`).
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
  uv run studienbrief2md.py --prune-images data/cli/output/<pdf-name>/<pdf-name>.md
  # oder gleichwertig: den Dokumentordner angeben
  uv run studienbrief2md.py --prune-images data/cli/output/<pdf-name>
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
- `data/` (CLI-Eingabe/-Ausgabe und Web-Daten) ist in `.gitignore`
  ausgeschlossen, da Studienbriefe in der Regel urheberrechtlich geschützt sind.

## Bilder als Text (optional)

Mit `--describe-images` ersetzt ein Vision-Modell jede Bildverknüpfung im
Markdown durch einen Textblock (Kopfzeile mit Abbildungsnummer, Seite und
Dateiname des Originalbilds, dann TYP, KERNAUSSAGE, BESCHREIBUNG,
TEXT_IM_BILD, DATEN, FRAGBARE_FAKTEN; ohne Leerzeilen). Die Bilddateien
bleiben als Rückverweis im Ausgabeordner liegen. Anforderungen und Prompt:
`tasks/bildumwandlung.md`.

```bash
# bei der Konvertierung
uv run studienbrief2md.py --describe-images data/cli/input/<name>.pdf
# nachträglich auf bereits konvertiertem Markdown (Datei oder Ausgabeordner)
uv run studienbrief2md.py --describe-images data/cli/output/<name>
# erst prüfen: Beschreibungen nur in <name>.image_descriptions.md sammeln
uv run studienbrief2md.py --review-descriptions data/cli/output/<name>
```

- **Modell**: OpenAI-kompatible API, Standard ist lokales Ollama
  (`http://localhost:11434/v1`, Modell `gemma4:12b`). Änderbar über
  `--vision-model`, `--vision-base-url`, `--vision-api-key` oder die
  Umgebungsvariablen `VISION_MODEL`, `VISION_BASE_URL`, `VISION_API_KEY`.
  Kleine Modelle halluzinieren bei Diagrammen gelegentlich - ein größeres
  Vision-Modell lohnt sich, und der Prüfmodus ist empfehlenswert.
- **Prüfmodus**: `--review-descriptions` ändert das Markdown nicht. Korrekturen
  trägst du im Feld `text` der Datei `<name>.image_descriptions.json` ein;
  der nächste Lauf mit `--describe-images` übernimmt sie aus dem Cache.
- **Cache**: pro Bild-Hash + Modell + Prompt in `<name>.image_descriptions.json`.
- **Fehler**: Schlägt ein Aufruf fehl, bleibt die Bildverknüpfung mit Kopfzeile
  und `BESCHREIBUNG: nicht erzeugt` stehen; Liste in `<name>.failed_images.txt`.
  Ein erneuter Lauf versucht nur diese Bilder noch einmal.
- **Relevanz**: Das Modell entscheidet zuerst, ob ein Bild Lerninhalt trägt
  (daraus ließe sich eine Prüfungsfrage ableiten). Dekoration - Logos, Avatare,
  Cliparts, Stockfotos ohne Information, sehr kleine Bilder - wird durch
  den unsichtbaren Kommentar `<!-- Dekoratives Bild entfernt: datei.png -->` ersetzt (ältere
  Dokumente haben noch `[Dekoratives Bild entfernt]`). Die Entscheidung ist modellabhängig;
  im Prüfmodus (`<name>.image_descriptions.md`) steht sie am Ende nachvollziehbar.
- **Symbole als Marker**: Piktogramme, die einen Abschnittstyp markieren (ein „Q"
  in einer Sprechblase, eine Hantel, eine Glühbirne), werden nicht verworfen,
  sondern als Typ erkannt (Frage, Übung, Merke, Hinweis, Beispiel, Definition,
  Lernziel, Zusammenfassung, Achtung, Tipp) und dem folgenden Absatz vorangestellt:
  `**Frage:** Was versteht man unter ...?`. Folgt eine Überschrift, Tabelle,
  Liste oder ein Bild, steht der Marker allein in einer Zeile; nennt der Text den
  Typ schon selbst („Übung 16"), entfällt der Marker. Es wird angenommen, dass das
  Symbol vor dem Absatz steht, zu dem es gehört.
- **OCR-Hinweis** (`--ocr-model glm-ocr` bzw. `OCR_MODEL`; ohne Angabe wird automatisch ein in Ollama
  installiertes Modell mit „ocr" im Namen genutzt, abschaltbar mit `--no-ocr`, im Web unter
  *Einstellungen* „kein OCR"): Ein
  OCR-Modell liest Text und Tabellen im Bild (Tabellen werden von HTML nach
  Markdown umgewandelt) und gibt das Ergebnis dem Vision-Modell als Hinweis für
  `TEXT_IM_BILD` und `DATEN`. Unbrauchbare Ausgaben (leer, überwiegend
  Nicht-Lateinisch, wie sie `glm-ocr` bei Icons ohne Text erfindet) werden
  verworfen. OCR läuft immer über die lokale Ollama-Adresse (`OCR_BASE_URL`),
  auch wenn das Vision-Modell extern ist. In der Web-Oberfläche unter
  *Einstellungen > Bildbeschreibung* wählbar.
- **Prüfhinweise** (`src/image_checks.py`): Die Beschreibung wird gegen den OCR-Text geprüft.
  Begriffe aus `TEXT_IM_BILD`/`DATEN`, die dort nirgends vorkommen (auch nicht mit Lesefehler
  oder Trennstrich), sowie abgebrochene OCR oder fehlender Text bei Tabellen und Diagrammen
  ergeben einen Hinweis „Zu prüfen" (CLI-Ausgabe, Prüfdatei, Qualitätsübersicht in der
  Bibliothek mit Seite und Grund). Der Text wird dabei nicht verändert.
- **Zweiter Versuch in Kacheln** (`--no-tiles` schaltet ihn ab): Ist die Beschreibung eines
  Bildes unsicher und das Bild größer als 1200 px (lange Kante), wird es einmal in bis zu
  6 überlappende Kacheln zerlegt (ca. 1000 px). Jede Kachel wird einzeln gelesen (mit OCR-Modell
  auch per OCR); `TEXT_IM_BILD` und `DATEN` der Beschreibung werden daraus neu aufgebaut,
  Typ, Kernaussage, Beschreibung und Fakten bleiben aus der Gesamtansicht. Übernommen wird das
  Ergebnis nur, wenn es weniger Prüfhinweise bzw. weniger unbelegte Begriffe hat; sonst bleibt
  die erste Beschreibung. Der Versuch wird je Bild nur einmal gemacht und im Cache vermerkt
  (`tiles`). „Bilder neu beschreiben" wendet ihn auch auf Bilder an, die schon im Cache liegen
  und als unsicher markiert sind. Kosten: je Kachel ein Modellaufruf, nur bei unsicheren Bildern.
  Von Hand bearbeitete Beschreibungen werden nie ersetzt.
- **Datenschutz**: Bei einer nicht-lokalen `base_url` werden die Bilder an den
  Anbieter übertragen; das Tool warnt beim Start.
- **Web-Oberfläche**: Beim Upload steht „Bilder als Text beschreiben" als Auswahl
  (Nein / Lokal (Ollama) / Extern). Unter *Einstellungen > Bildbeschreibung* wird
  das Ollama-Modell aus den installierten Vision-Modellen gewählt (Liste wird live
  von Ollama abgefragt) und optional ein externes OpenAI-kompatibles Modell
  (URL, Modellname, API-Key) hinterlegt. Ist das gewählte Ollama-Modell nicht
  mehr installiert, erscheint eine Warnung, der Upload mit lokaler Beschreibung
  wird abgelehnt und bereits wartende Dokumente brechen mit einer Fehlermeldung
  ab (Button „Erneut versuchen" nach Neuwahl des Modells). Der API-Key liegt
  unverschlüsselt in `data/web/library.db`.
- Beschriebene Bilder werden in der Vorschau der Web-Oberfläche weiterhin über dem
  Beschreibungsblock angezeigt. `--prune-images` und „Bilder aufräumen" behalten
  Bilder, die in einer Kopfzeile (`Quelle: <Dateiname>`) genannt werden.

## Web-Oberfläche

Alternative zur CLI: eine lokale Flask-Seite zum Hochladen, Konvertieren,
Verschlagworten, Vorschauen, Bearbeiten und Herunterladen von Studienbriefen.

```bash
uv run webapp.py
```

Alternativ über die Startskripte (führen auch `uv sync` aus):

```powershell
.\start-web.ps1      # Windows PowerShell
```

```bash
./start-web.sh       # Linux/macOS
```

Danach `http://127.0.0.1:5050` im Browser öffnen. Läuft rein lokal ohne
Login. Eigene Daten liegen unter `data/web/` (Datenbank, Uploads, Ausgabe) -
unabhängig von `data/cli/`, sodass sich CLI und Web-Oberfläche nicht in die
Quere kommen.

- **Hochladen & Konvertieren**: eine oder mehrere PDFs auswählen, optional
  Keywords und Blockgröße angeben, Konvertierung starten. Hochgeladene PDFs
  werden sequenziell (ein Dokument nach dem anderen) im Hintergrund
  konvertiert; die Übersichtsseite zeigt den Status live an (Wartet/Wird
  konvertiert/Pausiert/Fertig/Fehler) und meldet sich, sobald ein Dokument fertig
  ist, ohne dass die Seite neu geladen werden muss.
- **Pausieren und Fortsetzen:** Wartende oder laufende Konvertierungen haben den
  Knopf „Pausieren". Wartende Dokumente sind sofort pausiert. Bei einem laufenden
  hält die Konvertierung erst nach dem aktuellen Block bzw. Bild an (bei OCR-lastigen
  Seiten bis zu etwa einer Minute); bis dahin zeigt die Bibliothek sofort „Wird
  pausiert …", einen Hinweis und den gesperrten Knopf „Pausieren läuft …". Danach
  steht das Dokument auf „Pausiert", und „Fortsetzen" macht bei den fertigen
  Blöcken und bereits beschriebenen Bildern weiter. Ein pausiertes Dokument blockiert
  die Warteschlange nicht, und der Zustand übersteht einen Neustart des Servers.
  Nicht pausierbar sind „Bilder neu beschreiben" und die Nachbearbeitung nach der
  Bildstufe.
- **Bibliothek**: alle Dokumente mit Status, Keywords (nachträglich
  bearbeitbar) und Dokument-ID; Filter nach Keyword.
- **Vorschau**: zeigt das fertige Dokument als gerenderte Markdown-Seite
  (Tabellen, Bilder, Formatierung) statt als Rohtext.
- **Bearbeiten**: rohes Markdown eines fertigen Dokuments direkt im Browser
  bearbeiten - z. B. um einzelne Texte (etwa eine persönliche
  Dozenten-Beschreibung) oder Bildzeilen zu entfernen. Das Speichern löscht
  keine Bilder. Nicht mehr verwendete Bilddateien (z. B. als dekorativ entfernte)
  löscht erst „Bilder aufräumen" in der Bibliothek: Die Seite zeigt vorher Anzahl,
  Größe und Beispiele, gelöscht wird nach Bestätigung (dieselbe Logik wie
  `--prune-images`, siehe oben). Bilder, die gelöscht wurden, lassen sich nicht mehr
  mit „Wieder beschreiben" zurückholen.
- **Laufzeit-Log:** Das Konsolen-Log nennt je Block die Dauer („Block 12/44 fertig in 38 s"),
  je Bild die Dauer ab 1 s (`ok [27 s]`), alle 25 Bilder den Speicher und am Ende der
  Bildstufe die Gesamtzeit. Der Speicher (Prozess und freier Systemspeicher) erscheint nur,
  wenn `psutil` installiert ist (kommt über `accelerate` als indirekte Abhängigkeit mit). So lässt sich bei
  großen Dokumenten prüfen, ob die Zeit je Block/Bild steigt oder der Speicher knapp wird.
- **Download**: als ZIP (Markdown + Bilder) oder als reine `.md`-Datei.
- **Speicherverbrauch**: Die Bibliothek zeigt über der Tabelle den Gesamtverbrauch von
  `data/web/` und den freien Platz auf dem Laufwerk, in der Spalte „Speicher" die Größe
  je Dokument (hochgeladene PDF + Ausgabe). Der Tooltip schlüsselt auf: PDF, Bilder und
  Zwischenstand (`chunks_md`), Ergebnis (Markdown, Sicherung, Cache). Die Werte werden
  30 Sekunden zwischengespeichert, Löschen und „Bilder aufräumen" aktualisieren sie sofort.
  `data/cli/` wird nicht mitgezählt. Platz schaffen: Dokumente löschen oder „Bilder aufräumen".
- **Löschen**: entfernt ein Dokument samt hochgeladener PDF und
  Konvertierungsergebnis wieder aus der Bibliothek.
- **Fortschritt und Qualität:** Während der Konvertierung zeigt die Bibliothek
  „Block 3/17" bzw. „Bild 5/40" mit Balken; fertige Dokumente haben eine
  aufklappbare Qualitätszeile.
- **Seitenvergleich** (`/documents/<id>/compare`): links die PDF-Seite, rechts das
  Markdown dieser Seite (Pfeiltasten blättern). Unter den Spalten lässt sich das Markdown der
  Seite bearbeiten („Seite speichern“): Ersetzt wird nur der Abschnitt zwischen den
  Seitenkommentaren dieser Seite, alle anderen Seiten und die Block-Grenzen bleiben unverändert.
  Bei jedem Bild mit bearbeitbarer Beschreibung steht oben rechts ein kleines (×), das es nach
  Rückfrage als dekorativ entfernt (wiederherstellbar). „Als irrelevant leeren“ löscht den Inhalt der Seite im gesamten Dokument; der Seitenkommentar
  bleibt stehen, die Seite zeigt den Status „Irrelevant“, und der entfernte Text wird in
  `<name>.irrelevant_pages.json` zwischengespeichert (nicht im ZIP-Download). „Inhalt
  wiederherstellen“ setzt ihn an dieselbe Stelle zurück. Wird die Seite von Hand neu befüllt,
  entfällt der Status und die Sicherung. Ein vollständiges „Bilder neu beschreiben“ ersetzt
  das ganze Markdown und damit auch geleerte Seiten.
- **Einstellungen** (`/settings`): globale, case-insensitive Lösch-Begriffe
  (z. B. Namen, E-Mail-Adressen) hinterlegen, die bei jeder künftigen
  Konvertierung automatisch aus dem erzeugten Markdown entfernt werden -
  Bildzeilen bleiben dabei unangetastet, damit Bildverweise nicht brechen.
  Gilt nur für neu gestartete Konvertierungen; bereits fertige Dokumente
  lassen sich stattdessen über "Bearbeiten" von Hand anpassen.

## Überschriftenebenen

Docling liefert die Ebenen unzuverlässig (meist alles `##`). Nach der
Konvertierung werden sie automatisch korrigiert (`src/headings.py`), die
Ebene 1 bleibt dem Dokumenttitel vorbehalten:

1. **PDF-Lesezeichen**, aber nur, wenn sie eine echte Gliederung enthalten. Bei
   den Studienbriefen sind sie meist Folientitel („Slide 12", „Folie 5: ...")
   und werden dann ignoriert.
2. **Nummerierung** in der Überschrift: `2.1 Titel` wird zu `###`, `2` zu `##`.
3. **Kontext**: Nicht nummerierte Überschriften (Folientitel) werden eine Ebene
   unter die letzte nummerierte Überschrift gesetzt. Nummerierte Überschriften,
   die als Lauf von drei oder mehr direkt hintereinander stehen (Inhaltsverzeichnis),
   zählen dabei nicht als Kapitel. Enthält ein Dokument keine verwertbare
   Nummerierung, bleibt es unverändert.

## Tabellen und Formeln

- **Tabellen aus Bildern:** Erkennt das Vision-Modell ein Bild als Tabelle
  (`TYP: Tabelle`), steht im Markdown statt des Beschreibungsblocks eine echte
  Tabelle, davor die Zeile `<!-- Tabelle aus Bild [Seite N · Quelle: datei.png] -->`.
  Grundlage ist `DATEN` des Modells, sonst die OCR-Tabelle. Das Feld `table`
  im Cache (`<name>.image_descriptions.json`) lässt sich von Hand korrigieren.
  Abschalten mit `--no-image-tables`.
- **Bilder neu beschreiben:** Die Bibliothek hat pro fertigem Dokument den Knopf
  „Bilder neu beschreiben". Er wiederholt nur die Bildstufe mit den aktuellen
  Einstellungen (z. B. nach Wechsel des Vision- oder OCR-Modells), ohne neuen
  Upload. Grundlage ist die Sicherung `<name>.image_links.md` (Markdown mit
  Bildverknüpfungen, entsteht beim Beschreiben). Unveränderte Bilder kommen aus
  dem Cache. Manuelle Änderungen am Markdown gehen dabei verloren; schlägt der
  Lauf fehl, bleibt der alte Stand. Dokumente, die vor dieser Funktion
  konvertiert wurden, haben keine Sicherung und müssen einmal neu hochgeladen werden.
- **Beschreibung bearbeiten:** Im Seitenvergleich stehen unter der Seite die Beschreibungen
  der Bilder (und ggf. deren Tabellen) als Textfelder. „Speichern" schreibt die Änderung in den
  Cache und ersetzt im Markdown nur die Seite des Bildes (neu aufgebaut aus `<name>.image_links.md`, ohne
  Modellaufruf). Alle anderen Seiten, auch von Hand bearbeitete, bleiben unverändert. Von Hand
  bearbeitete Beschreibungen werden nicht mehr gegen die OCR geprüft. Fehlt für ein anderes Bild
  der Cache-Eintrag zur aktuellen Einstellung (Modell inzwischen gewechselt), bleibt das Markdown
  unverändert; dann zuerst „Bilder neu beschreiben" ausführen. Nur für Dokumente mit Sicherung.
  Mit „Als dekorativ markieren" wird ein Bild aus dem Markdown entfernt (Cache-Eintrag `DEKORATIV`).
  Solche Bilder stehen auf der Seite unter „Als dekorativ entfernte Bilder"; „Wieder beschreiben"
  heißt dann „Wiederherstellen“ und setzt die beim Markieren gesicherte Beschreibung ohne
  Modellaufruf wieder ein (nur diese Seite). Hat das Modell das Bild selbst als dekorativ
  eingestuft, ist nichts gesichert; dann verwirft „Wieder beschreiben“ den Eintrag und
  beschreibt das Bild im Hintergrund neu (das Modell kann es erneut als dekorativ einstufen).
- **Tabellen über Seiten:** Wiederholt eine Tabelle an der Seiten-/Blockgrenze
  ihre Kopfzeile, werden die Teile zusammengeführt. Sonst bleiben sie getrennt.
- **Formeln:** Docling erkennt Formeln als LaTeX (`$...$`, `$$...$$`). Ziffernlücken
  werden bereinigt, nicht erkannte Formeln melden eine Warnung. Die Web-Vorschau
  stellt sie als MathML dar (`src/webapp/math.py`).

Bereits konvertierte Dokumente müssen neu konvertiert werden, damit das greift.

## Grafikbereiche ohne Text

Tabellen oder Diagramme, die als Vektorzeichnung oder mit in Kurven umgewandelter
Schrift in die PDF eingefügt wurden (typisch: aus Excel/PowerPoint), haben weder
Textlayer noch Bitmap - Docling übersieht sie, die Seite wirkt leer. Nach jeder
Block-Konvertierung (`src/vector_regions.py`) wird deshalb jede Seite gerendert,
Text und erkannte Bilder werden ausgeblendet, und zusammenhängende Restflächen mit
sichtbarem Inhalt werden als Bild (`vector_pNNN_N.png`) ans Seitenende gesetzt.
Ebenso werden eingebettete Bitmaps übernommen, die Docling nicht als Bild erkannt hat (z. B. eine
als helles Bild eingefügte Tabelle oder Formel). Mit `--describe-images` wird daraus z. B. eine echte Markdown-Tabelle. Hervorgehobene
Textzeilen (Farbbalken im Inhaltsverzeichnis), Rahmenlinien sowie Kopf- und Fußbereich
werden ignoriert. Abschalten mit `--no-vector-regions`; die Qualitätsübersicht nennt die Anzahl.

## Scans und OCR

Hat ein Block kaum auswählbaren Text (weniger als 40 Zeichen pro Seite im
Schnitt), wird er automatisch mit OCR konvertiert. Genutzt wird Tesseract
(Sprachen `deu`, `eng`), wenn es im PATH liegt, sonst Doclings Standard-OCR
(RapidOCR; erkennt Deutsch ohne Tesseract weniger sauber, z. B. fehlende
Leerzeichen). Abschalten mit `--no-auto-ocr`. Die Qualitätsübersicht vermerkt
OCR-Blöcke.

## Bildunterschriften

Doclings Verknüpfung zwischen Bild und Bildunterschrift steht als Alt-Text in
der Bildzeile (`![Abbildung 1.2 Titel](pfad)`) und wird bei der Bildbeschreibung
bevorzugt; ohne Verknüpfung gilt die Textsuche in den Nachbarzeilen.

## Qualitätsübersicht

Jede Konvertierung schreibt `<name>.quality.json`: Seiten ohne Text, Zahl der
Tabellen und Bilder, Audit-Funde (`.page_audit.txt`), fehlgeschlagene Blöcke und
Bilder, nicht erkannte Formeln, OCR-Blöcke. Die CLI gibt Auffälligkeiten als
„Qualität: ..." aus, die Bibliothek zeigt sie unter dem Status.

## Tests

```
uv run pytest
```

Die Tests liegen in `tests/` und nutzen nur synthetische Daten (kleine
Markdown-Ausschnitte, selbst erzeugte Mini-PDFs, ein Fake-Vision-Modell).

Abschalten der Überschriftenkorrektur mit `--keep-heading-levels`. Nachträglich auf ein fertiges Markdown
(ohne Lesezeichen): `uv run studienbrief2md.py --fix-headings data/cli/output/<name>`.

## Projektstruktur

Eine ausführliche Beschreibung der Anforderungen, Architektur und Datenformate steht in
[docs/SPEZIFIKATION.md](docs/SPEZIFIKATION.md).

```
tests/                  # pytest-Regressionstests (uv run pytest)
studienbrief2md.py    # CLI-Einstiegspunkt (uv run studienbrief2md.py ...)
webapp.py              # Web-Einstiegspunkt (uv run webapp.py)
src/
  cli.py              # Argumente, Haupt-Ablauf pro PDF (convert_pdf)
  pdf_chunks.py        # PDF in Block-PDFs aufteilen
  converter.py          # Docling-Konfiguration, Block-Konvertierung, Bildpositionen
  boilerplate.py         # Erkennung/Entfernung wiederkehrender Kopf-/Fußzeilen
  headings.py             # Überschriftenebenen korrigieren (Lesezeichen, Nummerierung, Kontext)
  vector_regions.py        # Grafikbereiche ohne Text/Bild finden und als Bild sichern
  image_checks.py          # Prüfung der Beschreibung gegen OCR, OCR-Modell-Auswahl
  quality.py               # Qualitäts-Kennzahlen pro Dokument
  image_describe.py        # Bilder als Text: Vision-Modell, OCR-Hinweis, Symbol-Marker
  markdown_utils.py       # Markdown-Bereinigung, Block-Marker, Tabellen-Merge, Formel-Bereinigung
  webapp/               # Flask-App (siehe Abschnitt "Web-Oberfläche")
    __init__.py           # create_app(): DB-Init, Worker-Start, Blueprint
    db.py                  # SQLite-Metadaten (Dokumente, Keywords, Lösch-Begriffe)
    jobs.py                 # Konvertierungs-Queue + Hintergrund-Worker
    math.py                   # LaTeX-Formeln als MathML für die Vorschau
    redaction.py             # Globale Lösch-Begriffe aus dem Markdown entfernen
    routes.py                 # Views (Upload, Liste, Vorschau, Bearbeiten, Download, Einstellungen)
    templates/                 # Jinja-Templates (Bibliothek, Vorschau, Bearbeiten, Einstellungen)
    static/                     # CSS + JS (Status-Polling/Fertig-Meldung)
```

`studienbrief2md.py` und `webapp.py` fügen `src/` vorne in `sys.path` ein
und importieren von dort - `src/` ist kein eigenständig installiertes
Package, sondern wird nur zur Laufzeit auf den Modulsuchpfad gelegt.
