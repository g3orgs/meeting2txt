"""Play recording tracks on one timeline with FFmpeg and ffplay."""
import re
import tempfile
import wave
from i18n import tr
from session_log import component
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PySide6.QtCore import QProcess, Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QCheckBox, QDialog, QHBoxLayout, QLabel, QSlider, QStyle, QVBoxLayout, QWidget

from cyber_button import CyberButton
from speaker_names import apply_names, load_assignments
from transcripts import TranscriptFiles, load_result


def playback_transcript(recording):
    files = TranscriptFiles.for_recording(recording)
    paths = recording.paths
    try:
        speakers = load_result(files, paths, speakers=True)
    except (OSError, ValueError, RuntimeError):
        speakers = None
    if speakers:
        try:
            return apply_names(speakers, load_assignments(files), localize=True)
        except (OSError, ValueError):
            return apply_names(speakers, {}, localize=True)
    return apply_names(load_result(files, paths) or [], {}, localize=True)


log = component("wiedergabe")


class SeekSlider(QSlider):
    def move_to(self, event):
        position = round(event.position().x())
        if self.layoutDirection() == Qt.LayoutDirection.RightToLeft:
            position = self.width() - position
        self.setValue(QStyle.sliderValueFromPosition(
            self.minimum(), self.maximum(), position, self.width(), self.invertedAppearance()))

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.setSliderDown(True)
            self.move_to(event)
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.isSliderDown():
            self.move_to(event)
            event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.isSliderDown():
            self.move_to(event)
            self.setSliderDown(False)
            event.accept()
        else:
            super().mouseReleaseEvent(event)


class PlaybackControls(QWidget):
    position_changed = Signal(int)
    transcript_requested = Signal()

    def __init__(self, paths, track_names, parent=None, *, standalone=False):
        super().__init__(parent)
        self.paths = paths
        self.track_names = track_names
        self.status_message = ("", {})
        self.temp = tempfile.TemporaryDirectory(prefix="meeting2txt-play-")
        self.audio_path = Path(self.temp.name) / "wiedergabe.wav"
        self.duration = self.position = 0
        self.progress = b""
        self.play_start = 0
        self.pending_seek = None
        self.segments = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        tracks = QHBoxLayout()
        self.tracks = []
        for _ in self.track_names:
            checkbox = QCheckBox()
            checkbox.setChecked(True)
            checkbox.toggled.connect(self.change_tracks)
            self.tracks.append(checkbox)
            tracks.addWidget(checkbox)
        tracks.addStretch()
        layout.addLayout(tracks)
        self.slider = SeekSlider(Qt.Orientation.Horizontal)
        self.slider.setObjectName("playbackSeek")
        self.slider.setSingleStep(15000)
        self.slider.setEnabled(False)
        self.slider.valueChanged.connect(self.seek)
        self.slider.sliderReleased.connect(lambda: self.seek(self.slider.value()))
        layout.addWidget(self.slider)
        row = QHBoxLayout()
        self.toggle = CyberButton()
        self.toggle.clicked.connect(self.toggle_playback)
        row.addWidget(self.toggle)
        row.addStretch()
        self.clock = QLabel("00:00 / 00:00")
        row.addWidget(self.clock)
        layout.addLayout(row)
        self.stop_button = CyberButton()
        self.stop_button.setEnabled(False)
        self.stop_button.clicked.connect(self.reset_playback)
        row.insertWidget(1, self.stop_button)
        self.transcript_button = None
        if standalone:
            self.transcript_button = CyberButton()
            self.transcript_button.clicked.connect(self.transcript_requested)
            row.insertWidget(2, self.transcript_button)
        self.subtitle = QLabel()
        self.subtitle.setTextFormat(Qt.TextFormat.PlainText)
        self.subtitle.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse |
                                              Qt.TextInteractionFlag.TextSelectableByKeyboard)
        self.subtitle.setWordWrap(True)
        self.subtitle.setMinimumHeight(52)
        self.subtitle.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.subtitle.hide()
        layout.addWidget(self.subtitle)
        self.hint = QLabel()
        self.hint.setObjectName("subtle")
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        for key, action in ((Qt.Key.Key_Left, lambda: self.skip(-15000)),
                            (Qt.Key.Key_Right, lambda: self.skip(15000)),
                            (Qt.Key.Key_Space, self.toggle_playback)):
            shortcut = QShortcut(QKeySequence(key), self)
            if not standalone:
                shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.setAutoRepeat(False)
            shortcut.activated.connect(action)
        self.player = QProcess(self)
        self.player.readyReadStandardError.connect(self.read_progress)
        self.player.finished.connect(self.playback_finished)
        self.player.errorOccurred.connect(self.process_error)
        self.encoder = QProcess(self)
        self.encoder.finished.connect(self.prepared)
        self.encoder.errorOccurred.connect(self.process_error)
        self.retranslate_ui()

    def retranslate_ui(self):
        for checkbox, track in zip(self.tracks, self.track_names):
            checkbox.setText(tr(track))
        self.slider.setAccessibleName(tr("Wiedergabeposition"))
        self.toggle.setText(tr("Pause") if self.is_playing() else tr("Abspielen"))
        self.stop_button.setText(tr("Stopp"))
        if self.transcript_button:
            self.transcript_button.setText(tr("Transkript"))
            self.transcript_button.setToolTip(tr("Zum Transkriptfenster dieser Aufnahme wechseln"))
        self.hint.setText(tr("← / →  15 Sek. springen   ·   Leertaste  Play/Pause"))
        template, values = self.status_message
        self.set_status(template, **values)

    def set_status(self, template, **values):
        self.status_message = template, values
        self.status.setText(tr(template, **values))

    def prepare(self):
        log.info(tr("Audiomix wird vorbereitet"))
        self.set_status("Wiedergabe wird vorbereitet …")
        self.toggle.setEnabled(False)
        args = ["-nostdin", "-loglevel", "error", "-y"]
        for path in self.paths:
            args.extend(["-i", str(path.resolve())])
        if len(self.paths) == 2:
            # Keep each mono track on its own channel so switching does not
            # require rebuilding the timeline. amix pads the shorter input.
            args.extend(["-filter_complex",
                         "[0:a]pan=stereo|c0=c0[left];[1:a]pan=stereo|c1=c0[right];"
                         "[left][right]amix=inputs=2:duration=longest:normalize=0"])
        self.encoder.start("ffmpeg", [*args, "-vn", "-c:a", "pcm_s16le", str(self.audio_path)])

    def prepared(self, code, _status):
        log.info(tr("Audiomix beendet · Exit=%d"), code)
        self.toggle.setEnabled(True)
        if code:
            self.pending_seek = None
            self.set_status("Wiedergabe konnte nicht vorbereitet werden.")
            return
        try:
            with wave.open(str(self.audio_path), "rb") as source:
                self.duration = round(1000 * source.getnframes() / source.getframerate())
        except (OSError, EOFError, wave.Error) as error:
            self.pending_seek = None
            self.set_status("Wiedergabe konnte nicht geöffnet werden: {error}", error=error)
            return
        self.slider.setRange(0, self.duration)
        self.slider.setEnabled(bool(self.duration))
        self.stop_button.setEnabled(bool(self.duration))
        if self.pending_seek is not None:
            target, self.pending_seek = self.pending_seek, None
            self.set_position(target)
        if not self.duration:
            self.set_status("Die Aufnahme ist leer.")
            return
        self.change_tracks()
        if self.toggle.isEnabled() and self.position < self.duration:
            self.play()

    def change_tracks(self, *_):
        enabled = any(track.isChecked() for track in self.tracks)
        self.toggle.setEnabled(enabled and self.encoder.state() == QProcess.ProcessState.NotRunning)
        playing = self.is_playing()
        self.stop()
        self.show_subtitle(self.position)
        self.position_changed.emit(self.position)
        if self.encoder.state() == QProcess.ProcessState.NotRunning:
            self.set_status("" if enabled else "Wähle mindestens eine Tonspur.")
        if enabled and playing and self.position < self.duration:
            self.play()

    def set_position(self, value):
        self.position = max(0, min(value, self.duration))
        self.slider.blockSignals(True)
        self.slider.setValue(self.position)
        self.slider.blockSignals(False)
        self.show_clock(self.position)

    def show_clock(self, value):
        def stamp(milliseconds):
            minutes, seconds = divmod(milliseconds // 1000, 60)
            return f"{minutes:02d}:{seconds:02d}"
        self.clock.setText(f"{stamp(value)} / {stamp(self.duration)}")
        self.show_subtitle(value)
        self.position_changed.emit(value)

    def show_subtitle(self, value):
        if not self.segments:
            return
        seconds = value / 1000
        lines = []
        for segment in self.segments:
            if segment["start"] <= seconds < segment["end"] and self.tracks[segment["track"]].isChecked():
                speaker = segment["speaker"]
                lines.append(f"{speaker}: {segment['text']}" if speaker else segment["text"])
        text = "\n".join(lines)
        if self.subtitle.text() != text and not self.subtitle.hasSelectedText():
            self.subtitle.setText(text)

    def seek(self, value):
        self.show_clock(value)
        if self.slider.isSliderDown():
            return
        playing = self.is_playing()
        self.stop()
        self.set_position(value)
        if playing and self.position < self.duration:
            self.play()

    def jump_to(self, value):
        """Start at an exact transcript time, including before the mix is ready."""
        value = max(0, value)
        if self.encoder.state() != QProcess.ProcessState.NotRunning:
            self.pending_seek = value
            return
        if not self.duration:
            self.pending_seek = value
            self.prepare()
            return
        playing = self.is_playing()
        self.seek(value)
        if not playing and self.toggle.isEnabled() and self.position < self.duration:
            self.play()

    def skip(self, offset):
        if self.duration and not self.slider.isSliderDown():
            self.seek(max(0, min(self.position + offset, self.duration)))

    def is_playing(self):
        return self.player.state() != QProcess.ProcessState.NotRunning

    def toggle_playback(self):
        if not self.toggle.isEnabled():
            return
        if not self.duration:
            self.prepare()
            return
        if self.is_playing():
            self.stop()
        else:
            if self.position >= self.duration:
                self.set_position(0)
            self.play()

    def play(self):
        log.info(tr("Wiedergabe angefordert"))
        self.progress = b""
        self.play_start = self.position
        args = ["-loglevel", "error", "-stats", "-nodisp", "-autoexit",
                "-ss", f"{self.position / 1000:.3f}"]
        if len(self.tracks) == 2:
            channels = [f"c{index}" for index, track in enumerate(self.tracks) if track.isChecked()]
            mix = "+".join(channels)
            args.extend(["-af", f"pan=mono|c0<{mix}"])
        self.player.start("ffplay", [*args, str(self.audio_path)])
        self.toggle.setText(tr("Pause"))

    def read_progress(self):
        self.progress += bytes(self.player.readAllStandardError())
        lines = re.split(rb"[\r\n]", self.progress)
        self.progress = lines.pop()[-4096:]
        if self.slider.isSliderDown():
            return
        for line in reversed(lines):
            match = re.match(rb"\s*(-?\d+(?:\.\d+)?)\s+M-A:", line)
            if match:
                self.set_position(max(self.play_start, round(float(match[1]) * 1000)))
                break

    def playback_finished(self, code, status):
        log.info(tr("Player beendet · Exit=%d · Status=%s"), code, status.name)
        self.toggle.setText(tr("Abspielen"))
        if status == QProcess.ExitStatus.NormalExit:
            if code:
                self.set_status("Audioausgabe fehlgeschlagen.")
            else:
                self.set_position(self.duration)

    def process_error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self.pending_seek = None
            self.set_status("Wiedergabe konnte nicht gestartet werden.")
            self.toggle.setText(tr("Abspielen"))
            self.toggle.setEnabled(any(track.isChecked() for track in self.tracks))

    def stop(self):
        if self.is_playing():
            self.player.kill()
            self.player.waitForFinished(1000)

    def reset_playback(self):
        self.stop()
        self.set_position(0)

    def cleanup(self):
        if self.encoder.state() != QProcess.ProcessState.NotRunning:
            self.encoder.blockSignals(True)
            self.encoder.kill()
            self.encoder.waitForFinished(1000)
        self.stop()
        self.temp.cleanup()


class PlaybackDialog(QDialog):
    def __init__(self, recording, parent=None):
        super().__init__(parent)
        self.setWindowTitle(recording.title or tr("Aufnahme anhören"))
        self.resize(500, 140)
        layout = QVBoxLayout(self)
        names = ["Mikrofon" if track == "Mikro" else "Gesprächston" for track in recording.tracks]
        self.controls = PlaybackControls(recording.paths, names, self, standalone=True)
        self.controls.transcript_requested.connect(self.accept)
        layout.addWidget(self.controls)
        self.transcript_executor = ThreadPoolExecutor(max_workers=1)
        self.transcript = self.transcript_executor.submit(playback_transcript, recording)
        self.transcript_timer = QTimer(self)
        self.transcript_timer.setInterval(100)
        self.transcript_timer.timeout.connect(self.collect_transcript)
        self.transcript_timer.start()
        self.finished.connect(self.cleanup)
        self.controls.prepare()

    def collect_transcript(self):
        if not self.transcript.done():
            return
        self.transcript_timer.stop()
        try:
            self.controls.segments = self.transcript.result()
        except (OSError, ValueError, RuntimeError):
            return
        self.controls.subtitle.setVisible(bool(self.controls.segments))
        self.controls.show_subtitle(self.controls.position)

    def cleanup(self):
        self.transcript_timer.stop()
        self.transcript_executor.shutdown(wait=False, cancel_futures=True)
        self.controls.cleanup()
