# 🎙️ meeting2txt

**Meetings aufnehmen und als Text lesen. Lokal auf deinem Linux-Rechner.**

**Aktuelle Version: 4.0.12**

Du willst nach einem Teams-Call schnell nachsehen, was besprochen wurde? Mit **meeting2txt** nimmst du dein Mikrofon und den Gesprächston auf. Aus der Aufnahme macht die App ein deutsches Transkript mit Zeitstempeln. Du kannst auch eine vorhandene Audiodatei öffnen und direkt transkribieren.

![Hauptfenster von meeting2txt mit Beispielaufnahmen im dunklen Design](docs/hauptfenster.png)

## Was du damit machen kannst

| | Funktion |
|---|---|
| 🎧 | **Mikrofon und Gespräch getrennt aufnehmen.** Im Transkript erscheinen die Spuren als **Ich** und **Gespräch**. Du kannst auch nur eine der beiden Spuren aufnehmen. |
| 🎚️ | **Den Ton vor dem Meeting prüfen.** Beide Pegel sind live sichtbar. Mit einer 5‑Sekunden‑Tonprobe hörst du, was auf jeder Spur ankommt. |
| 🔒 | **Aufnahmen offline transkribieren.** Nach dem einmaligen Modelldownload läuft die deutsche Spracherkennung lokal auf der CPU. Für die normale Transkription brauchst du kein Konto. |
| 🌐 | **Optional per API transkribieren.** Unter **Einstellungen → Transkription** zwischen WhisperX, OpenAI und einem kompatiblen eigenen Server wählen. |
| 📝 | **Transkripte per Prompt nacharbeiten.** Erstelle Protokolle oder Aufgabenlisten und prüfe private Stellen. Wähle dafür ein lokales Modell, OpenAI oder einen eigenen Server. |
| 👥 | **Stimmen im Gespräch unterscheiden.** Ein optionales Modell erkennt Sprecherwechsel. Erkannte Stimmen kannst du anschließend von **Sprecher 1** oder **Sprecher 2** in die tatsächlichen Namen umbenennen. |
| 🗂️ | **Aufnahmen wiederfinden.** Die App sortiert Meetings nach Datum und Titel. Audio und Transkript liegen im selben Aufnahmeordner. |
| 📤 | **Ergebnisse weiterverwenden.** Exportiere das Transkript als Text, als Untertitel in SRT oder WebVTT oder als Textmarken für Audacity. |
| ▶️ | **Anhören / Transkribieren.** Im Transkriptfenster kannst du Mikrofon und Gesprächston einzeln oder zusammen abspielen. Der Text folgt der Wiedergabe und hebt die aktuelle Zeile hervor. |

## 🚀 Ausprobieren

**Festplatte:** Plane für die Grundinstallation mit Offline-Transkription mindestens **6 GB freien Speicher** ein. App, Python-Umgebungen und Basismodelle belegen auf dem Testsystem zusammen rund **4,3 GB**. Der Installer braucht beim Download und Entpacken zusätzlichen Platz. Das optionale Bereinigungsmodell benötigt weitere **3,1 GB**, eigene Aufnahmen kommen hinzu. Unter **Einstellungen → Modelle** siehst du die lokale Belegung des Modellcaches.

[**meeting2txt für Linux herunterladen (.tar.gz)**](https://github.com/g3orgs/meeting2txt/releases/latest)

Lade unter **Assets** das Archiv `meeting2txt-<Version>.tar.gz` herunter. Entpacke es und führe im entpackten Ordner `bash install.sh` aus. Danach startest du die App mit `~/.local/bin/meeting2txt`.

Beim ersten Start kannst du die Basismodelle herunterladen. Dafür brauchst du Internet und rund **870 MB** für die Modelle. Anschließend funktioniert die normale Transkription offline. Für die optionale Sprechererkennung brauchst du einmalig ein Hugging-Face-Konto und einen Lesetoken zum Download des zusätzlichen Modells.

**Verfügbar für Linux auf x86‑64.**

Mehr zu Einrichtung und Bedienung steht in der [ausführlichen Anleitung](ANLEITUNG.md).

## Lizenzen

Der eigene App-Code steht unter [Apache 2.0](LICENSE). Das deutsche
Zeitstempelmodell **VoxPopuli** in der Basistranskription steht unter
**CC BY-NC 4.0** und ist für nicht kommerzielle Nutzung lizenziert.
Weitere Angaben stehen unter [Lizenzen der Drittkomponenten](THIRD_PARTY_NOTICES.md)
und in der App unter **Einstellungen → Version → Lizenzen**.
