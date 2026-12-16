"""Verify live muting against encoded audio, not only checkbox state."""
import importlib.util
import math
import os
import shutil
import struct
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch


class CaptureBuffer:
    pending = b""

    def readAllStandardOutput(self):
        data, self.pending = self.pending, b""
        return data


@unittest.skipUnless(importlib.util.find_spec("PySide6"), "Qt required")
class LiveMuteTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        with patch.dict(os.environ, {"QT_QPA_PLATFORM": "offscreen"}):
            cls.app = QApplication.instance() or QApplication([])

    def audio(self):
        from audio import Audio
        audio = Audio()
        audio.watchdog.stop()
        audio.capture = CaptureBuffer()
        audio.ready = True
        def cleanup():
            from PySide6.QtCore import QProcess
            audio.capture = None
            if isinstance(audio.encoder, QProcess):
                process = audio.encoder
                audio.stop()
                if not process.waitForFinished(3000):
                    process.kill()
                    process.waitForFinished(1000)
            audio.deleteLater()
        self.addCleanup(cleanup)
        return audio

    def feed(self, audio, data):
        audio.capture.pending += data
        audio.read_audio(audio.capture)
        self.app.processEvents()

    def wait(self, predicate):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            self.app.processEvents()
            if predicate():
                return
            time.sleep(.005)
        self.fail("Audio encoder did not finish")

    def test_unmuting_drains_buffer_and_silences_a_frame_split_across_mute_changes(self):
        audio = self.audio()
        writes = []
        audio.encoder = Mock()
        audio.encoder.bytesToWrite.return_value = 0
        audio.encoder.write.side_effect = lambda data: writes.append(data) or len(data)
        audio.writing = True
        frame = struct.pack("<hh", 12345, -23456)
        audio.set_muted(True, False)
        self.feed(audio, frame[:1])
        audio.set_muted(False, False)
        self.feed(audio, frame[1:] + frame)
        self.assertEqual(b"".join(writes), struct.pack("<hh", 0, -23456) + frame)
        writes.clear()
        audio.set_muted(False, True)
        self.feed(audio, frame[:3])
        audio.set_muted(False, False)
        self.feed(audio, frame[3:])
        self.assertEqual(b"".join(writes), struct.pack("<hh", 12345, 0))
        writes.clear()
        audio.set_muted(True, True)
        audio.capture.pending = frame * 3
        audio.set_muted(False, False)
        self.feed(audio, frame)
        self.assertEqual(b"".join(writes), bytes(12) + frame)
        self.assertEqual(audio.frames, 7)

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg required")
    def test_encoded_tracks_keep_duration_and_mute_only_the_selected_channel(self):
        from audio import FRAME_BYTES, RATE, silence_channels
        from audio_formats import DEFAULT_QUALITY
        count = RATE // 2
        tone = b"".join(struct.pack("<hh", round(12000 * math.sin(2 * math.pi * 440 * n / RATE)),
                                    round(9000 * math.sin(2 * math.pi * 880 * n / RATE)))
                         for n in range(count))
        states = [(False, False), (True, False), (False, True), (True, True), (False, False)]
        expected = b"".join(silence_channels(tone, muted) for muted in states)
        for fmt in ("flac", "opus", "mp3", "ogg"):
            with self.subTest(format=fmt), tempfile.TemporaryDirectory() as directory:
                audio = self.audio()
                meters, saved = [], []
                audio.meter.connect(lambda mic, out: meters.append((mic, out)))
                audio.saved.connect(lambda ok, detail: saved.append((ok, detail)))
                paths = [Path(directory) / (name + "." + fmt) for name in ("mic", "conversation")]
                audio.start(paths, fmt=fmt, quality=DEFAULT_QUALITY[fmt])
                for muted in states:
                    before = audio.frames
                    audio.set_muted(*muted)
                    self.assertEqual(audio.frames, before)
                    self.feed(audio, tone[:7])
                    self.feed(audio, tone[7:])
                audio.stop()
                self.wait(lambda: bool(saved))
                self.assertEqual(saved, [(True, "")])
                self.assertEqual(audio.frames, count * len(states))
                self.assertTrue(all(mic > -15 and out > -15 for mic, out in meters[1::2]))
                decoded = []
                for path in paths:
                    result = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-f", "s16le",
                                             "-ac", "1", "-ar", str(RATE), "pipe:1"],
                                            capture_output=True, check=True, timeout=8)
                    decoded.append(result.stdout)
                self.assertEqual(len(decoded[0]), len(decoded[1]))
                self.assertLessEqual(abs(len(decoded[0]) // 2 - audio.frames), RATE // 100)
                for channel, pcm in enumerate(decoded):
                    if fmt == "flac":
                        target = b"".join(expected[n + 2 * channel:n + 2 * channel + 2]
                                          for n in range(0, len(expected), FRAME_BYTES))
                        self.assertEqual(pcm, target)
                    samples = struct.unpack("<" + "h" * (len(pcm) // 2), pcm)
                    for step, muted in enumerate(states):
                        # Allow codec ringing at the edges; the middle must be silent.
                        middle = samples[step * count + RATE // 5:(step + 1) * count - RATE // 5]
                        peak = max(map(abs, middle))
                        self.assertLess(peak, 40) if muted[channel] else self.assertGreater(peak, 4000)

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg required")
    def test_recording_can_start_with_both_tracks_muted_then_resume_without_a_gap(self):
        from audio import RATE
        with tempfile.TemporaryDirectory() as directory:
            audio = self.audio()
            saved = []
            audio.saved.connect(lambda *args: saved.append(args))
            paths = [Path(directory) / (name + ".flac") for name in ("mic", "conversation")]
            audio.start(paths, fmt="flac", quality="Standard", muted=(True, True))
            self.feed(audio, struct.pack("<hh", 10000, -11000) * (RATE // 4))
            audio.set_muted(False, False)
            self.feed(audio, struct.pack("<hh", 12000, -13000) * (RATE // 4))
            audio.stop()
            self.wait(lambda: bool(saved))
            self.assertTrue(saved[0][0])
            for channel, path in enumerate(paths):
                pcm = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-f", "s16le", "pipe:1"],
                                     capture_output=True, check=True, timeout=8).stdout
                self.assertEqual(pcm[:RATE // 2], bytes(RATE // 2))
                self.assertEqual(pcm[RATE // 2:], struct.pack("<h", (12000, -13000)[channel]) * (RATE // 4))
