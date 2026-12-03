# Verbesserungsideen: Datenextraktion aus den PDFs

Status: `[x]` umgesetzt, `[ ]` offen.

## Inhalt, der verloren geht oder schlecht ankommt

- [x] **1. Text in Diagrammen per OCR holen.** Bilder werden (optional) durch ein
  OCR-Modell (z. B. `glm-ocr` in Ollama) gelesen; der erkannte Text und
  Tabellen (als Markdown) gehen als Hinweis an das Vision-Modell, damit
  `TEXT_IM_BILD` und `DATEN` wortgetreu werden. Siehe README, Abschnitt
  „Bilder als Text".
- [x] **2. Tabellen aus Bildern** (eingescannt oder als Grafik) per Vision-/OCR-Modell
  nach Markdown umwandeln. Bilder mit `TYP: Tabelle` werden durch eine echte
  Markdown-Tabelle ersetzt (Kommentarzeile `<!-- Tabelle aus Bild [...] -->`
  davor; Vorschau zeigt das Bild darüber). Quelle: `DATEN` des Vision-Modells,
  Rückfall OCR-Tabelle. Abschalten mit `--no-image-tables`.
- [x] **3. Formeln als LaTeX.** Doclings Formel-Erkennung war bereits aktiv;
  neu: Ziffernlücken (`1 0 0` -> `100`) werden bereinigt, nicht erkannte
  Formeln erzeugen eine Warnung. Die Vorschau rendert `$...$`/`$$...$$` als
  MathML (`latex2mathml`, serverseitig, ohne KaTeX/CDN).
- [x] **4. Tabellen über mehrere Seiten zusammenführen.** Nur wenn die Kopfzeile
  an der Seiten-/Blockgrenze wiederholt wird; die Marker wandern hinter die
  Tabelle. Tabellen ohne wiederholte Kopfzeile bleiben bewusst getrennt.

## Struktur

- [x] **5. Überschriftenebenen korrigieren** (Lesezeichen, Nummerierung,
  Kontext). Befund: Die PDF-Lesezeichen der Studienbriefe sind meist
  Folien-Titel („Slide 12", „Folie 5") und taugen nicht als Gliederung; die
  Lesezeichen werden nur genutzt, wenn sie eine echte Gliederung enthalten.
  Hauptsignal ist die Nummerierung der Überschriften („2.1 Titel"); nicht
  nummerierte Folientitel werden unter die letzte nummerierte Überschrift
  eingeordnet.
- [x] **6. Symbole als Typ-Marker statt Wegwerf-Bilder.** Symbole wie „Q" in einer
  Sprechblase oder ein Hantel-Icon werden vom Vision-Modell als Frage, Übung,
  Merke, Hinweis usw. erkannt und als `**Frage:**` vor den folgenden Absatz
  gesetzt, statt das Bild zu entfernen.
- [ ] **7. Bildunterschriften und Abbildungsnummern** direkt aus Doclings
  Caption-Elementen verknüpfen (robuster als die Textsuche in den
  Nachbarzeilen).

## Kontrolle und Nachvollziehbarkeit

- [ ] **8. Seitenweiser Vergleich** in der Web-Oberfläche: links die PDF-Seite,
  rechts das Markdown.
- [ ] **9. Qualitäts-Zusammenfassung pro Dokument**: Seiten ohne Text, Anzahl
  Tabellen und Bilder, Audit-Funde, fehlgeschlagene Bilder. Sichtbar in der
  Bibliothek.
- [ ] **10. Fortschrittsanzeige** „Block 3/17" in der Web-Oberfläche.

## Robustheit

- [ ] **11. Scan-Erkennung:** Hat eine PDF kaum auswählbaren Text, automatisch auf
  OCR umschalten statt ein leeres Ergebnis zu liefern.
- [ ] **12. Regressionstests** mit kleinen Ausschnitten aus den echten PDFs
  (Boilerplate, Audit, Bildrelevanz, Überschriften). Es gibt aktuell keine
  automatischen Tests.
