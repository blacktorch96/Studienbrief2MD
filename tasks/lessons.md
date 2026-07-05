# Lessons Learned – studienbrief2md

Gesammelte Erkenntnisse aus der Entwicklung des Docling-basierten
PDF-zu-Markdown-Konverters. Fokus: Docling-Eigenheiten, die nicht offensichtlich
sind, und die Denkweise, mit der sie gefunden/behoben wurden.

## Docling-Eigenheiten (Ursache & Workaround)

### 1. Tabellenzahlen verlieren die Tausendertrennung
Docling rendert Tabellen intern über `tabulate()`, das Zellinhalte standardmäßig
als Zahl parst. `"200.000"` (deutsche Tausendertrennung) wird dabei als Float
`200.0` gelesen und zu `"200"` verkürzt. Betroffen sind nur "rund" wirkende
Zahlen ohne Komma – Beträge wie `"1.800.000,00"` sind zufällig kein gültiges
Float-Format und blieben unangetastet. Das erklärte das "manchmal" im
ursprünglichen Bug-Report.
**Fix**: `tabulate` bietet `disable_numparse=True`, Docling ruft es aber ohne
dieses Flag auf. Wir patchen die von Docling intern importierte
`tabulate`-Funktion beim Modul-Import fest auf `disable_numparse=True`
(`src/converter.py`).
**Lektion**: Wenn eine Bibliothek über eine dritte Bibliothek intern Text
formatiert, lohnt sich ein Blick in deren Quellcode (`site-packages/...`) statt
nur die öffentliche API zu vermuten. Der Bug lag nicht bei uns oder direkt bei
Docling, sondern in einer Zwischenschicht.

### 2. Buchstaben-Unterlisten (a, b, c ...) werden flach exportiert
Markdown/CommonMark kennt keine Buchstaben-Listensyntax. Docling exportiert
`a)`, `b)`, `c)` daher immer als `- a)`, `- b)` – flache Aufzählungspunkte ohne
Verschachtelung, auch wenn sie eigentlich Unterpunkte einer nummerierten
Aufgabe sind.
**Fix**: Nur `- N)` (rein numerisch) wird zu echter Markdown-Ordnungszahl
`N)` konvertiert. Buchstabenläufe, die *direkt* auf einen solchen nummerierten
Punkt folgen, werden stattdessen eingerückt, damit sie als verschachtelte
Unterliste gerendert werden (`nest_lettered_sublists` in
`src/markdown_utils.py`). Freistehende Buchstabenlisten (kein nummerierter
Elternpunkt) bleiben unverändert, weil im Fließtext oft per Buchstabe auf
einzelne Punkte verwiesen wird ("wie unter c) beschrieben") – ein Umnummerieren
hätte diese Referenzen gebrochen.
**Lektion**: Nicht jede Formatierungslücke lässt sich (oder sollte man) schließen.
Wo Markdown keine Entsprechung hat, ist "möglichst nah am Original, ohne
Referenzen zu brechen" manchmal die einzig sinnvolle Option.

### 3. Docling splittet gelegentlich ein Wort in zwei Elemente
Bei einer ungewöhnlichen Lücke zwischen zwei Textläufen im PDF (z. B.
"Waren" / "rohertrag" statt "Warenrohertrag") erzeugt Docling zwei separate
Dokument-Elemente mit unterschiedlichem Typ (`list_item` + `text`), obwohl
beide auf derselben Zeile lückenlos aneinanderstoßen.
**Fix**: Vor dem Markdown-Export werden Text-Elemente zusammengeführt, deren
Bounding-Boxen auf derselben Seite/Zeile liegen und praktisch ohne Lücke
aneinanderstoßen (`_merge_split_text_fragments` in `src/converter.py`, nutzt
Docligs `delete_items()`-API). `TableItem` hat kein `.text`-Attribut und ist
dadurch automatisch ausgeschlossen – keine Gefahr für Tabellenzellen.
**Lektion**: Docling liefert die Positionsdaten (`item.prov[0].bbox`) für so
gut wie jedes Element. Wo Text-Heuristiken riskant/mehrdeutig wären, ist ein
Blick auf die Geometrie oft die robustere Signalquelle.

### 4. Text auf farbigen Badges/Icons kann komplett verworfen werden
Steht echter, auswählbarer PDF-Text auf einem farbigen Kasten/Badge (z. B. ein
Label neben einem Icon: "Übung 16" neben einem Hantel-Icon), klassifiziert
Docligs Layout-Modell das gelegentlich als eine zusammenhängende Bild-Region.
Da OCR bei uns bewusst deaktiviert ist (digitale PDFs, kein Scan), wird dieser
Text nicht als eigenes Textelement übernommen – er ist im exportierten
Markdown schlicht nicht vorhanden, auch nicht "versteckt" in einem Bild.
Betrifft auch größere Elemente wie ganze Organigramme mit vielen Textlabels,
wenn diese als ein Bild gerendert werden.
**Kein Fix, sondern ein Audit**: Volle Rekonstruktion (Abgleich mit pypdf-Text
und automatisches Einfügen) wurde als zu riskant bewertet (Gefahr von
Dopplungen/Fehlplatzierungen). Stattdessen: `audit_page_text_coverage` in
`src/converter.py` vergleicht pro Seite die pypdf-Rohextraktion mit dem
bereinigten Endergebnis und schreibt `<pdf-name>.page_audit.txt`, wenn Wörter
zu fehlen scheinen – nur ein Hinweis zur manuellen Prüfung, kein automatischer
Eingriff.
**Lektion**: Nicht jedes Problem sollte automatisch "repariert" werden. Wenn
die sichere Lösung (Nichts tun) und die vollständige Lösung (Rekonstruktion)
beide unbefriedigend sind, ist eine Warnung mit Beweislage oft der bessere
Mittelweg als eine riskante Automatik.

### 4a. Nachtrag: Der Audit selbst hatte einen Fehlalarm-Filter, der echte Funde verschluckte
Erste Version von `audit_page_text_coverage` filterte Wörter heraus, die auf
≥3 verschiedenen Seiten als "fehlend" auftauchten (Annahme: das sei eine
systematische Docling-Lücke wie die Kopf-/Fußzeile). Fund beim Praxiseinsatz:
Das Wort "übung" (aus "Übung 16") kommt im Dokument als Badge-Label auf 14
verschiedenen Seiten vor – der Filter hat es deshalb komplett unterdrückt,
*einschließlich* des ursprünglichen "Übung 16"-Falls, für den das Audit
eigentlich gebaut wurde. Eine reine Häufigkeits-Heuristik konnte nicht
zwischen "eine wirklich wiederkehrende Kopf-/Fußzeile" und "derselbe
Label-Text taucht mehrfach unabhängig voneinander als je eigener Fund auf"
unterscheiden.
**Fix**: Statt Häufigkeit wird jetzt gegen die bereits von
`boilerplate.find_boilerplate` *bestätigten* Kopf-/Fußzeilen-Zeilen
abgeglichen (Teilstring-Suche in einem aus diesen Zeilen gebildeten Blob) –
eine Information, die ohnehin schon zuverlässig vorliegt (siehe Punkt 6),
statt sie über eine zweite, ungenauere Heuristik zu erraten. Dabei zeigte
sich ein zweiter, verwandter Fehler: pypdf reiht auch zwei separate,
benachbarte Boilerplate-*Zeilen* (z. B. "...Kostenrechnung" und
"WS 2025/26") gelegentlich ohne Leerzeichen aneinander
("KostenrechnungWS") – der Blob wird deshalb zusätzlich aus allen
paarweisen Kombinationen der Boilerplate-Zeilen gebildet, nicht nur aus den
Einzelzeilen.
**Lektion**: Ein Filter, der auf reiner Wiederholungshäufigkeit beruht, kann
nicht unterscheiden *warum* etwas wiederkehrt. Sobald eine zuverlässigere,
bereits vorhandene Informationsquelle existiert (hier: die schon validierte
Boilerplate-Erkennung), sollte die genutzt werden statt eine neue,
unabhängige Heuristik mit eigenen blinden Flecken zu bauen. Und: ein Audit,
der automatisiert filtert, braucht seinerseits Tests gegen den Fall, für den
er ursprünglich gebaut wurde – sonst merkt man nicht, wenn eine spätere
Verfeinerung genau diesen Fall wieder kaputt macht.

### 4b. Nachtrag: Lokale laufende Abschnittstitel sind ein drittes, eigenes Muster
Am vollständigen 131-Seiten-Dokument zeigte sich: von 131 Seiten waren 77
audit-auffällig – deutlich mehr als in den kleineren Testausschnitten (8-24
Seiten) zu vermuten war. Analyse der vollen Liste ergab: Die allermeisten
waren *keine* Einzelfälle wie "Übung 16", sondern ein drittes Muster –
lokale, auf einen Themenblock begrenzte laufende Abschnittstitel (z. B.
"Übersicht Rechnungswesen" auf 6 aufeinanderfolgenden Seiten,
"Organisationsstruktur" auf 5), die Docling innerhalb dieses Blocks
inkonsistent erfasst. Da sie nie die *dokumentweite* Boilerplate-Schwelle
(Punkt 6) erreichen, blieben sie unerkannt.
**Fix**: Für jedes fehlende Wort werden die Seiten geclustert, auf denen es
fehlt (Lücke ≤ 3 Seiten zählt noch als selber Cluster). Ein Cluster ab 3
benachbarten Seiten gilt als laufender Titel und wird zu einer Notiz pro
Cluster verdichtet statt pro Seite einzeln aufzutauchen. Entscheidend für die
Abgrenzung zu "Übung" (das auf vielen, aber nicht benachbarten Seiten
auftaucht) ist *Nachbarschaft*, nicht reine Häufigkeit – das vermeidet den
unter 4a beschriebenen Fehler.
Zusätzlich, ausgelöst durch Nutzer-Feedback zu Seite 95 ("da wurde ein Bild
erstellt, das passt"): Seiten mit vielen fehlenden Wörtern, die zugleich ein
Bild enthalten, werden in eine dritte, ebenfalls niedrig priorisierte
Kategorie einsortiert ("vermutlich als Bild sichtbar") statt bei den
Einzelfunden.
**Ergebnis**: 77 flache Zeilen wurden zu 30 Einzelfunden (hohe Priorität) +
24 konsolidierten laufenden Titeln + 4 "vermutlich im Bild"-Hinweisen.
**Lektion**: Ein Audit an einem kleinen Ausschnitt zu validieren reicht nicht,
wenn das gesuchte Muster (hier: sektionslokale Wiederholung) erst bei
genügend Seiten sichtbar wird. Nutzer-Feedback zu einzelnen Fundstellen (statt
nur zur Gesamtzahl) war der Schlüssel, um das Muster zu erkennen, bevor eine
weitere Heuristik "geraten" werden musste.

### 4c. Nachtrag: Die eigentliche Ursache für "Übung 16" war ein anderer Mechanismus - und fixbar
Punkt 4 nahm an, der Badge-Text werde als Teil einer Bild-Region *verworfen*.
Ein gezielter Blick in den Docling-Element-Baum der Einzelseite (mit
`iterate_items(included_content_layers=...)`, also inklusive der normalerweise
ausgeblendeten Ebenen) zeigte: Der Text war nie weg. Docling hatte "Übung 16"
als `page_footer` klassifiziert und in den **Furniture-Content-Layer**
einsortiert - der Markdown-Export gibt aber nur den Body-Layer aus. Dabei lag
das Label bei ~16 % der Seitenhöhe, die echte Fußzeile bei ~2 %. Für
textreiche Diagramme (Organigramme etc.) bleibt die Erklärung aus Punkt 4
dagegen korrekt.
**Fix**: `_restore_stray_furniture` in `src/converter.py` hebt Furniture-Text,
der positionsmäßig gar nicht im Kopf-/Fußzeilenband liegt, vor dem Export
zurück in den Body. Die Bänder wurden am echten Dokument vermessen (alle 14
"Übung N"-Label-Positionen per pypdf-Visitor extrahiert): echte Fußzeile bei
2,4 %, tiefstes echtes Inhalts-Label bei 7 % → Fußzeilenband 5 %;
Seitenkopf bei 96,5 % → Kopfzeilenband 10 %. Zurückgeholte Elemente
durchlaufen anschließend normal die Boilerplate-Erkennung (Punkt 6) - würde
das Band also je zu eng geraten, fängt die dokumentweite
Wiederholungs-Erkennung echte Fußzeilen trotzdem noch ab.
**Ergebnis**: Alle 14 Übungs-Labels wieder im Dokument; Audit-Einzelfunde von
30 auf 16 gesunken, und mysteriöse Cluster wie "'2025' auf 69 Seiten fehlend"
verschwanden gleich mit (dieselben fehl-einsortierten Furniture-Elemente).
**Lektion**: "Der Text wird verworfen" und "der Text landet in einer Ebene,
die nicht exportiert wird" sehen im Endergebnis identisch aus, haben aber
völlig verschiedene Lösungen (Audit/Warnung vs. einfacher Layer-Fix). Erst
die Betrachtung *aller* Content-Layer im Element-Baum - nicht nur des
Standard-Exports - hat die beiden Fälle unterscheidbar gemacht. Bei
"Inhalt fehlt"-Bugs in Docling also immer zuerst prüfen, ob er in einem
anderen Layer liegt, bevor man ihn für verloren erklärt.

### 4d. Nachtrag: "Im Bild sichtbar" geometrisch statt über Wortzahl-Schwelle
Die Kategorie "vermutlich als Bild sichtbar" entschied zunächst grob: ≥ 8
fehlende Wörter + irgendein Bild auf der Seite → ganze Seite niedrig
priorisiert. Das war in beide Richtungen unscharf: echte Verluste auf
Diagramm-Seiten wurden mit versteckt, und Seiten mit wenigen
Diagramm-Labels blieben Einzelfunde. Jetzt wird die *Position* jedes
fehlenden Worts gegen die Docling-Bild-Bounding-Boxen geprüft (beide in
PDF-Punkten, Ursprung unten links) - ein Wort gilt nur als "im Bild", wenn
alle seine Vorkommen in einer Box liegen. Eine Seite kann dadurch beides
haben: Im-Bild-Hinweise *und* echte Einzelfunde außerhalb der Bilder.
**Stolperfalle pypdf**: Der erste Versuch holte die Wortpositionen aus
pypdfs `visitor_text`-Callback (`tm[4], tm[5]`). Für Text in bestimmten
Grafik-Kontexten liefert pypdf dort aber eine Null-Textmatrix - auf der
Bilanz-Seite hatten "Aktiva" und "Eigenkapital" echte Koordinaten,
"Finanzanlagen" und "Kasse" im selben Diagramm dagegen (0, 0). Auch die
cm-Matrix-Multiplikation half nicht (cm war die Identität). Erst der
Wechsel auf pdfplumber (`extract_words()`, echte Wort-Bounding-Boxen aus
pdfminer-Layout) lieferte durchgängig korrekte Positionen; pypdf bleibt
nur für den Fehlend-Abgleich zuständig (dessen Verklebe-Eigenheiten die
Blob-Logik bereits kennt).
**Verifikation**: Das gerenderte Diagramm-PNG selbst anschauen (nicht nur
Koordinaten vergleichen) - so fiel auf, dass 13 angeblich "außerhalb"
liegende Wörter sichtbar im Bild standen, was die Null-Matrix-Spur lieferte.
**Lektion**: Wenn eine Bibliothek Positionsdaten "irgendwie" liefert, den
Extremfall prüfen, bei dem sie versagen könnte (hier: Text in
Grafik-Containern) - und bei Geometrie-Abgleichen das tatsächliche
Rendering als Ground Truth heranziehen, nicht nur die Zahlen.

### 5. Gedruckte Seitenzahlen sind über Text-Heuristiken unzuverlässig
Erster Ansatz: Zeilen, die nur aus Ziffern bestehen, als Seitenzahl behandeln
und aus dem Fließtext entfernen. Fund beim Testen an echten Dokumenten:
Buchungsbeträge in Übungsaufgaben (z. B. "190", "238", "200") stehen ebenfalls
einzeln auf eigenen Zeilen und sind keine Seitenzahlen – eine reine
Text-Heuristik hätte echte Inhalte gelöscht.
**Fix**: Docling bietet `page_break_placeholder` beim Markdown-Export – ein
Platzhalter an *echten* Seitenumbrüchen, basierend auf der tatsächlichen
Seiten-Provenienz der Elemente, nicht auf Texterkennung. Jede Seite bekommt
damit einen `<!-- Seite N -->`-Kommentar mit der aus der eigenen
Block-Aufteilung berechneten echten Seitenzahl (`_mark_page_numbers` in
`src/converter.py`). Die gedruckte Seitenzahl wird nur entfernt, wenn sie als
eigene Zeile *exakt* mit dieser bekannten echten Seitenzahl übereinstimmt –
kein Raten anhand von Wertebereichen nötig.
**Lektion**: Wenn eine Bibliothek eine strukturierte Alternative zu einer
Text-Heuristik anbietet (hier: `page_break_placeholder`), lohnt sich die Suche
danach in den Docs/der Signatur, bevor man eine eigene (fehleranfällige)
Heuristik baut. Der erste Ansatz war naheliegend, aber grundsätzlich
unsicher – nicht nur ungenau tuning-bar.

### 6. Kopf-/Fußzeilen-Logos: exakter Bildvergleich funktioniert nicht
Docling schneidet ein und dasselbe Logo auf verschiedenen Seiten leicht
unterschiedlich zu (Sub-Pixel-Differenzen). Exakter Datei-Hash-Vergleich
erkennt dadurch nur einen Bruchteil der Vorkommen. Ein Zwischenversuch mit
Perceptual Hashing (fehlertoleranter Bildvergleich) war noch riskanter: Er hat
inhaltlich unterschiedliche Kapitel-Nummer-Badges ("2.2" vs. "2.3", gleiches
Farbschema) fälschlich als "gleiches Bild" erkannt.
**Fix**: Bilder werden über ihre auf die Seitengröße normierte *Position*
identifiziert, nicht über den Bildinhalt (`_position_bucket` in
`src/converter.py`). Ein Bild an (fast) derselben Position auf einem
Großteil der Blöcke gilt als Kopf-/Fußzeile. Entscheidend ist dabei die Anzahl
*unterschiedlicher Blöcke*, nicht die reine Trefferzahl – das unterscheidet
echte Kopf-/Fußzeilen (übers Dokument verteilt) von Diagrammen, die z. B.
durch Folienanimationen mehrfach *innerhalb eines* Themenblocks wiederkehren.
**Lektion**: Bei zwei fehlgeschlagenen Ansätzen (exakter Hash, Perceptual
Hash) hat sich gezeigt, dass "was zeigt das Bild" die falsche Frage war – "wo
auf der Seite sitzt es, und wie oft über das Dokument verteilt" war die
robuste Signalquelle. Positionsdaten schlagen Bildinhalt, wenn beide
verfügbar sind.

## Allgemeine Erkenntnisse zur Fehlersuche

- **Immer an echten Dokumenten testen, nicht an synthetischen Beispielen.**
  Mehrere der oben genannten Fehlannahmen (Seitenzahlen-Heuristik,
  Perceptual Hashing) wurden erst durch Tests an den tatsächlichen
  Studienbrief-PDFs als unsicher entlarvt – an einem Spielzeugbeispiel hätten
  sie funktioniert.
- **pypdf als Referenz-Extraktion nutzen, um Docling-Ergebnisse zu verifizieren.**
  Sowohl die Ursachenfindung für "Übung 16" als auch der finale Seiten-Audit
  beruhen darauf, Docligs Ausgabe gegen pypdfs rohe Textextraktion
  gegenzuprüfen. Docling ist nicht die einzige Quelle der Wahrheit.
- **Root-Cause vor Fix.** Bei "fehlt Seite 121 'Übung 16'" wurde zunächst
  visuell (gerenderter Seitenausschnitt), dann strukturell (Docling-Element-Baum)
  und schließlich positionsbasiert (pypdf-Koordinaten) nachgewiesen, *warum*
  der Text fehlt, bevor über einen Fix nachgedacht wurde.
- **Iteratives Schwellwert-Tuning gehört zum Prozess, nicht zum Scheitern.**
  Der Seiten-Audit brauchte drei Anläufe (Wortmengen-Vergleich → Teilstring-
  Abgleich → Filterung systematischer/wiederkehrender Lücken plus
  Ziffern-Wort-Artefakte), bis das Signal-Rausch-Verhältnis stimmte. Jede
  Iteration war durch konkrete Fehlalarme an echten Daten motiviert, nicht durch
  Vermutung.
- **Automatisieren vs. Warnen abwägen.** Wo eine automatische Korrektur hohes
  Risiko für stille Datenverfälschung hätte (Seitenzahlen-Löschung,
  Bild-Deduplizierung, fehlender Text), wurde bevorzugt: entweder ein
  strukturelles Signal nutzen, das keine Interpretation braucht
  (`page_break_placeholder`, Bounding-Boxen), oder nur warnen statt zu raten
  (Seiten-Audit).

## Architektur-Entscheidungen

- Root-Skript `studienbrief2md.py` und Package-Code `src/` dürfen nicht
  gleich heißen – ein Skript, das `import studienbrief2md` ausführt, würde
  sich sonst selbst importieren statt das eigentliche Package zu finden
  (Python setzt das Skript-Verzeichnis vor site-packages in `sys.path`).
  Gelöst durch flache Module direkt unter `src/` (kein Package-Name, der mit
  dem Root-Skript kollidiert) plus `sys.path.insert(0, "src")` im
  Root-Skript.
- Aufräumen (Löschen von Zwischendateien) passiert immer erst *nach* dem
  Schreiben des Gesamtdokuments – dadurch bleibt Resume bei abgebrochenen
  Läufen (Absturz, Ctrl+C) automatisch nutzbar, ohne dass das explizit
  synchronisiert werden muss.
- **Cache-Dateien nie mit abgeleiteten Daten überschreiben, wenn andere
  Cache-Dateien sich auf den Originalzustand beziehen.** Die Block-Markdowns
  wurden anfangs nach der Kopf-/Fußzeilen-Bereinigung *bereinigt*
  zurückgeschrieben – die Positions-Sidecar-Datei blieb aber auf den rohen
  Docling-Export ausgerichtet (Zuordnung Bildzeile↔Position rein über die
  Reihenfolge). Ein späterer Resume-Lauf strippte die bereits bereinigten
  Blöcke dann erneut gegen die volle Positionsliste: Die Zuordnung war
  verschoben, und *Inhaltsbilder* (u. a. ein Porträtfoto) wurden still
  entfernt – im betroffenen Dokument gingen so 114 von 206 Bildern verloren.
  Aufgefallen nur zufällig durch eine unabhängige Nutzerfrage zu MarkText.
  **Fix**: Block-Markdowns bleiben auf der Platte immer der rohe Export
  (Bereinigung nur im Speicher, bei jedem Lauf neu), plus Sicherheitsnetz in
  `strip_boilerplate`: Bei Anzahl-Mismatch zwischen Bildzeilen und
  Positionsliste werden lieber gar keine Bilder entfernt als die falschen.
  **Lektion**: Reihenfolge-basierte Zuordnungen zwischen zwei Dateien sind
  ein unsichtbarer Vertrag – wer eine der beiden Seiten verändert
  (auch "nur" durch eine Bereinigung), bricht ihn ohne Fehlermeldung. Solche
  Verträge entweder durch Schlüssel (z. B. Dateiname) ersetzen oder die
  veränderliche Seite gar nicht erst persistieren; zusätzlich die Invariante
  (gleiche Anzahl) zur Laufzeit prüfen statt sie stillschweigend anzunehmen.
