"""Linux audio capture and encoding for meeting2txt."""
import json
import math
import os
import subprocess
import sys
import time
from session_log import component
from i18n import tr
from array import array

from PySide6.QtCore import QObject, QProcess, QTimer, Signal
from audio_formats import FORMATS

RATE = 48000
FRAME_BYTES = 4  # Two signed 16-bit mono samples on a common timeline.


log = component("audio")


def pactl(*args):
    result = subprocess.run(["pactl", *args], capture_output=True, text=True,
                            env={**os.environ, "LC_ALL": "C.UTF-8"}, timeout=3)
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or tr("Audioserver nicht erreichbar."))
    return result.stdout.strip()


def sources():
    inputs = json.loads(pactl("-f", "json", "list", "sources"))
    outputs = json.loads(pactl("-f", "json", "list", "sinks"))
    monitors = {item["monitor_source"]: item["description"] for item in outputs}
    microphones = {item["name"]: item["description"] for item in inputs
                   if item["name"] not in monitors}
    default_sink = pactl("get-default-sink")
    default_monitor = next((item["monitor_source"] for item in outputs
                            if item["name"] == default_sink), "")
    return microphones, monitors, pactl("get-default-source"), default_monitor


def capture_args(mic, monitor):
    # PulseAudio timestamps both devices against the same wall clock. Compensate
    # for startup offsets and drift before joining their samples into frames.
    epoch = f"{time.time():.6f}"
    args = ["-nostdin", "-loglevel", "error", "-copyts"]
    for name in (mic, monitor):
        args += ["-thread_queue_size", "128", "-f", "pulse", "-sample_rate", str(RATE),
                 "-channels", "1", "-fragment_size", "1920", "-probesize", "32",
                 "-analyzeduration", "0", "-i", name]
    filters = [f"[{i}:a]asetpts=PTS-{epoch}/TB,aresample=async=1000:first_pts=0[a{i}]"
               for i in range(2)]
    filters.append("[a0][a1]join=inputs=2:channel_layout=stereo:map=0.0-FL|1.0-FR[pcm]")
    return args + ["-filter_complex", ";".join(filters), "-map", "[pcm]",
                   "-f", "s16le", "-flush_packets", "1", "pipe:1"]


def encode_args(paths, tracks, fmt, quality):
    if not tracks or len(paths) != len(tracks):
        raise ValueError(tr("Für jede aktive Spur wird eine Zieldatei benötigt."))
    args = ["-nostdin", "-loglevel", "error", "-y", "-f", "s16le", "-ar", str(RATE),
            "-ac", "2", "-i", "pipe:0", "-filter_complex",
            "channelsplit=channel_layout=stereo[mic][out]"]
    if len(tracks) == 1:
        unused = "[out]" if tracks[0] == "Mikro" else "[mic]"
        args[-1] += f";{unused}anullsink"
    for track, path in zip(tracks, paths):
        label = "[mic]" if track == "Mikro" else "[out]"
        args += ["-map", label, "-ac", "1", *FORMATS[fmt][quality], str(path)]
    return args


def levels(pcm):
    samples = array("h")
    samples.frombytes(pcm)
    if sys.byteorder != "little":
        samples.byteswap()
    result = []
    for channel in (samples[::2], samples[1::2]):
        peak = max(max(channel), -min(channel))
        result.append(max(-60, 20 * math.log10(max(1, peak) / 32768)))
    return result


def silence_channels(pcm, muted):
    """Replace muted PCM samples without removing frames or changing the other channel."""
    if not any(muted):
        return pcm
    if all(muted):
        return bytes(len(pcm))
    data = bytearray(pcm)
    zeros = bytes(len(pcm) // FRAME_BYTES)
    for channel, silent in enumerate(muted):
        if silent:
            data[channel * 2::FRAME_BYTES] = zeros
            data[channel * 2 + 1::FRAME_BYTES] = zeros
    return bytes(data)


class Audio(QObject):
    meter = Signal(float, float)
    available = Signal(bool)
    # Send source messages to the UI so an existing status can follow a language change.
    problem = Signal(str)
    saved = Signal(bool, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.capture = None
        self.encoder = None
        self.ready = False
        self.writing = False
        self.tail = b""
        self.tail_muted = (False, False)
        self.muted = (False, False)
        self.last_data = 0.
        self.frames = 0
        self.watchdog = QTimer(self)
        self.watchdog.timeout.connect(self.check_capture)
        self.watchdog.start(1000)

    def close_capture(self):
        process, self.capture = self.capture, None
        if process:
            process.kill()
            process.waitForFinished(1500)
            process.deleteLater()
        self.ready = False
        self.tail = b""
        self.tail_muted = (False, False)
        self.available.emit(False)
        self.meter.emit(-60, -60)

    def start_preview(self, mic, monitor):
        self.close_capture()
        log.info(tr("FFmpeg-Audiovorschau startet"))
        process = QProcess(self)
        self.capture = process
        process.readyReadStandardOutput.connect(lambda: self.read_audio(process))
        process.finished.connect(lambda *_: self.capture_failed(process))
        process.errorOccurred.connect(lambda _: self.capture_failed(process))
        self.last_data = time.monotonic()
        process.start("ffmpeg", capture_args(mic, monitor))

    def capture_failed(self, process, reason=""):
        if process is not self.capture:
            return
        log.warning(tr("Audioquelle unterbrochen · Zeitüberschreitung=%s"), bool(reason))
        detail = bytes(process.readAllStandardError()).decode(errors="replace").strip()
        self.close_capture()
        self.stop()
        self.problem.emit(reason or detail or "Audioquelle unterbrochen. Quellen bitte aktualisieren.")

    def check_capture(self):
        if self.capture and time.monotonic() - self.last_data > 5:
            self.capture_failed(self.capture, "Die Audioquelle liefert keine Daten mehr.")

    def read_audio(self, process):
        if process is not self.capture:
            return
        previous_tail = bool(self.tail)
        previous_mute = self.tail_muted
        data = self.tail + bytes(process.readAllStandardOutput())
        length = len(data) // FRAME_BYTES * FRAME_BYTES
        self.tail = data[length:]
        # A partial frame can straddle a mute change. Keep either side's mute
        # for that frame so unmuting cannot reveal a buffered sample.
        self.tail_muted = (tuple(a or b for a, b in zip(previous_mute, self.muted))
                           if previous_tail and not length else self.muted)
        if not length:
            return
        data = data[:length]
        self.last_data = time.monotonic()
        if not self.ready:
            self.ready = True
            log.info(tr("Erste Audiodaten empfangen"))
            self.available.emit(True)
        if self.writing:
            recorded = silence_channels(data, self.muted)
            if previous_tail and any(previous_mute):
                recorded = silence_channels(recorded[:FRAME_BYTES], previous_mute) + recorded[FRAME_BYTES:]
            if self.encoder.bytesToWrite() > RATE * FRAME_BYTES * 5 or self.encoder.write(recorded) < 0:
                self.stop()
                self.problem.emit("Schreiben zu langsam oder unterbrochen. Aufnahme gestoppt.")
            else:
                self.frames += length // FRAME_BYTES
        self.meter.emit(*levels(data))

    def set_muted(self, mic, output):
        muted = (bool(mic), bool(output))
        if muted == self.muted:
            return
        # Drain samples captured under the previous state before allowing sound
        # again. Device preview and meters always retain the original signal.
        if self.capture and self.writing:
            self.read_audio(self.capture)
        self.muted = muted
        log.info(tr("Aufnahmestummschaltung · Mikrofon=%s · Gespräch=%s"), *muted)

    def start(self, paths, tracks=("Mikro", "Gespräch"), fmt="opus", quality="32 kbit/s", *, muted=(False, False)):
        if self.encoder or not self.ready:
            raise RuntimeError(tr("Audioquellen sind noch nicht bereit."))
        self.set_muted(*muted)
        process = QProcess(self)
        log.info(tr("FFmpeg-Encoder startet · Format=%s · Spuren=%d"), fmt, len(tracks))
        process.start("ffmpeg", encode_args(paths, tracks, fmt, quality))
        if not process.waitForStarted(2000):
            log.error(tr("FFmpeg-Encoder konnte nicht starten"))
            process.deleteLater()
            raise RuntimeError(tr("FFmpeg konnte nicht gestartet werden."))
        self.encoder = process
        self.frames = 0
        self.writing = True
        process.finished.connect(lambda code, _: self.encoder_finished(process, code))

    def stop(self):
        if self.writing:
            log.info(tr("FFmpeg-Encoder finalisiert die Aufnahme · Frames=%d"), self.frames)
            self.writing = False
            self.encoder.closeWriteChannel()

    def encoder_finished(self, process, code):
        detail = bytes(process.readAllStandardError()).decode(errors="replace").strip()
        ok = code == 0 and self.frames > 0 and not self.writing
        log.info(tr("FFmpeg-Encoder beendet · Exit=%d · Frames=%d · Erfolg=%s"), code, self.frames, ok)
        self.writing = False
        self.encoder = None
        process.deleteLater()
        self.saved.emit(ok, detail)
