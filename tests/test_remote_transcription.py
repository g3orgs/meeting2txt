"""Regression coverage for audio API uploads and transcript timestamps."""
import contextlib
import io
import json
import shutil
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import Mock, patch

import remote_transcription
from transcribe_worker import run, source_details
from transcripts import load_result


@unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg fehlt")
class RemoteTranscriptionTest(unittest.TestCase):
    def test_worker_uploads_chunks_and_saves_timestamps_on_the_recording_clock(self):
        requests = []

        def open_request(request, *, timeout):
            requests.append((request.full_url, request.data))
            return io.BytesIO(json.dumps({
                "segments": [{"start": .1, "end": .4, "text": "Test"}],
            }).encode())

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "meeting.wav"
            with wave.open(str(path), "wb") as stream:
                stream.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
                stream.writeframes(b"\x01\x00" * 24000)
            options = {"base_url": "http://spark:8000/v1", "model": "test-asr", "key": ""}
            opener = Mock(open=open_request)
            with (patch.object(remote_transcription, "CHUNK_SECONDS", 1),
                  patch.object(remote_transcription, "build_opener", return_value=opener),
                  contextlib.redirect_stdout(io.StringIO())):
                run(path, False, remote=options)
                run(path, False, remote=options)
            paths, files = source_details(path)
            segments = load_result(files, paths)
            self.assertEqual([item["start"] for item in segments], [.1, 1.1])
            self.assertEqual([item["text"] for item in segments], ["Test", "Test"])
            self.assertTrue(files.base_srt.is_file())
            self.assertEqual(len(requests), 2)
            for target, body in requests:
                self.assertEqual(target, "http://spark:8000/v1/audio/transcriptions")
                self.assertIn(b"test-asr", body)
                self.assertIn(b"verbose_json", body)
                self.assertIn(b"RIFF", body)

    def test_bearer_token_requires_https(self):
        with self.assertRaisesRegex(ValueError, "HTTPS"):
            list(remote_transcription.request_segments("http://server/v1/audio/transcriptions",
                                                       "test-asr", "secret", b"", 1))
