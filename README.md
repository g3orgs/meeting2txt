# 🎙️ meeting2txt

[English](#english) · [Deutsch](#deutsch)

## English

**Record a meeting on your Linux computer, then read its German transcript.**

**Current version: 4.0.31**

Choose your microphone and the audio output used for the call. meeting2txt records them as separate tracks and produces a timestamped transcript. You can also open an existing audio file.

![meeting2txt main window in English showing sample recordings](docs/main-window-en.png)

### What you can do

| | Feature |
|---|---|
| 🎧 | **Record microphone and call audio separately.** Mute either track during recording; it continues with silence so both tracks stay synchronized. |
| 🌙 | **Process recordings immediately or on a schedule.** Set a default, change it for each recording and follow or cancel the current job in the main window. Keep the app and computer running. |
| 🎚️ | **Check the sound before recording.** Watch both level meters or play back each track of a five-second test. |
| 🔒 | **Transcribe offline.** Once you have downloaded the base models, German speech recognition runs on your CPU without an account. |
| ⚡ | **Choose CPU usage globally.** Under **Settings → Performance**, select one to all available threads, run a short CPU test and apply a suggestion that leaves a reserve for other work. |
| 🔋 | **Prevent standby while processing.** The switch in the transcript window keeps the computer awake during transcription and speaker identification, including cloud and automatic jobs. |
| 🌐 | **Choose cloud models.** Select an OpenAI transcription model such as `gpt-transcribe` and an optional cloud speaker model, or use your own compatible server. |
| 📝 | **Work with the transcript.** Create, edit, duplicate and delete reusable prompt profiles for minutes, tasks and other text processing. Choose a local model, OpenAI or your own server, or review private passages before export. |
| 👥 | **Identify speakers locally or in the OpenAI cloud.** Create a separate speaker transcript and assign names to the voices. Existing base transcripts are preserved. |
| 🗂️ | **Find a recording.** A resizable table shows date, duration, size and title. Two status dots indicate existing transcripts and speaker identification; active jobs show a percentage. Completed work is reused. |
| 📤 | **Export the result.** Save plain text, SRT or WebVTT subtitles, or Audacity labels. |
| ▶️ | **Listen and follow along.** Play either track or both, and click a transcript timecode to listen from that exact segment. The transcript highlights the current segment. |

### Get started

Allow at least **6 GB of free space** for a basic offline installation. The app, Python environments and base models took about **4.3 GB** on the test system. Installation needs additional temporary space. The optional local text-processing model takes another **3.1 GB**. Recordings take additional space. The model settings show actual disk usage.

1. Download `meeting2txt-<version>.tar.gz` under **Assets** on the [GitHub Releases page](https://github.com/g3orgs/meeting2txt/releases/latest).
2. Extract the archive and run `bash install.sh` in the extracted folder. The installer supports **x86-64 Linux**.
3. Start the app with `~/.local/bin/meeting2txt`. To switch from German, open **⚙ → Sprache**, select **English** and click **Speichern**.
4. For offline transcription, download the base models (about **870 MB**) when prompted on first launch or later in **Settings → Models**. The optional speaker-identification model requires a Hugging Face account and a read token for its download.

The interface and the built-in help are available in English and German. Speech recognition uses the German audio profile in either interface language. See the [English user guide](MANUAL.en.md).

### Licences

The application code is licensed under Apache 2.0. The German VoxPopuli timestamp model used for local transcription is licensed for non-commercial use under CC BY-NC 4.0. You can also read the notices under **Settings → Version**. [Application licence](LICENSE) · [Third-party notices](THIRD_PARTY_NOTICES.md#english)

## Deutsch

**Meetings aufnehmen und als Text lesen. Lokal auf deinem Linux-Rechner.**

**Aktuelle Version: 4.0.31**

Du willst nach einem Teams-Call schnell nachsehen, was besprochen wurde? Mit **meeting2txt** nimmst du dein Mikrofon und den Gesprächston auf. Aus der Aufnahme macht die App ein deutsches Transkript mit Zeitstempeln. Du kannst auch eine vorhandene Audiodatei öffnen und direkt transkribieren.

![Hauptfenster von meeting2txt mit Beispielaufnahmen im dunklen Design](docs/hauptfenster.png)

### Was du damit machen kannst

| | Funktion |
|---|---|
| 🎧 | **Mikrofon und Gespräch getrennt aufnehmen.** Jede Spur lässt sich während der Aufnahme stummschalten. Sie läuft mit Stille weiter, damit beide Spuren synchron bleiben. |
| 🌙 | **Sofort oder im Zeitplan verarbeiten.** Standard festlegen, pro Aufnahme ändern und laufende Aufträge im Hauptfenster verfolgen oder abbrechen. App und Rechner müssen laufen. |
| 🎚️ | **Den Ton vor dem Meeting prüfen.** Beide Pegel sind live sichtbar. Mit einer 5‑Sekunden‑Tonprobe hörst du, was auf jeder Spur ankommt. |
| 🔒 | **Aufnahmen offline transkribieren.** Nach dem einmaligen Modelldownload läuft die deutsche Spracherkennung lokal auf der CPU. Für die normale Transkription brauchst du kein Konto. |
| ⚡ | **CPU-Auslastung zentral einstellen.** Unter **Einstellungen → Leistung** einen bis alle verfügbaren Threads wählen, einen kurzen CPU-Test starten und einen Vorschlag mit Reserve für andere Aufgaben übernehmen. |
| 🔋 | **Standby während der Verarbeitung verhindern.** Der Schalter im Transkriptfenster hält den Rechner während Transkription und Sprechererkennung wach, auch bei Cloud- und automatischen Aufträgen. |
| 🌐 | **Cloud-Modelle wählen.** Unter **Einstellungen → Transkription** ein OpenAI-Modell wie `gpt-transcribe` und ein optionales Cloud-Sprechermodell wählen oder einen eigenen kompatiblen Server nutzen. |
| 📝 | **Nacharbeitsprofile verwalten.** Profile für Meetingprotokolle, Aufgabenlisten und eigene Arbeitsaufträge anlegen, bearbeiten, duplizieren, löschen und speichern. Die Verarbeitung läuft lokal, über OpenAI oder einen eigenen Server. |
| 👥 | **Sprecher lokal oder in der OpenAI-Cloud unterscheiden.** Eine eigene Sprecherfassung erstellen und den Stimmen Namen zuordnen. Das vorhandene Basistranskript bleibt erhalten. |
| 🗂️ | **Aufnahmen wiederfinden.** Die Tabelle mit anpassbaren Spalten zeigt Datum, Länge, Größe und Titel. Zwei Statuspunkte zeigen vorhandene Transkripte und Sprechererkennung, laufende Aufträge ihren Prozentwert. Fertige Schritte werden weiterverwendet. |
| 📤 | **Ergebnisse weiterverwenden.** Exportiere das Transkript als Text, als Untertitel in SRT oder WebVTT oder als Textmarken für Audacity. |
| ▶️ | **Anhören / Transkribieren.** Mikrofon und Gesprächston einzeln oder zusammen abspielen. Ein Klick auf einen Zeitcode im Transkript startet das Audio an dieser Stelle; der Text folgt der Wiedergabe. |

### 🚀 Ausprobieren

**Festplatte:** Plane für die Grundinstallation mit Offline-Transkription mindestens **6 GB freien Speicher** ein. App, Python-Umgebungen und Basismodelle belegen auf dem Testsystem zusammen rund **4,3 GB**. Der Installer braucht beim Download und Entpacken zusätzlichen Platz. Das optionale Bereinigungsmodell benötigt weitere **3,1 GB**, eigene Aufnahmen kommen hinzu. Unter **Einstellungen → Modelle** siehst du die lokale Belegung des Modellcaches.

[**meeting2txt für Linux herunterladen (.tar.gz)**](https://github.com/g3orgs/meeting2txt/releases/latest)

Lade unter **Assets** das Archiv `meeting2txt-<Version>.tar.gz` herunter. Entpacke es und führe im entpackten Ordner `bash install.sh` aus. Danach startest du die App mit `~/.local/bin/meeting2txt`.

Beim ersten Start kannst du die Basismodelle herunterladen. Dafür brauchst du Internet und rund **870 MB** für die Modelle. Anschließend funktioniert die normale Transkription offline. Für die optionale Sprechererkennung brauchst du einmalig ein Hugging-Face-Konto und einen Lesetoken zum Download des zusätzlichen Modells.

**Verfügbar für Linux auf x86‑64.**

Die Oberfläche und die Hilfe lassen sich unter **Einstellungen → Sprache** auf Deutsch oder Englisch stellen. Die Spracherkennung verarbeitet in beiden Fällen deutsche Aufnahmen.

Mehr zu Einrichtung und Bedienung steht in der [ausführlichen Anleitung](ANLEITUNG.md).

### Lizenzen

Der eigene App-Code steht unter [Apache 2.0](LICENSE). Das deutsche
Zeitstempelmodell **VoxPopuli** in der Basistranskription steht unter
**CC BY-NC 4.0** und ist für nicht kommerzielle Nutzung lizenziert.
Weitere Angaben stehen unter [Lizenzen der Drittkomponenten](THIRD_PARTY_NOTICES.md#deutsch)
und in der App unter **Einstellungen → Version → Lizenzen**.
