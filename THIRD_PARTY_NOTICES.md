# meeting2txt · Third-party notices / Hinweise zu Drittkomponenten

[English](#english) · [Deutsch](#deutsch)

## English

The code written for meeting2txt is licensed under Apache 2.0. The release archive contains source code, project resources, documentation and the installer. Python packages and system tools are installed separately. Model weights and language data are downloaded separately from their providers. [Application licence](LICENSE)

### Models and language data

| Component | Licence and source |
|---|---|
| Speech model `Systran/faster-whisper-small` | MIT. SYSTRAN provides a conversion of OpenAI's Whisper Small model. [Model card](https://huggingface.co/Systran/faster-whisper-small) · [Whisper Small](https://huggingface.co/openai/whisper-small) |
| German timestamp model `VOXPOPULI_ASR_BASE_10K_DE` | **CC BY-NC 4.0**, published by Changhan Wang and other VoxPopuli authors. The licence restricts use of this model to non-commercial purposes. [TorchAudio model description](https://docs.pytorch.org/audio/2.8/generated/torchaudio.pipelines.VOXPOPULI_ASR_BASE_10K_DE.html) · [Licence](https://creativecommons.org/licenses/by-nc/4.0/) |
| Optional speaker model `pyannote/speaker-diarization-community-1` | CC BY 4.0. Access requires approval on Hugging Face. [Model card, access conditions and attribution](https://huggingface.co/pyannote/speaker-diarization-community-1) · [Licence](https://creativecommons.org/licenses/by/4.0/) |
| Optional redaction model `Qwen/Qwen2.5-1.5B-Instruct` | Apache 2.0. [Model card at the revision used](https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct/tree/fb163acb387a011a0cd205b259aa1b253299a05d) |
| Sentence boundaries `punkt_tab` | Punkt Tokenizer Models by Jan Strunk and other contributors. The NLTK data index lists no separate licence for this package. The data are downloaded directly from the provider. [NLTK Data licence overview](https://github.com/nltk/nltk_data/blob/gh-pages/DATASET-LICENSES.md) |
| WhisperX voice activity detection (VAD) | The VAD model is supplied through the WhisperX package. Its package metadata list no separate licence for these weights. [WhisperX 3.8.6](https://pypi.org/project/whisperx/3.8.6/) |

Base transcription in the current configuration uses the CC-BY-NC timestamp model. The Apache licence for the application code grants no commercial usage rights to this model.

### Software dependencies

| Component | Licence and source |
|---|---|
| Python | Python Software Foundation License and included notices. [Python licence](https://docs.python.org/3/license.html) |
| PySide6 Essentials, Shiboken and Qt | Qt for Python is available under LGPLv3/GPLv3 or a commercial Qt licence. Individual Qt components carry additional notices. [Qt for Python](https://doc.qt.io/qtforpython-6/) · [Qt licences](https://doc.qt.io/qt-6/licenses-used-in-qt.html) |
| WhisperX | BSD-2-Clause. [Package and licence](https://pypi.org/project/whisperx/3.8.6/) |
| Faster-Whisper and CTranslate2 | MIT. [Faster-Whisper](https://github.com/SYSTRAN/faster-whisper/blob/master/LICENSE) · [CTranslate2](https://github.com/OpenNMT/CTranslate2/blob/master/LICENSE) |
| PyTorch, TorchAudio and TorchVision | PyTorch and TorchVision use BSD-3-Clause, TorchAudio uses BSD-2-Clause. The packages include additional notices. [PyTorch](https://github.com/pytorch/pytorch/blob/v2.8.0/LICENSE) · [TorchAudio](https://github.com/pytorch/audio/blob/v2.8.0/LICENSE) · [TorchVision](https://github.com/pytorch/vision/blob/v0.23.0/LICENSE) |
| Transformers, Tokenizers, Hugging Face Hub and Safetensors | Apache 2.0. [Transformers](https://github.com/huggingface/transformers/blob/main/LICENSE) · [Tokenizers](https://github.com/huggingface/tokenizers/blob/main/LICENSE) · [Hugging Face Hub](https://github.com/huggingface/huggingface_hub/blob/main/LICENSE) · [Safetensors](https://github.com/huggingface/safetensors/blob/main/LICENSE) |
| pyannote.audio and ONNX Runtime | MIT. [pyannote.audio](https://github.com/pyannote/pyannote-audio/blob/main/LICENSE) · [ONNX Runtime](https://github.com/microsoft/onnxruntime/blob/main/LICENSE) |
| NLTK library | Apache 2.0. [NLTK source](https://github.com/nltk/nltk/blob/develop/LICENSE.txt) |
| FFmpeg, ffprobe and ffplay | The licence depends on the build and may be LGPL or GPL. meeting2txt uses the programs supplied by the Linux distribution. [FFmpeg licensing](https://ffmpeg.org/legal.html) |
| PulseAudio tool pactl and the PulseAudio interface | The notices in the installed distribution package apply. [PulseAudio source](https://gitlab.freedesktop.org/pulseaudio/pulseaudio) |
| uv (optional Python installer) | MIT or Apache 2.0. [uv project](https://github.com/astral-sh/uv) |

The package manager resolves additional dependencies for these packages. For the licence texts of the Python packages actually installed, see each environment's `site-packages` directory, often under the package's `.dist-info/licenses` directory. The Linux distribution supplies notices for its system packages.

## Deutsch

Der eigene Code von meeting2txt steht unter [Apache 2.0](LICENSE).
Das Release-Archiv enthält Quellcode, eigene Ressourcen, Dokumentation und den
Installer. Python-Pakete und Systemprogramme werden separat installiert.
Modellgewichte und Sprachdaten werden separat von ihren Anbietern geladen.

### Modelle und Sprachdaten

| Komponente | Lizenz und Quelle |
|---|---|
| Sprachmodell `Systran/faster-whisper-small` | MIT. SYSTRAN stellt eine Konvertierung des OpenAI-Modells Whisper Small bereit. [Modellkarte](https://huggingface.co/Systran/faster-whisper-small) · [Whisper Small](https://huggingface.co/openai/whisper-small) |
| Deutsches Zeitstempelmodell `VOXPOPULI_ASR_BASE_10K_DE` | **CC BY-NC 4.0**, veröffentlicht von Changhan Wang und weiteren VoxPopuli-Autoren. Die Lizenz beschränkt die Nutzung des Modells auf nicht kommerzielle Zwecke. [TorchAudio-Modellbeschreibung](https://docs.pytorch.org/audio/2.8/generated/torchaudio.pipelines.VOXPOPULI_ASR_BASE_10K_DE.html) · [Lizenz](https://creativecommons.org/licenses/by-nc/4.0/) |
| Optionales Sprechermodell `pyannote/speaker-diarization-community-1` | CC BY 4.0. Der Zugang setzt die Freigabe auf Hugging Face voraus. [Modellkarte mit Zugangsbedingungen und Quellenangaben](https://huggingface.co/pyannote/speaker-diarization-community-1) · [Lizenz](https://creativecommons.org/licenses/by/4.0/) |
| Optionales Bereinigungsmodell `Qwen/Qwen2.5-1.5B-Instruct` | Apache 2.0. [Modellkarte der verwendeten Revision](https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct/tree/fb163acb387a011a0cd205b259aa1b253299a05d) |
| Satzgrenzen `punkt_tab` | Punkt Tokenizer Models von Jan Strunk und weiteren Mitwirkenden. Im NLTK-Datenverzeichnis ist für dieses Paket keine eigene Lizenz angegeben. Die Daten werden direkt vom Anbieter geladen. [Lizenzübersicht von NLTK Data](https://github.com/nltk/nltk_data/blob/gh-pages/DATASET-LICENSES.md) |
| WhisperX-Stimmerkennung (VAD) | Das VAD-Modell wird über das WhisperX-Paket bezogen. In dessen Paketmetadaten ist keine separate Lizenz für diese Gewichte ausgewiesen. [WhisperX 3.8.6](https://pypi.org/project/whisperx/3.8.6/) |

Die Basistranskription in der aktuellen Konfiguration verwendet das
CC-BY-NC-Zeitstempelmodell. Die Apache-Lizenz des App-Codes erteilt keine
kommerziellen Nutzungsrechte an diesem Modell.

### Software-Abhängigkeiten

| Komponente | Lizenz und Quelle |
|---|---|
| Python | Python Software Foundation License und enthaltene Hinweise. [Python-Lizenz](https://docs.python.org/3/license.html) |
| PySide6 Essentials, Shiboken und Qt | Qt for Python ist unter LGPLv3/GPLv3 oder kommerzieller Qt-Lizenz verfügbar. Einzelne Qt-Komponenten haben zusätzliche Hinweise. [Qt for Python](https://doc.qt.io/qtforpython-6/) · [Qt-Lizenzen](https://doc.qt.io/qt-6/licenses-used-in-qt.html) |
| WhisperX | BSD-2-Clause. [Paket und Lizenz](https://pypi.org/project/whisperx/3.8.6/) |
| Faster-Whisper und CTranslate2 | MIT. [Faster-Whisper](https://github.com/SYSTRAN/faster-whisper/blob/master/LICENSE) · [CTranslate2](https://github.com/OpenNMT/CTranslate2/blob/master/LICENSE) |
| PyTorch, TorchAudio und TorchVision | PyTorch und TorchVision unter BSD-3-Clause, TorchAudio unter BSD-2-Clause. Die Pakete enthalten zusätzliche Hinweise. [PyTorch](https://github.com/pytorch/pytorch/blob/v2.8.0/LICENSE) · [TorchAudio](https://github.com/pytorch/audio/blob/v2.8.0/LICENSE) · [TorchVision](https://github.com/pytorch/vision/blob/v0.23.0/LICENSE) |
| Transformers, Tokenizers, Hugging Face Hub und Safetensors | Apache 2.0. [Transformers](https://github.com/huggingface/transformers/blob/main/LICENSE) · [Tokenizers](https://github.com/huggingface/tokenizers/blob/main/LICENSE) · [Hugging Face Hub](https://github.com/huggingface/huggingface_hub/blob/main/LICENSE) · [Safetensors](https://github.com/huggingface/safetensors/blob/main/LICENSE) |
| pyannote.audio und ONNX Runtime | MIT. [pyannote.audio](https://github.com/pyannote/pyannote-audio/blob/main/LICENSE) · [ONNX Runtime](https://github.com/microsoft/onnxruntime/blob/main/LICENSE) |
| NLTK-Bibliothek | Apache 2.0. [NLTK-Code](https://github.com/nltk/nltk/blob/develop/LICENSE.txt) |
| FFmpeg, ffprobe und ffplay | Lizenz je nach Build, insbesondere LGPL oder GPL. meeting2txt verwendet die Programme aus der Linux-Distribution. [FFmpeg-Lizenzhinweise](https://ffmpeg.org/legal.html) |
| PulseAudio-Werkzeug pactl und PulseAudio-Schnittstelle | Die Lizenzhinweise des installierten Distributionspakets gelten. [PulseAudio-Quellcode](https://gitlab.freedesktop.org/pulseaudio/pulseaudio) |
| uv (optionaler Python-Installer) | MIT oder Apache 2.0. [uv-Projekt](https://github.com/astral-sh/uv) |

Weitere Abhängigkeiten installiert der Paketmanager beim Auflösen der oben
genannten Pakete. Die Lizenztexte der tatsächlich installierten Python-Pakete
liegen je nach Paket in der jeweiligen Umgebung unter `site-packages`, häufig
im zugehörigen `.dist-info/licenses`-Verzeichnis. Die Linux-Distribution
liefert die Hinweise ihrer Systempakete mit.
