"""Exercise actual mouse clicks, text selection and playback preparation."""
import importlib.util
import os
import shutil
import tempfile
import time
import unittest
import wave
from pathlib import Path
from unittest.mock import patch


@unittest.skipUnless(importlib.util.find_spec("PySide6"), "Qt required")
class TranscriptSeekTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        with patch.dict(os.environ, {"QT_QPA_PLATFORM": "offscreen"}):
            cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from PySide6.QtCore import QSettings
        from i18n import get_language, set_language
        from transcription_ui import TranscriptDialog
        from transcripts import TranscriptFiles, save_result
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.addCleanup(set_language, get_language())
        root = Path(temporary.name)
        source = root / "Demo.wav"
        with wave.open(str(source), "wb") as stream:
            stream.setparams((1, 2, 48000, 0, "NONE", "not compressed"))
            stream.writeframes(bytes(8 * 48000 * 2))
        files = TranscriptFiles.for_import(source)
        parts = [{"start": 3.725, "end": 6.5, "text": "Long wrapped text " * 30,
                  "speaker": "Sprecher 1", "track": 0, "words": []},
                 {"start": .25, "end": .5, "text": "  ", "speaker": "", "track": 0, "words": []},
                 {"start": 1.125, "end": 2.5, "text": "First spoken sentence", "speaker": "Sprecher 2",
                  "track": 0, "words": []}]
        save_result(files, [source], parts)
        save_result(files, [source], parts, speakers=True)
        settings = QSettings(str(root / "settings.ini"), QSettings.Format.IniFormat)
        settings.setValue("transcript/backend", "openai")
        self.dialog = TranscriptDialog(source, settings)
        self.dialog.show()
        self.addCleanup(self.dialog.close)
        self.wait(lambda: not self.dialog.file_tasks)

    def wait(self, predicate):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            self.app.processEvents()
            if predicate():
                return
            time.sleep(.005)
        self.fail("Timed out waiting for transcript/player")

    def point(self, row, offset):
        from PySide6.QtGui import QTextCursor
        preview = self.dialog.preview
        cursor = QTextCursor(preview.document().findBlockByNumber(row))
        cursor.setPosition(cursor.position() + offset)
        preview.setTextCursor(cursor)
        preview.ensureCursorVisible()
        self.app.processEvents()
        return preview.cursorRect(cursor).center()

    def click(self, row, offset=4):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        QTest.mouseClick(self.dialog.preview.viewport(), Qt.MouseButton.LeftButton, pos=self.point(row, offset))
        self.app.processEvents()

    def test_timecode_click_uses_exact_segment_start_in_both_languages_and_variants(self):
        from i18n import set_language
        for language in ("de", "en"):
            set_language(language)
            self.dialog.retranslate_ui()
            for speakers in (False, True):
                self.dialog.variant.setCurrentIndex(self.dialog.variant.findData(speakers))
                with patch.object(self.dialog.playback, "jump_to") as jump:
                    self.click(1)
                    jump.assert_called_once_with(3725)
                with patch.object(self.dialog.playback, "jump_to") as jump:
                    self.click(0)
                    jump.assert_called_once_with(1125)

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg required")
    def test_first_click_prepares_audio_then_plays_from_the_requested_time(self):
        player = self.dialog.playback
        self.assertEqual(player.duration, 0)
        positions = []
        with patch.object(player, "play", side_effect=lambda: positions.append(player.position)):
            self.click(1)
            self.wait(lambda: bool(positions))
            self.assertEqual(player.duration, 8000)
            self.assertEqual(positions, [3725])
            self.assertEqual(player.slider.value(), 3725)
            self.assertEqual(player.position, 3725)
            self.assertIsNone(player.pending_seek)
            self.click(0)
            self.assertEqual(positions, [3725, 1125])
            self.assertEqual(player.slider.value(), 1125)

    def test_text_selection_copy_and_playback_highlighting_do_not_seek(self):
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QTextCursor
        from PySide6.QtTest import QTest
        preview = self.dialog.preview
        with patch.object(self.dialog.playback, "jump_to") as jump:
            self.click(0, 20)
            jump.assert_not_called()
            start = self.point(0, 2)
            end = self.point(0, 25)
            QTest.mousePress(preview.viewport(), Qt.MouseButton.LeftButton, pos=start)
            self.dialog.follow_playback(3800)
            QTest.mouseMove(preview.viewport(), end, delay=20)
            QTest.mouseRelease(preview.viewport(), Qt.MouseButton.LeftButton, pos=end)
            self.assertTrue(preview.textCursor().hasSelection())
            selected = preview.textCursor().selectedText()
            self.dialog.follow_playback(1250)
            self.assertEqual(preview.textCursor().selectedText(), selected)
            preview.copy()
            self.assertEqual(self.app.clipboard().text(), selected)
            jump.assert_not_called()
            # A programmatic cursor move and the player's highlighting must not
            # feed back into a seek, including when there is no selection.
            preview.setTextCursor(QTextCursor(preview.document().findBlockByNumber(1)))
            self.dialog.follow_playback(4000)
            jump.assert_not_called()

    def test_repeated_clicks_while_preparing_keep_only_the_latest_target(self):
        from PySide6.QtCore import QProcess
        player = self.dialog.playback
        with patch.object(player.encoder, "state", return_value=QProcess.ProcessState.Running):
            self.click(0)
            self.click(1)
        self.assertEqual(player.pending_seek, 3725)

    def test_jump_during_playback_restarts_once_and_keeps_track_choices(self):
        player = self.dialog.playback
        player.duration = 8000
        player.slider.setRange(0, player.duration)
        with (patch.object(player, "is_playing", side_effect=[True, True]),
              patch.object(player, "stop") as stop, patch.object(player, "play") as play):
            self.click(1)
            self.assertEqual(player.position, 3725)
            stop.assert_called_once()
            play.assert_called_once()
        player.tracks[0].setChecked(False)
        with patch.object(player, "play") as play:
            self.click(0)
            self.assertEqual(player.position, 1125)
            play.assert_not_called()
            self.assertFalse(player.tracks[0].isChecked())
