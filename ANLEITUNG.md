# meeting2txt – Anleitung

Lokaler Meeting-Recorder für Linux mit PySide6 und deutscher Offline-Transkription. Die Aufnahme läuft über PulseAudio oder die PulseAudio-Schnittstelle von PipeWire.

## Sprache auswählen

Öffne **⚙ → Sprache**, wähle **Deutsch** oder **English** und klicke auf **Speichern**. Die Auswahl gilt auch beim nächsten Start. Unter **Einstellungen → Hilfe** öffnet sich die Anleitung in der gewählten Sprache, auch offline. Die Spracherkennung verwendet in beiden Varianten das deutsche Sprachprofil.

## Installation auf Linux

Der Installer unterstützt Linux auf x86_64. Lade das `tar.gz` unter [GitHub Releases](https://github.com/g3orgs/meeting2txt/releases/latest) herunter und führe im entpackten Ordner aus:

```sh
bash install.sh
```

Der eigene App-Code ist unter Apache 2.0 lizenziert. Das standardmäßig geladene
deutsche Zeitstempelmodell VoxPopuli ist unter CC BY-NC 4.0 für nicht
kommerzielle Nutzung lizenziert. Details findest du unter **Einstellungen →
Version → Lizenzen** oder in den [Hinweisen zu Drittkomponenten](THIRD_PARTY_NOTICES.md#deutsch).

Das Skript zeigt jeden der acht Installationsschritte mit einer Nummer wie `[1/8]` sowie grüne, rote und gelbe Statuspunkte. Auch ohne Farbausgabe stehen **OK**, **FEHLER** und **HINWEIS** bei den Meldungen. Details stehen in `~/.local/share/meeting2txt/install.log` (oder unter `XDG_DATA_HOME`). Es installiert fehlende Systemprogramme über `apt`, `dnf` oder `pacman` und fragt nur dafür nach `sudo`. Fehlende FFmpeg-Funktionen versucht es über die passenden Distributionspakete zu ergänzen und prüft sie erneut. Es prüft Python 3.10 bis 3.13, `pactl`, `ffmpeg`/`ffplay`, PulseAudio-Eingabe und die Encoder für Opus, FLAC, MP3 und Ogg Vorbis. Bei einem ungeeigneten Python zeigt es gefundene Interpreter mit Pfad und Version sowie die Distribution an und schreibt diese Diagnose ins Installationsprotokoll. Falls der Paketmanager keine passende Version anbietet, lädt es über `curl` oder `wget` den offiziellen uv-Installer und richtet Python 3.12 unter `~/.local/share/meeting2txt/python` ein. Das System-Python bleibt dabei unverändert; die Dateien entfernt `uninstall.sh` wieder. Danach richtet es zwei getrennte Python-Umgebungen im Benutzerverzeichnis ein: PySide6 für die Oberfläche und WhisperX 3.8.6 mit CPU-PyTorch für die Transkription. Die Sprachmodelle werden erst beim ersten Programmstart angeboten. Für Python-Pakete und Modelle sollten mehrere Gigabyte Speicher und eine stabile Internetverbindung eingeplant werden. Auf anderen Distributionen kann das Skript vorhandene Systemprogramme nutzen; fehlen sie, zeigt es die benötigten Programme an.

Auch der Installer und der Deinstaller unterstützen beide Sprachen. In der Shell hat `MEETING2TXT_LANGUAGE` Vorrang vor der gespeicherten App-Sprache und der Systemsprache. Mit `MEETING2TXT_LANGUAGE=en bash install.sh --dry-run` siehst du die Installationsvorschau auf Englisch.

Vorab die Schritte anzeigen oder eine vorhandene Installation prüfen:

```sh
bash install.sh --dry-run
bash install.sh --check
```

Bei Updates über **Einstellungen → Version** werden die neuen Programmdateien
zuerst in einem separaten Ordner vorbereitet. Die App übernimmt die neue
Versionsnummer erst nach erfolgreicher Installationsprüfung.

Nach erfolgreicher Installation startet `~/.local/bin/meeting2txt` die App. Falls dieser Ordner nicht im `PATH` steht, den vollständigen Pfad verwenden. Bei Problemen zeigt `bash ~/.local/share/meeting2txt/app/install.sh --check` fehlende Komponenten; mit `bash ~/.local/share/meeting2txt/app/install.sh` kann die Einrichtung fortgesetzt werden (bei abweichendem `XDG_DATA_HOME` den Pfad anpassen). `bash start.sh` im Projektordner bleibt für die Entwicklung möglich.

Zum Entfernen erst `~/.local/share/meeting2txt/app/uninstall.sh --dry-run` ansehen und dann `~/.local/share/meeting2txt/app/uninstall.sh` ausführen. Die installierte Datei ist ausführbar. Auf einem Projektlaufwerk mit gesperrten Ausführungsrechten kann die Quelldatei weiterhin mit `bash uninstall.sh` gestartet werden. Das Skript zeigt alle betroffenen Pfade und verlangt die Eingabe des angezeigten Bestätigungsworts (auf Deutsch `DEINSTALLIEREN`, auf Englisch `UNINSTALL`). Es löscht App, Startlink, globale Einstellungen und die genau benannten Modellcaches, auch in einem über die Einstellungen gewählten Cache-Ordner. Mit `--keep-models` bleiben die Modellcaches erhalten; sie können auch von anderen Programmen verwendet werden. Projektordner mit Aufnahmen und Transkripten bleiben bestehen.

### Optionale Sprechererkennung

Beim ersten Start prüft die App die Basismodelle. Fehlen sie, bietet ein Dialog den Download an: Das Sprachmodell benötigt etwa **486 MB**, das deutsche Zeitstempelmodell etwa **378 MB**; kleinere Sprachdaten kommen hinzu. Bereits vorhandene Dateien werden weiterverwendet. Der Dialog zeigt geladene MB und MB/s. Mit **Später** lässt sich der Download überspringen und unter **Einstellungen → Modelle** nachholen. Nach dem Download läuft die normale Transkription lokal und offline. Dafür ist kein Konto und kein Token nötig.

**Sprecher unterscheiden** mit **WhisperX (lokal)** benötigt zusätzlich `pyannote/speaker-diarization-community-1`. Unter **Einstellungen → Modelle** werden die gefundenen Modellnamen und der Hugging-Face-Cache angezeigt. Der volle Snapshot-Pfad steht im Tooltip. Ein anderer Cache-Ordner kann gewählt und gescannt werden; nach dem Speichern nutzt ihn auch die Transkription. Der kleine Button **Modell einrichten …** im Transkriptfenster öffnet direkt diesen Bereich. Für das Sprechermodell müssen Benutzer mit einem eigenen Hugging-Face-Konto die [Modellbedingungen](https://huggingface.co/pyannote/speaker-diarization-community-1) annehmen, einen [Lesetoken erstellen](https://huggingface.co/settings/tokens) und ihn im Dialog eingeben. Die App lädt das Modell in den gewählten Cache und prüft es. Der Token wird nur für diesen Download verwendet und nicht in Einstellungen oder Befehlszeilen gespeichert. Die Labels **Ich** und **Gespräch** der getrennten Aufnahmespuren sind bereits ohne dieses Modell verfügbar.

## Transkription per API

Unter **Einstellungen → Transkription** aktivierst du per Radiobutton genau eine Quelle. Die Felder für den eigenen Server bleiben sichtbar und bearbeitbar. Speichern übernimmt die Auswahl für neue Aufträge.

- **Lokal · WhisperX** ist die Voreinstellung. Die Aufnahme bleibt auf dem Rechner.
- **OpenAI API · Cloud** bietet eine bearbeitbare Modellauswahl. Vorgabe ist `gpt-transcribe`; außerdem stehen die bisherigen GPT-4o-Transkriptionsmodelle, `whisper-1` und `gpt-4o-transcribe-diarize` zur Auswahl. Eigene Modell-IDs lassen sich eintragen. Hinterlege den API-Schlüssel unter **Einstellungen → Transkription**. Wenn das Feld leer ist, verwendet die App bei Bedarf `OPENAI_API_KEY` aus ihrer Startumgebung. Die Nutzung wird über das OpenAI-API-Konto abgerechnet.
- **Eigener Server · OpenAI-kompatibel** unterstützt etwa vLLM auf einer DGX Spark. Gib die Basisadresse inklusive `/v1` ein, zum Beispiel `http://spark:8000/v1`, und trage die auf dem Server bereitgestellte Modell-ID ein. Der Server muss `POST /v1/audio/transcriptions` und `verbose_json` mit Segment-Zeitstempeln unterstützen. Verlangt er einen Schlüssel, trage ihn im Feld **Server-API-Schlüssel (optional)** ein und verwende eine HTTPS-Adresse. Ohne Anmeldung bleibt das Feld leer. Bei leerem Feld verwendet die App bei Bedarf `MEETING2TXT_SERVER_API_KEY` aus ihrer Startumgebung. Der Schlüssel wird als Bearer-Token gesendet und unabhängig vom OpenAI-Schlüssel gespeichert.

Um OpenAI in meeting2txt zu deaktivieren, wähle eine andere Quelle und speichere. Zum Löschen eines lokal gespeicherten Schlüssels leere das jeweilige Feld und speichere. Die App speichert jeden Schlüssel in einer separaten, unverschlüsselten Datei mit Zugriff nur für den eigenen Benutzer. Einen über die Umgebung gesetzten Schlüssel entfernst du bei Bedarf aus der Startumgebung.

Vor dem Senden zeigt die App Zieladresse und gewählte OpenAI-Modelle zur Bestätigung an. Lange Aufnahmen werden in Abschnitten verarbeitet. Mikrofon- und Gesprächsspur bleiben getrennt.

### OpenAI-Modelle und Zeitstempel

- **`gpt-transcribe`** verwendet die neue OpenAI-Schnittstelle mit JSON-Text und Sprachhinweisen. Da sie keine genauen Segmentzeiten liefert, sendet die App höchstens **30 Sekunden pro Abschnitt**. Player und Untertitel verwenden diese ungefähren Abschnittsgrenzen. Ein Hinweis im Transkriptfenster kennzeichnet diese Zeiten auch nach erneutem Öffnen. Die App erfindet keine genauen Wortzeiten.
- **`gpt-4o-transcribe`** und **`gpt-4o-mini-transcribe`** verwenden ebenfalls JSON-Text mit ungefähren Abschnittszeiten.
- **`whisper-1`** verwendet weiterhin die gelieferten Segment-Zeitstempel.
- **`gpt-4o-transcribe-diarize`** als Transkriptionsmodell erzeugt Text und Sprecherfassung zusammen. In diesem Fall ist die Sprechererkennung automatisch aktiv und benötigt keinen zweiten Transkriptionsdurchlauf.

### Sprechererkennung in der OpenAI-Cloud

Wähle unter **OpenAI-Modell für Sprechererkennung** das Sprechermodell, derzeit `gpt-4o-transcribe-diarize`. Aktiviere im Transkriptfenster **Sprecher unterscheiden**. Ist bereits ein Basistranskript vorhanden, startet **Sprecher zuordnen** nur die fehlende Sprecherfassung. Es sind keine lokalen Sprach- oder Sprechermodelle erforderlich.

Bei getrennten Transkriptions- und Sprechermodellen erstellt OpenAI eine eigene Sprecherfassung aus der Gesprächsspur oder importierten Datei. Sie enthält Sprecherlabels und Segment-Zeitstempel, kann textlich vom Basistranskript abweichen und verursacht zusätzliche API-Kosten. Das vorhandene Basistranskript und die Mikrofonspur bleiben erhalten. Den Labels **Sprecher 1**, **Sprecher 2** usw. kannst du anschließend wie gewohnt Namen zuordnen und die Fassung exportieren.

Bei langen Aufnahmen nutzt die App bis zu vier kurze Sprachreferenzen, um Sprecher zwischen Audioabschnitten wiederzuerkennen. Nicht zuordenbare Stimmen erhalten neue Labels; gleiche Buchstaben aus verschiedenen API-Anfragen werden nicht ungeprüft zusammengeführt. Prüfe deshalb die Zuordnung bei längeren Aufnahmen.

Die bisherigen Modelle einschließlich `whisper-1` und `gpt-4o-transcribe-diarize` sind von OpenAI zur Abschaltung am **26. Februar 2027** angekündigt. Die Modellfelder lassen sich für spätere Nachfolger anpassen. Neue Modelle müssen die jeweiligen Text- oder Sprecherformate der API unterstützen. Dokumentation: [OpenAI-Transkription](https://developers.openai.com/api/docs/guides/speech-to-text) und [Modellabschaltungen](https://developers.openai.com/api/docs/deprecations).

## Automatische Verarbeitung und Zeitplan

Unter **Einstellungen → Zeitplan** wählst du den Standard für neue Aufnahmen und Projektimporte: **Manuell**, **Sofort** oder **Zeitplan**. Bestehende Aufnahmen behalten ihre Auswahl. **Danach:** im Hauptfenster ändert die Auswahl für die nächste oder laufende Aufnahme. Nach dem Speichern einer Aufnahme wird für die nächste wieder der Standard übernommen.

- **Manuell:** Aufnahme speichern und die Transkription später selbst starten.
- **Sofort:** Nach erfolgreichem Abschluss der Aufnahme automatisch starten, sobald kein anderer Auftrag läuft. Diese Auswahl funktioniert auch bei pausiertem Zeitplan.
- **Zeitplan:** Nur innerhalb des eingestellten Zeitfensters automatisch beginnen, beispielsweise **22:00–06:00 Uhr**. Wochentage beziehen sich auf den Beginn: Montag 22:00–06:00 reicht bis Dienstagmorgen. Start und Ende müssen verschieden sein. Mit **Zeitplan aktiv** lässt sich der Zeitplan pausieren. Ein bereits laufender Auftrag wird nach dem Ende des Zeitfensters abgeschlossen.

Die Übersicht ist eine kompakte Tabelle mit **Transcodieren**, **Fortschritt**, **Datum**, **Länge**, **Größe** und **Name**. Das Dropdown in der ersten Spalte ändert **Manuell**, **Sofort** oder **Zeitplan** direkt für die jeweilige Aufnahme. **Jetzt starten** beginnt die markierte Aufnahme bei nächster Gelegenheit sofort. Laufende Aufträge werden durch eine Modusänderung nicht unterbrochen; dafür gibt es **Abbrechen**. Alle Aufträge laufen nacheinander. Während einer Aufnahme oder eines geöffneten Dialogs starten keine weiteren automatischen Aufträge. Aufnahmen aus zuvor geöffneten Projektordnern werden ebenfalls berücksichtigt, solange diese Ordner erreichbar sind.

Die Spalte **Fortschritt** zeigt zwei kleine Punkte nebeneinander: **links das Transkript**, **rechts die Sprechererkennung**. **Rot** bedeutet fehlend, **Grün** vorhanden. Solange die Dateien noch geprüft werden, ist der Punkt grau. Jeder Punkt hat seinen eigenen Tooltip mit Art und Zustand. Während der Verarbeitung werden die Punkte durch den **Prozentwert** ersetzt; alles bleibt in einer Tabellenzeile. Im Hauptfenster bleiben Aufnahmetitel, Verarbeitungsschritt, Fortschrittsbalken und **Abbrechen** sichtbar. Ohne laufenden Auftrag zeigt das Hauptfenster das nächste Zeitfenster oder **Zeitplan pausiert**.

Die Punkte werden aus den tatsächlichen Ergebnisdateien ermittelt, unabhängig vom gewählten Modus und einem früher gespeicherten Fertig-Status. Auch lesbare ältere SRT-Dateien und SRT-Dateien mit Sprechernamen werden erkannt; ihr Tooltip enthält **(SRT)**. Kann ein gespeicherter Zwischenstand nach einem Umzug oder einer Änderung der Audioquelle nicht mehr bestätigt werden, bleiben vorhandene lesbare SRT-Ergebnisse sichtbar: Der Punkt ist **Orange**, der Tooltip erklärt **Audiozuordnung nicht bestätigt**. Du kannst diese Fassungen im Transkriptfenster lesen und exportieren. Fehlt auch eine lesbare SRT, bleibt der Punkt rot. Vor **Sofort** oder **Zeitplan** werden vorhandene Ergebnisse geprüft. Sind alle angeforderten Ergebnisse verwendbar, startet kein Transkriptionsprozess. Bei vorhandenem Transkript wird ausschließlich die fehlende, aktivierte Sprechererkennung nachgeholt. Ältere Untertitel bleiben dabei unverändert. Orange markierte Fassungen gelten nicht als bestätigter Abschluss eines automatischen Auftrags.

Alle Spaltenbreiten, einschließlich **Name**, lassen sich an ihren Kopf-Trennlinien verschieben und bleiben gespeichert. Das Fenster lässt sich verkleinern; bei Überbreite erscheint ein horizontaler Scrollbalken für den gesamten Fensterinhalt, bei fehlender Höhe auch ein vertikaler.

**Datum** enthält Datum und Uhrzeit der Aufnahme. **Länge** verwendet **Minuten:Sekunden**, auch über 60 Minuten, und zeigt bei getrennten Spuren die längere Spur. **Größe** ist die Gesamtgröße aller Audiospuren in MB. Die Daten werden im Hintergrund ermittelt; Auswahl und Bedienung bleiben verfügbar.

**Abbrechen** beendet auch die laufende Audioaufbereitung und setzt die Aufnahme auf **Manuell**. Die Originalaufnahme und bereits vollständig gespeicherte Transkripte bleiben erhalten. Zum Fortsetzen **Sofort**, **Zeitplan** oder **Jetzt starten** wählen. Fehler werden nicht fortlaufend automatisch wiederholt; wähle den Modus erneut oder starte manuell. Aufträge, die beim Beenden oder Absturz unterbrochen wurden, behalten ihren Zustand; nach einem regulär bestätigten Abbruch bleiben sie manuell. Nach einem unerwarteten Neustart werden ausstehende automatische Aufträge innerhalb ihrer erlaubten Zeiten fortgesetzt. Fertige Aufträge werden nicht erneut eingeplant. Die Plandatei liegt neben der Aufnahme und wird beim Umbenennen mitgenommen. Nach dem Verschieben eines Projekts dessen neuen Ordner öffnen.

Automatische Aufträge verwenden die aktuell unter **Transkription** gewählte Quelle und deren Modelle und Zugangsdaten. Bei OpenAI oder einem eigenen Server wird Audio automatisch an die konfigurierte Adresse übertragen. Eine zusätzliche Bestätigung je automatischem Auftrag entfällt. Optional kann der Zeitplan mit lokalen Modellen oder der OpenAI-Cloud auch Sprecher zuordnen. Dabei gelten die gewählten OpenAI-Modelle und zusätzliche API-Kosten für die Sprecherfassung. Fehlende Modelle müssen vorher unter **Modelle** eingerichtet werden.

**App und Rechner müssen laufen und wach bleiben.** Es gibt keinen Hintergrunddienst und kein automatisches Aufwecken des Rechners.

## Aufnehmen

1. Projektordner wählen und bei Bedarf einen Meetingtitel eingeben. Dabei legt die App `.meeting2txt-project.json` im Projektordner an. Diese Datei kennzeichnet ein Projekt; bisherige Projektordner erhalten sie beim nächsten Öffnen.
2. Mikrofon und den Audioausgang wählen, über den Teams zu hören ist. Die Gesprächsspur erfasst alle Programme auf diesem Ausgang. Beide Pegel zeigen das aktuelle Signal.
3. Mit **5 s Tonprobe** beide Spuren testen und einzeln anhören. Tonproben werden temporär gespeichert und beim Schließen entfernt.
4. Bei Bedarf **Mikrofon nicht aufnehmen** oder **Gesprächston nicht aufnehmen** aktivieren, auch während einer laufenden Aufnahme. Beide Audiospuren bleiben bestehen; die stummgeschaltete Spur zeichnet für diesen Zeitraum Stille auf. Nach Entfernen des Hakens nimmt sie wieder Ton auf. Auch mit beiden Haken läuft die Aufnahme samt Uhr weiter. So bleiben die Zeitstempel beider Spuren synchron. Die Haken steuern den lokalen Mitschnitt unabhängig von der Stummschaltung in Teams. Pegelvorschau und Tonprobe zeigen weiterhin das Originalsignal; während der fünfsekündigen Tonprobe sind die Haken gesperrt.
5. **Aufnahme starten** und mit **Stopp** abschließen. Die Mono-Audiodateien liegen unter `Projektordner/JJJJ-MM-TT/HH-MM-SS Meetingtitel/`. Ohne Titel trägt der Aufnahmeordner nur die Startzeit. `aufnahme.json` hält Format, Qualität und vorhandene Spuren fest.
6. In der Aufnahmetabelle siehst du die Dauer als Minuten:Sekunden und die Gesamtgröße der Audiospuren in MB. Über **Anhören / Transkribieren …** öffnest du das Transkriptfenster mit dem Player für Mikrofon und Gesprächston. Im Player springst du per Klick oder Ziehen auf dem Suchbalken zu einer anderen Stelle und kannst pausieren. Über die Häkchen für Mikrofon und Gesprächston wählst du im Player, welche Spuren du hörst. **Titel ändern** benennt den Aufnahmeordner, die Audiodateien und vorhandene Transkriptdateien zusammen um. Ältere Aufnahmen direkt im Tagesordner bleiben erreichbar und erhalten beim Umbenennen einen eigenen Aufnahmeordner. Mit **Aufnahme löschen** entfernst du die markierte Aufnahme und die zugehörigen Dateien nach Bestätigung im Dialog.

Unter **⚙ → Aufnahme** gelten Format und Qualität für alle danach gestarteten Aufnahmen, bis sie wieder geändert werden. Zur Wahl stehen Opus (24/32/48 kbit/s), FLAC (Schnell/Standard/Kompakt), MP3 (64/96/128 kbit/s) und Ogg Vorbis (48/64/96 kbit/s). Standard ist Opus mit 32 kbit/s. Die FLAC-Stufen ändern nur die Kompression und Rechenzeit; die Audiodaten bleiben verlustfrei.

## CPU-Leistung einstellen

Unter **Einstellungen → Leistung** legst du die CPU-Threads für neue manuelle und automatische Aufträge fest. Der Schieberegler reicht von **1 bis zu allen verfügbaren logischen CPU-Threads**. Die bisher gespeicherte Auswahl bleibt erhalten. Laufende Aufträge behalten ihre Threadzahl; Änderungen gelten ab dem nächsten Start. Im Transkriptfenster gibt es dafür kein eigenes Feld mehr.

Der anfängliche Vorschlag nutzt ungefähr drei Viertel der Threads und lässt bei mehreren verfügbaren CPUs mindestens eine als Reserve. Mit **Kurzen CPU-Test starten** vergleichst du in etwa fünf Sekunden verschiedene Threadzahlen innerhalb dieser Grenze. Der Test schlägt die kleinste gemessene Threadzahl vor, die mindestens 90 % der besten gemessenen Leistung erreicht. Über **Vorschlag übernehmen** setzt du den Regler auf diesen Wert; **Speichern** übernimmt die Auswahl und das Testergebnis dauerhaft. **Abbrechen** verwirft Änderungen in den Einstellungen. Der Test selbst ist ebenfalls abbrechbar und wird beim Schließen beendet.

Der Benchmark ist ein synthetischer CPU-Test, kein Test der Spracherkennung. Er lädt keine Modelle und verwendet kein Audio. Seine Empfehlung ist ein Richtwert; Sprachmodelle und andere laufende Programme beeinflussen die tatsächliche Auslastung. Du kannst weiterhin alle Threads auswählen. Dann zeigt die App an, dass keine CPU-Reserve bleibt. Der eigentliche Transkriptionsprozess läuft mit niedrigerer Priorität und verwendet höchstens die gewählte Zahl logischer CPUs. Auf einem System mit nur einem logischen Thread ist keine separate CPU-Reserve möglich. Cloud-Modelle laufen auf dem jeweiligen Server.

## Transkribieren

Im Transkript kannst du auf den **Zeitcode am Zeilenanfang**, etwa `[00:12:34]`, klicken. Der Player springt zum Beginn dieses Segments und spielt dort mit den gewählten Tonspuren ab. Falls das Audio noch vorbereitet werden muss, startet es anschließend an der angeklickten Stelle. Die tatsächliche Segmentzeit wird verwendet, einschließlich ihrer Millisekunden. So kannst du eine Stimme direkt anhören und anschließend über die Sprecher-Dropdowns zuordnen. Text markieren und kopieren funktioniert weiterhin; die Hervorhebung folgt auch wie bisher dem Player.

Im Transkriptfenster schaltet **Standby verhindern** eine vorübergehende Standby-Sperre ein. Der Schalter ist standardmäßig eingeschaltet; deine Auswahl bleibt gespeichert. Die Sperre gilt während der gesamten Transkription und Sprechererkennung, auch bei automatischen Aufträgen und Cloud-Verarbeitung. Nach Abschluss, Abbruch oder Schließen des Fensters wird sie freigegeben. Du kannst sie auch während eines Auftrags aus- und einschalten.

Die App verwendet dafür `systemd-inhibit`. Fehlt das Programm oder verweigert das System die Sperre, zeigt der Button **Standby-Schutz fehlt**; der Tooltip und das Debug-Protokoll nennen den Grund. Die Verarbeitung läuft dann ohne Standby-Schutz weiter. Die allgemeinen Energiespareinstellungen bleiben erhalten. Während die App nur auf einen geplanten Start wartet, ist keine Sperre aktiv.

1. Eine Aufnahme in der Liste markieren und **Anhören / Transkribieren …** wählen. Für eine vorhandene FLAC-, WAV-, OGG-, MP3- oder Opus-Datei **Audiodatei öffnen …** verwenden. Diese Datei wird direkt transkribiert. Mit **Ins Projekt importieren …** wird eine fremde Audiodatei dagegen in einen neuen Aufnahmeordner des gewählten Projekts kopiert und in der Projektliste angezeigt. WAV wird dabei in FLAC umgewandelt.
2. Im Transkriptfenster bei Bedarf **Sprecher unterscheiden** aktivieren und **Transkribieren** anklicken. Die Anzeige zeigt Laufzeit, CPU-Gesamtauslastung und den Fortschritt der aktuellen Phase. Vorläufiger Text erscheint, sobald WhisperX einen Sprachabschnitt erkannt hat. Nach dem Zeitabgleich ist das Basistranskript verfügbar. Wenn Sprecher unterschieden werden sollen, läuft anschließend die Sprecherzuordnung mit eigener Prozentanzeige. Der Auftrag lässt sich über **Abbrechen** stoppen.
3. Bei Recorder-Aufnahmen steht **Ich** für das Mikrofon und **Gespräch** für den Wiedergabeton. Die App transkribiert jede vorhandene Spur und sortiert die Segmente nach Startzeit. Beim Dateiimport verarbeitet sie die Datei als eine gemeinsame Spur.
4. Die optionale Sprecherzuordnung kennzeichnet Stimmen als **Sprecher 1**, **Sprecher 2** usw. Sie bearbeitet die Gesprächsspur oder die importierte Datei. Eine reine Mikrofonaufnahme behält das Label **Ich**. Im selben Fenster kann man die Zuordnung auch später über **Sprecher unterscheiden → Sprecher zuordnen** starten. Nach einem Abbruch in dieser Phase lässt sie sich mit dem gespeicherten Basistranskript wiederholen. Wenn du den Sprechern später Namen zuordnest, aktualisiert meeting2txt die automatisch erzeugte Sprecher-TXT und die SRT mit Namen. Für frühere manuell gespeicherte Exporte kannst du im Transkriptfenster erneut **Exportieren …** wählen.
5. Nach der Transkription entsteht automatisch eine lesbare `.meeting2txt.txt` neben der SRT. Bei optionaler Sprecherzuordnung entsteht zusätzlich `.meeting2txt.sprecher.txt`. Im Fenster lässt sich die Fassung lesen; **SRT öffnen** öffnet die Untertitel mit dem zugeordneten Programm. Unter **Exportieren …** stehen Text, SRT, WebVTT und Audacity-Textmarken für einen frei gewählten Zielort zur Wahl. Die Audacity-Datei lässt sich über **Datei → Importieren → Textmarken** zur Tonspur laden.

Über **⚙** öffnet sich das Einstellungsfenster. Links erreichst du unter anderem **Sprache**, **Aufnahme**, **Sprecher**, **Modelle**, **Transkription**, **Nacharbeit**, **Darstellung**, **Debug**, **Version** und **Hilfe**. **Cyberpunk HUD** ist die Vorgabe für neue Installationen. Unter **Darstellung** kann zwischen **Hell**, **Dunkel** und **Cyberpunk HUD** gewählt werden; die Auswahl gilt sofort für alle Fenster und bleibt für spätere Starts erhalten. Im Bereich **Sprecher** lassen sich Namen als einzelne Tabellenzeilen hinzufügen, entfernen, bearbeiten und mit den Pfeiltasten verschieben. Nach dem Speichern stehen sie im Transkriptfenster für jedes erkannte Sprecherlabel als Dropdown zur Wahl. Beispielsweise kann **Sprecher 1 → Person A** gesetzt werden. Die Zuordnung wird je Aufnahme gespeichert und erscheint in Vorschau und Export. Die zugeordnete SRT heißt `.namen.srt` und wird bei einer Namensänderung aktualisiert. Unter **Version** findest du die Versionsnummer und den Link zum GitHub-Repository. **Hilfe** öffnet diese Anleitung direkt in der App, auch offline.

Die App speichert eine `.meeting2txt.srt` und den zugehörigen JSON-Zwischenstand neben den Audiodateien. Die Variante mit Sprecherzuordnung erhält die Endung `.meeting2txt.sprecher.srt` und einen eigenen Zwischenstand. Beim erneuten Öffnen lädt die App die gespeicherten Ergebnisse. Ein Import behält seine ursprüngliche Dateiendung als Teil des Ergebnisnamens, etwa `Besprechung.wav.meeting2txt.srt`.

Nach einem Umzug wählst du den neuen Projektordner im Hauptfenster. Das Transkriptfenster kann vorhandene SRT-Dateien auch ohne passenden JSON-Zwischenstand anzeigen und exportieren. In diesem Fall erscheint ein Hinweis, dass die Zuordnung zur Audiodatei ungeprüft ist.

Unter **Einstellungen → Modelle** siehst du die tatsächliche Belegung der einzelnen Modelle im gewählten Cache. Jede Modellzeile zeigt den Status und die Aktionen **Download …** und **Löschen …**. Bei einem unvollständigen Download kannst du ihn ergänzen oder die bereits vorhandenen Dateien löschen. Gemeinsam genutzte Programme müssen ein gelöschtes Modell bei Bedarf erneut laden.

### Nacharbeit per Prompt

Öffne **Nacharbeit per Prompt …** im Transkriptfenster. Wähle eine Vorlage oder gib einen eigenen Arbeitsauftrag ein. Du kannst den Text vor der Verarbeitung kürzen oder ändern und das Ergebnis als bearbeitbaren Entwurf separat speichern.

**Profile verwalten …** öffnet die Profilverwaltung, auch unter **Einstellungen → Nacharbeit**. Dort kannst du die mitgelieferten Profile wie **Kurzes Meetingprotokoll** umbenennen und ihren Arbeitsauftrag bearbeiten. Mit **Neu** legst du ein Profil an, **Duplizieren** kopiert das ausgewählte Profil und **Löschen** entfernt es nach Bestätigung. **Speichern** übernimmt die gesamte Profilliste; **Abbrechen** verwirft die Änderungen in der Verwaltung. Profilnamen müssen eindeutig und höchstens 120 Zeichen lang sein.

Wenn du nur den Arbeitsauftrag im Nacharbeitsfenster änderst, übernimmt **Profil speichern** ihn dauerhaft in das ausgewählte Profil. Ohne Speichern bleibt er eine vorübergehende Anpassung. Beim Wechsel zwischen Profilen bleiben solche Anpassungen im offenen Fenster erhalten. Profile gelten für alle Aufnahmen und stehen nach einem Neustart wieder zur Verfügung. Gelöschte Vorgaben erscheinen nicht automatisch erneut. Unveränderte Vorgaben folgen der Oberflächensprache; eigene Namen und Arbeitsaufträge bleiben wörtlich erhalten.

**Private Stellen bereinigen** bleibt als eigene Aktion verfügbar und ist kein bearbeitbares Promptprofil. **Entwurf speichern …** speichert weiterhin das verarbeitete Ergebnis als eigene Datei und ist unabhängig vom Speichern eines Profils.

Der vorgeschlagene Dateiname behält Uhrzeit und Titel der Originalaufnahme bei und ergänzt das für den Entwurf verwendete Profil, zum Beispiel `12-59-28 Projektabstimmung – Meetingprotokoll.txt`. Text ist das Standardformat; Markdown bleibt auswählbar. Zusätze wie „Sprecher“, „Transkript“ oder „Nacharbeit“ werden nicht eingefügt. Ein späterer Profilwechsel ändert die Zuordnung zum verwendeten Profil nicht. Den Dateinamen kannst du im Speicherdialog anpassen.

Unter **Einstellungen → Nacharbeit** legst du Anbieter und Standardmodell fest. Beides lässt sich im Auftragsfenster vorübergehend ändern. Lokal wird das optionale Qwen-Modell aus **Einstellungen → Modelle** verwendet. OpenAI verwendet den vorhandenen API-Schlüssel und die Responses API. Für eigene Server werden OpenAI-kompatible Chat Completions verwendet. Hinterlege bei Bedarf einen Schlüssel im Feld **Server-API-Schlüssel (optional)**; ohne Anmeldung bleibt es leer. Er wird unabhängig von den Schlüsseln für OpenAI und die Transkription gespeichert. Der eingegebene Schlüssel gilt sofort für **Modelle laden** und nach dem Speichern für Nacharbeit und das Bereinigen privater Stellen. **Modelle laden** fragt die Modellliste ab, falls der Anbieter sie bereitstellt. Eine Modell-ID kannst du auch direkt eingeben. Bei leerem Schlüsselfeld verwendet die App bei Bedarf `MEETING2TXT_TEXT_SERVER_API_KEY` aus ihrer Startumgebung. API-Schlüssel werden als Bearer-Token gesendet und erfordern HTTPS. Zum Entfernen das Feld leeren und speichern.

Vor einem Auftrag an einen Server bestätigt die App die Übertragung des angezeigten Textes und des Prompts.

#### Private Stellen bereinigen

Wähle die Vorlage **Private Stellen bereinigen** und öffne **Abschnitte prüfen …**. Du kannst Abschnitte von Hand auswählen oder einmalig das lokale Bereinigungsmodell **Qwen2.5 1.5B Instruct** (rund 3,1 GB) herunterladen. Gib für die automatische Suche an, was privat ist, und wähle **Lokal Vorschläge suchen**. Lokal läuft die Analyse auf der CPU und kann bei langen Aufnahmen dauern. Wenn du OpenAI oder einen eigenen Server auswählst, bestätigst du vor der Suche die Übertragung der Originalabschnitte.

Prüfe die markierten und unmarkierten Abschnitte sowie die Sprechernamen. **Bereinigte Kopie exportieren …** ersetzt markierte Abschnitte im gewählten Exportformat durch `[privat]`. Originaltranskript und Tonaufnahme bleiben erhalten.

### WhisperX-Umgebung

Der Installer richtet WhisperX unter `~/.local/share/meeting2txt/whisperx-env` ein; die App erkennt diese Umgebung automatisch. Fehlt sie, hilft ein erneuter Lauf von `bash install.sh`. Für besondere Installationen lässt sich der Interpreter beim Start mit `MEETING2TXT_WHISPERX_PYTHON` angeben.

Der getestete Stand verwendet **WhisperX 3.8.6**, das deutsche Sprachprofil, Whisper **small** und **int8** auf der CPU. Für den Offline-Betrieb benötigt die WhisperX-Umgebung das lokale Whisper-Modell `Systran/faster-whisper-small`, das deutsche Torchaudio-Alignment-Modell und die deutschen NLTK-Satzgrenzen (`punkt_tab`). Für die Sprecherzuordnung kommt das bereits lokal eingerichtete Modell `pyannote/speaker-diarization-community-1` hinzu.

## Weitere Oberflächensprache ergänzen

1. Kopiere `locales/en/` nach `locales/<sprachcode>/`. Trage in `language.json` den Eigennamen der Sprache ein, etwa `{"name": "Français"}`.
2. Übersetze in den UTF-8-JSON-Dateien jeweils den Wert rechts vom deutschen Originaltext. Platzhalter wie `{name}` müssen dieselben Namen behalten und können im Satz verschoben werden. In `numbers.json` hinterlegst du für das deutsche Komma das Dezimaltrennzeichen der neuen Sprache, für Englisch etwa `{",": "."}`.
3. Der Installer verwendet `installer.tsv`, damit die Sprachauswahl bereits vor der Installation von Python funktioniert. Jede Zeile enthält den Originaltext und die Übersetzung, getrennt durch einen Tabulator. Behalte die Reihenfolge der printf-Platzhalter bei.
4. Lege eine übersetzte Offline-Anleitung als `MANUAL.<sprachcode>.md` neben `MANUAL.en.md` ab. Fehlt diese Übersetzung, öffnet die App die englische Anleitung.
5. Öffne die neue Sprache in den Einstellungen und prüfe die Anzeigen und Aktionen.

## Tests

In der Python-Umgebung des Recorders startet `python -m unittest discover -s tests` die Regressionstests. Der GUI-Test verwendet temporäre Aufnahmen und einen kontrollierten Ersatz für die Sprachmodelle, um Abbruch, Wiederholung, Import und Export reproduzierbar zu prüfen. Die Hauptfenster-Screenshots in der README zeigen Demo-Aufnahmen.

## Sitzungslog zur Fehlersuche

Unter **Einstellungen → Debug** kannst du das aktuelle Sitzungslog live lesen und kopieren. Modellscan, Downloadphasen, Abbrüche und Ergebnisse stehen dort mit Zeitstempel. Bei Fehlern erscheinen der Fehlertyp und, falls verfügbar, der HTTP-Status. Mit **Live-Log-Befehl kopieren** kannst du es im Terminal mitlesen. Für die zuletzt gestartete Sitzung geht auch:

```sh
tail -F -- "${XDG_STATE_HOME:-$HOME/.local/state}/meeting2txt/latest.log"
```

Jeder Start erhält eine eigene Logdatei. Die App schreibt Zeit, Komponente und Verarbeitungsschritt laufend auf die Platte. Nach einem Absturz kannst du die Datei der betroffenen Sitzung weiter lesen. Unter anderem werden Audio, Transkription, Wiedergabe, Nacharbeit und Updateprüfung protokolliert. Das Log enthält keine API-Schlüssel, Audioinhalte, Transkripttexte oder Prompts.
