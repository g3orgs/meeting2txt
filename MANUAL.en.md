# meeting2txt user guide

meeting2txt records the microphone and the audio output of a Linux computer. It uses PySide6 for the interface, and PulseAudio or the PulseAudio interface of PipeWire for recording. Local WhisperX transcription produces timestamped German text.

## Choose the interface language

Open **⚙ → Sprache**, select **English**, then click **Speichern**. To switch back, open **Settings → Language**, select **Deutsch** and click **Save**. The app remembers your choice at the next launch. **Settings → Help** opens the guide in the selected language, including when you are offline. Both interface languages use the German speech-recognition profile.

## Install on Linux

Download the `meeting2txt-<version>.tar.gz` archive for x86-64 Linux, extract it, then run the following command in the extracted folder. [GitHub Releases](https://github.com/g3orgs/meeting2txt/releases/latest)

```sh
bash install.sh
```

Allow at least 6 GB of free space for the basic offline installation and temporary files. You will need an internet connection to install Python packages and download the models. The application code is licensed under Apache 2.0. The German VoxPopuli timestamp model used by default is licensed for non-commercial use under CC BY-NC 4.0. See the licence information under **Settings → Version** or read the [third-party notices](THIRD_PARTY_NOTICES.md#english).

The installer displays eight numbered steps and writes the details to `~/.local/share/meeting2txt/install.log`. If you use `XDG_DATA_HOME`, look under `$XDG_DATA_HOME/meeting2txt` instead.

- **System tools.** The installer can install missing distribution packages using `apt`, `dnf` or `pacman`. This step may request `sudo`. It checks `pactl`, FFmpeg and ffplay, PulseAudio input, and the Opus, FLAC, MP3 and Ogg Vorbis encoders. It attempts to add missing FFmpeg features and then verifies them. On other distributions, install any reported missing tools yourself.
- **Python.** Python 3.10 through 3.13 are supported. If the installer cannot use the installed version, the log lists the interpreters it found, their versions and the Linux distribution. When the package manager cannot supply a compatible interpreter, the installer downloads the official uv installer using curl or wget and installs Python 3.12 under `~/.local/share/meeting2txt/python`. This copy belongs to meeting2txt and is removed during uninstallation.
- **App and models.** Separate environments hold PySide6 for the interface and WhisperX 3.8.6 with CPU PyTorch for transcription. Model downloads are offered when you first start the app.

The installer and uninstaller also support English and German. The shell checks `MEETING2TXT_LANGUAGE` first, then the saved app language, then the system language. For example, `MEETING2TXT_LANGUAGE=en bash install.sh --dry-run` previews the installation in English.

To preview the installation or check an existing installation, use:

```sh
bash install.sh --dry-run
bash install.sh --check
```

Start the installed app with `~/.local/bin/meeting2txt`. The full path also works if this directory is outside your `PATH`. To diagnose a problem after installation, run `bash ~/.local/share/meeting2txt/app/install.sh --check`. Run the same command without `--check` to resume setup. Adjust the paths if you use `XDG_DATA_HOME`. For development, run `bash start.sh` in the project directory.

Check for updates in **Settings → Version**. The updater prepares the new files in a separate directory and activates the new version after the installation check succeeds.

To remove the app, first preview the affected paths with `~/.local/share/meeting2txt/app/uninstall.sh --dry-run`. Then run `~/.local/share/meeting2txt/app/uninstall.sh` and enter the confirmation requested on screen. From a project drive that disallows execution, use `bash uninstall.sh`. This removes the app, launcher, global settings and the listed model caches, including models in a custom cache. Add `--keep-models` if you want to keep those caches for other applications. Your project folders retain their recordings and transcripts.

## Download the models

On first launch the app checks for the base models. The speech-recognition model takes about **486 MB**, the German timestamp model about **378 MB**, plus a small amount of language data. The download reuses existing files and shows downloaded megabytes and transfer rate. Click **Later** to postpone it and return to **Settings → Models**. Once downloaded, these models support offline transcription without an account or token.

**Settings → Models** lists the models, their status and disk usage. Each row has download and delete actions. You can complete a partial download or remove its files. Hover over a model to see the full snapshot path. Choose and scan a different Hugging Face cache directory here, then save to use it for transcription. Deleting a shared model also removes the cached copy used by other applications.

### Optional speaker identification

The app can label the microphone and call tracks without an extra model. To distinguish voices within the call or an imported file, install `pyannote/speaker-diarization-community-1`:

1. Sign in to Hugging Face, accept the model's access conditions and create a read token. [Model access conditions](https://huggingface.co/pyannote/speaker-diarization-community-1) · [Create a read token](https://huggingface.co/settings/tokens)
2. Open **Settings → Models**, or use **Set up model …** in the transcript window. Click **Download …** beside the speaker model and enter the token in the dialog.
3. The app downloads and checks the model in the chosen cache. The token is used for this download only.

## Transcribe using an API

Under **Settings → Transcription**, select one provider and save. This applies to new jobs. You can edit the custom server fields while another provider is selected.

| Provider | Setup |
|---|---|
| Local WhisperX (default) | Audio and processing stay on this computer. Install the base models first. |
| OpenAI API | Enter your OpenAI API key. The app uses `whisper-1` with timestamps. If the field is empty, the app can use `OPENAI_API_KEY` from its launch environment. Usage is billed to the API account. |
| Your own OpenAI-compatible server | Set the base URL including `/v1`, for example `http://spark:8000/v1`, and the model ID served there. A server such as vLLM on a DGX Spark must support `POST /v1/audio/transcriptions` and return segment timestamps with `verbose_json`. If authentication is required, enter the key in **Server API key (optional)** and use an HTTPS address. Otherwise, leave the field empty. If it is empty, the app can use `MEETING2TXT_SERVER_API_KEY` from its launch environment. The key is sent as a bearer token and stored separately from the OpenAI key. |

To stop using OpenAI, select another provider and save. To remove a saved key, clear its field and save. Each key is kept in a separate, unencrypted file accessible only to your user. If you also supplied it through an environment variable, remove that variable from the launch environment when appropriate.

The app shows the destination for confirmation before sending audio. It processes long recordings in chunks and keeps the microphone and call tracks separate. To identify speakers later, switch back to local WhisperX and use the saved base transcript.

## Record a meeting

1. Choose a project folder and optionally enter a meeting title. The app marks the project with `.meeting2txt-project.json` and adds this marker to older projects when you reopen them.
2. Select your microphone and the output device used by Teams or your other call software. The call track captures every application playing through that output. Check both live level meters.
3. Click **5 s sound check** and listen to each track individually. Sound checks are temporary and are removed when the app closes.
4. To record just one track, tick **Mute microphone** or **Mute system audio**. Excluding both disables recording. The meters and sound check continue to monitor both devices.
5. Click **Start recording**, then **Stop** when the meeting ends. The mono audio files are stored under `project/YYYY-MM-DD/HH-MM-SS Meeting title/`. Without a title, the folder is named after the start time. The `aufnahme.json` file records the format, quality and available tracks.
6. Select a recording to see its duration in minutes and the combined size of its tracks in MB. Click **Listen / transcribe …**. Tick the tracks you want to hear, pause playback, or click or drag the seek bar to jump to a different position. The current transcript segment is highlighted.

**Rename …** renames its folder, audio files and existing transcript files together. Older recordings located directly in the date folder remain accessible and receive a dedicated folder when renamed. To permanently remove a recording, select it in the project list, click **Delete recording** and confirm the recording shown in the dialog.

Choose the format and quality for future recordings under **Settings → Recording**. The default is **Opus at 32 kbit/s**.

| Format | Quality options |
|---|---|
| Opus | 24, 32 or 48 kbit/s |
| FLAC | Fast, standard or compact. Each setting is lossless and trades compression effort for file size. |
| MP3 | 64, 96 or 128 kbit/s |
| Ogg Vorbis | 48, 64 or 96 kbit/s |

## Transcribe, assign names and export

1. **Open the recording.** In the project list, select a meeting and click **Listen / transcribe …**. To transcribe a file in its original location, use **Open audio file …** for a FLAC, WAV, OGG, MP3 or Opus file. To add an external file to the project list, use **Import into project …**. This copies it into a new recording folder and converts WAV to FLAC.
2. **Start transcription.** Optionally enable **Identify speakers**, then click **Transcribe**. The window shows elapsed time, total CPU usage and progress for the current phase. With WhisperX you see provisional text as it recognises speech. The base transcript is ready after timestamp alignment. Speaker identification, if selected, follows with its own progress indicator. You can cancel the job.
3. **Read the tracks.** **Me** identifies the microphone and **Conversation** identifies the call. Each track is transcribed separately. Segments from your microphone and the call are ordered by start time. An imported file is processed as a single track.
4. **Identify and name the speakers.** Speaker identification distinguishes voices on the call track or in the imported file. A microphone-only recording retains its microphone label. You can also select **Identify speakers → Assign speakers** later in the same window, or retry it from the saved base transcript after cancellation. Manage the list of names under **Settings → Speakers**. Add, edit, remove or reorder names with the arrow buttons. Back in the transcript, select a name for each voice. Assignments are saved for that recording. The preview, generated speaker text and named subtitle file reflect the new names. To update a previous manual export, export it again.
5. **Export.** The app writes a readable `.meeting2txt.txt` alongside the SRT file. Speaker identification also produces `.meeting2txt.sprecher.txt`. Use **Open SRT** to read the subtitles in the associated application. **Export …** lets you choose a destination for plain text, SRT, WebVTT or Audacity labels. In Audacity, use **File → Import → Labels** to load the labels alongside the audio.

The recording folder holds the base subtitles (`.meeting2txt.srt`) and their JSON checkpoint. The speaker version has its own checkpoint and a `.meeting2txt.sprecher.srt` file. Assigning names updates the separate `.namen.srt` file. Imported files retain their original extension in the result name, for example `Meeting.wav.meeting2txt.srt`.

When reopening a recording, meeting2txt loads its saved results. If you move a project, choose the new project folder in the main window. The transcript window can also show existing SRT files without a matching checkpoint. In this case it indicates that the subtitles' relationship to the audio could not be verified, and you can read or export them.

### Process a transcript with a prompt

Choose **Process with a prompt …** in the transcript window. Select a template for minutes or a list of tasks and decisions, or enter your own prompt. You can shorten or edit the input text before processing, then review and save the editable draft separately.

Choose a provider and default model under **Settings → Text processing**. You can override both for an individual job. The local option uses the optional Qwen model from **Settings → Models**. OpenAI uses your saved API key and the Responses API. Custom servers use the OpenAI-compatible Chat Completions endpoint. If your server needs authentication, enter its key in **Server API key (optional)**; otherwise, leave it empty. It is stored separately from the OpenAI and transcription keys. The entered key applies immediately to **Load models**, and after saving to text processing and private-passage detection. Enter the model ID directly or click **Load models** if the provider offers a model list. If the key field is empty, the app can use `MEETING2TXT_TEXT_SERVER_API_KEY` from its launch environment. Keys are sent as bearer tokens and require HTTPS. Clear the field and save to remove a stored key.

Before a remote job, the app asks you to confirm sending the displayed text and prompt to the selected provider.

### Redact private passages

Choose **Redact private information**, then **Review segments …**. Select segments by hand, or describe the information you want to redact and click **Find suggestions locally** for local analysis. The optional local model **Qwen2.5 1.5B Instruct** takes about **3.1 GB** to download. Local analysis uses the CPU and may take some time on long recordings. For OpenAI or a custom server, confirm sending the original segments before running the search.

Review the selected and unselected segments as well as the speaker names. Select **Export redacted copy …** and choose a format. Marked segments are replaced by `[private]` in the English export. The recording and original transcript remain available.

## Appearance, version and help

Under **Settings → Appearance**, choose light, dark or **Cyberpunk HUD**, the default for new installations. The app applies the colour scheme to all its windows and remembers it across launches. The version page includes the installed version, the GitHub repository, licences and update controls. The help page opens this guide locally.

## WhisperX environment

The installer sets up WhisperX in `~/.local/share/meeting2txt/whisperx-env`. The app detects it automatically. Rerun `bash install.sh` to repair a missing environment, or set `MEETING2TXT_WHISPERX_PYTHON` to the required interpreter before starting the app.

The tested configuration uses **WhisperX 3.8.6**, the German speech profile, Whisper **small**, and **int8** on the CPU. Offline transcription needs the local `Systran/faster-whisper-small` model, the German TorchAudio alignment model and the German NLTK sentence-boundary data (`punkt_tab`). Local speaker identification additionally needs `pyannote/speaker-diarization-community-1`.

## Troubleshoot with the session log

**Settings → Debug** displays the current session log. Copy the displayed text or the command for following this session in a terminal. To follow the most recently started session, run:

```sh
tail -F -- "${XDG_STATE_HOME:-$HOME/.local/state}/meeting2txt/latest.log"
```

Each launch creates a separate file. The app writes timestamps, component names and processing steps as they happen, so you can inspect the affected file after a crash. Entries cover model scans, download progress, cancellations, outcomes, recording, playback, transcription, text processing and update checks. Errors include their type and the HTTP status when available. API keys, audio content, transcript text and prompts are excluded from the log.

## Add an interface language

1. Copy the `locales/en/` directory to `locales/<code>/`, using the new language code. In `language.json`, set `"name"` to the language's own name, for example `{"name": "Français"}`.
2. In the UTF-8 JSON catalogues, keep the German text on the left and translate the value on the right. Keep all placeholders, such as `{name}`, exactly as written. Placeholders can be reordered in the translated sentence. In `numbers.json`, set the value for the German comma key to the target language's decimal separator, for example `{",": "."}` for English.
3. Translate `installer.tsv` for the installer and uninstaller. This catalogue works before Python is installed. Each line contains the source and its translation separated by one tab. Keep printf placeholders in their original order.
4. To include a translated offline guide, place `MANUAL.<code>.md` beside `MANUAL.en.md`. The app uses the English guide when a translation is missing.
5. Start the app, select the language in Settings and review the translated controls and messages.

## Tests

From the repository, use the recorder's Python environment to run the regression suite:

```sh
QT_QPA_PLATFORM=offscreen python -m unittest discover -s tests
```

The GUI tests use temporary recordings and controlled replacements for speech models. This makes actions such as cancellation, retry, import and export reproducible. The main-window screenshots in the README use demonstration data.
