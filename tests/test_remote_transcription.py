"""Regression coverage for audio API uploads and transcript timestamps."""
import contextlib
import io
import json
import shutil
import tempfile
import unittest
import wave
from pathlib import Path
from email import policy
from email.parser import BytesParser
from unittest.mock import Mock, patch

import remote_transcription
from transcribe_worker import run, source_details
from transcripts import load_result, save_result


def fields(request):
    message = BytesParser(policy=policy.default).parsebytes(
        b"Content-Type: " + request.headers["Content-type"].encode() + b"\r\n\r\n" + request.data)
    result = {}
    for part in message.iter_parts():
        name = part.get_param("name", header="content-disposition")
        result.setdefault(name, []).append(part.get_payload(decode=True))
    return result


def audio_file(path, seconds=1.5):
    with wave.open(str(path), "wb") as stream:
        stream.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        stream.writeframes(b"\x01\x00" * round(16000 * seconds))


@unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg fehlt")
class RemoteTranscriptionTest(unittest.TestCase):
    def test_gpt_transcribe_uses_json_and_plural_language_hints_with_approximate_times(self):
        requests = []

        def respond(request, **kwargs):
            requests.append(fields(request))
            return io.BytesIO(b'{"text":"Cloud text","languages":[{"code":"de"}]}')

        with patch.object(remote_transcription, "build_opener", return_value=Mock(open=respond)):
            result = list(remote_transcription.request_segments(
                remote_transcription.endpoint(remote_transcription.OPENAI_URL), "gpt-transcribe", "demo", b"audio", 2))
        self.assertEqual(requests[0]["response_format"], [b"json"])
        self.assertEqual(requests[0]["languages[]"], [b"de"])
        self.assertNotIn("language", requests[0])
        self.assertEqual(result, [{"start": 0, "end": 2, "text": "Cloud text", "timing": "approximate"}])

    def test_new_and_legacy_models_use_their_own_response_formats(self):
        for model, fmt in (("whisper-1", b"verbose_json"), ("gpt-4o-transcribe", b"json"),
                           ("gpt-4o-mini-transcribe", b"json")):
            requests = []
            def respond(request, **kwargs):
                requests.append(fields(request))
                return io.BytesIO(b'{"text":"Demo","segments":[{"start":0,"end":1,"text":"Demo"}]}')
            with self.subTest(model=model), patch.object(remote_transcription, "build_opener", return_value=Mock(open=respond)):
                list(remote_transcription.request_segments(remote_transcription.endpoint(remote_transcription.OPENAI_URL),
                                                          model, "demo", b"audio", 1))
            self.assertEqual(requests[0]["response_format"], [fmt])
            self.assertEqual(requests[0]["language"], [b"de"])

    def test_cloud_speakers_reuse_base_without_loading_local_models_or_changing_base_text(self):
        calls = []
        def respond(request, **kwargs):
            calls.append(fields(request))
            return io.BytesIO(b'{"segments":[{"start":0.1,"end":0.6,"text":"First voice","speaker":"A"},'
                              b'{"start":0.7,"end":1.4,"text":"Second voice","speaker":"B"}]}')
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "meeting.wav"
            audio_file(path)
            paths, files = source_details(path)
            base = [{"start": 0, "end": 1.5, "text": "Original cloud text", "speaker": "", "words": [], "track": 0}]
            save_result(files, paths, base)
            original = files.base_json.read_bytes()
            with (patch.object(remote_transcription, "build_opener", return_value=Mock(open=respond)),
                  patch("speech.diarize", side_effect=AssertionError("Cloud must not load local speaker models")),
                  contextlib.redirect_stdout(io.StringIO())):
                options = {"base_url": remote_transcription.OPENAI_URL, "model": "gpt-transcribe", "key": "demo"}
                run(path, True, remote=options)
                run(path, True, remote=options)
            self.assertEqual(files.base_json.read_bytes(), original)
            self.assertEqual(load_result(files, paths), base)
            enriched = load_result(files, paths, speakers=True)
            self.assertEqual([s["speaker"] for s in enriched], ["Sprecher 1", "Sprecher 2"])
            self.assertIn("Sprecher 2", files.speakers_srt.read_text())
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0]["model"], [b"gpt-4o-transcribe-diarize"])
            self.assertEqual(calls[0]["response_format"], [b"diarized_json"])
            self.assertEqual(calls[0]["chunking_strategy"], [b"auto"])

    def test_separate_cloud_models_and_combined_diarization_publish_both_variants(self):
        for model, expected in (("gpt-transcribe", [b"gpt-transcribe", b"gpt-4o-transcribe-diarize"]),
                                ("gpt-4o-transcribe-diarize", [b"gpt-4o-transcribe-diarize"])):
            calls = []
            def respond(request, **kwargs):
                values = fields(request)
                calls.append(values["model"][0])
                if values["response_format"] == [b"json"]:
                    return io.BytesIO(b'{"text":"Base version"}')
                return io.BytesIO(b'{"segments":[{"start":0,"end":1,"text":"Speaker version","speaker":"A"}]}')
            with self.subTest(model=model), tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / "meeting.wav"
                audio_file(path)
                with (patch.object(remote_transcription, "build_opener", return_value=Mock(open=respond)),
                      contextlib.redirect_stdout(io.StringIO())):
                    run(path, True, remote={"base_url": remote_transcription.OPENAI_URL, "model": model, "key": "demo"})
                paths, files = source_details(path)
                self.assertEqual(calls, expected)
                self.assertIsNotNone(load_result(files, paths, speakers=True))
                base = load_result(files, paths)
                self.assertEqual(base[0]["speaker"], "")
                if model == "gpt-transcribe":
                    self.assertEqual(base[0]["text"], "Base version")
                    self.assertEqual(base[0]["timing"], "approximate")

    def test_cross_chunk_speakers_use_voice_references_and_do_not_merge_reset_letters(self):
        calls = []
        def respond(request, **kwargs):
            calls.append(fields(request))
            segments = ([{"start": 0, "end": 2.8, "text": "First", "speaker": "A"}] if len(calls) == 1 else
                        [{"start": 0, "end": .5, "text": "Known", "speaker": "speaker_1"},
                         {"start": .6, "end": 2.8, "text": "New", "speaker": "A"}])
            return io.BytesIO(json.dumps({"segments": segments}).encode())
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "meeting.wav"
            audio_file(path, 6)
            with (patch.object(remote_transcription, "CHUNK_SECONDS", 3),
                  patch.object(remote_transcription, "build_opener", return_value=Mock(open=respond))):
                result = remote_transcription.transcribe([path], lambda _: None, base_url=remote_transcription.OPENAI_URL,
                            model=remote_transcription.OPENAI_SPEAKER_MODEL, key="demo", preview=lambda _: None)
        self.assertEqual([s["speaker"] for s in result], ["Sprecher 1", "Sprecher 1", "Sprecher 2"])
        self.assertEqual([s["start"] for s in result], [0, 3, 3.6])
        self.assertEqual(calls[1]["known_speaker_names[]"], [b"speaker_1"])
        self.assertTrue(calls[1]["known_speaker_references[]"][0].startswith(b"data:audio/wav;base64,"))

    def test_cloud_speaker_variant_keeps_microphone_and_diarizes_only_the_call_track(self):
        parts = [{"start": 0, "end": 1, "text": "Microphone", "speaker": "Ich", "track": 0, "words": []},
                 {"start": 0, "end": 1, "text": "Call", "speaker": "Gespräch", "track": 1, "words": []}]
        speaker = {**parts[1], "track": 0, "speaker": "Sprecher 1"}
        with patch.object(remote_transcription, "transcribe", return_value=[speaker]) as transcribe:
            result = remote_transcription.diarize([Path("mic.wav"), Path("call.wav")], parts, lambda _: None,
                       base_url=remote_transcription.OPENAI_URL, model=remote_transcription.OPENAI_SPEAKER_MODEL, key="demo")
        self.assertEqual(transcribe.call_args.args[0], [Path("call.wav")])
        self.assertEqual(result, [parts[0], {**speaker, "track": 1}])

    def test_invalid_speaker_response_is_rejected(self):
        response = Mock(open=lambda *a, **k: io.BytesIO(b'{"segments":[{"start":0,"end":1,"text":"Missing speaker"}]}'))
        with patch.object(remote_transcription, "build_opener", return_value=response):
            with self.assertRaises(ValueError):
                list(remote_transcription.request_segments(remote_transcription.endpoint(remote_transcription.OPENAI_URL),
                     remote_transcription.OPENAI_SPEAKER_MODEL, "demo", b"audio", 1))

    def test_text_only_chunks_keep_recording_offsets_and_short_final_duration(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "meeting.wav"
            audio_file(path)
            opener = Mock(open=lambda *a, **k: io.BytesIO(b'{"text":"Demo"}'))
            with (patch.object(remote_transcription, "TEXT_CHUNK_SECONDS", 1),
                  patch.object(remote_transcription, "build_opener", return_value=opener)):
                result = remote_transcription.transcribe([path], lambda _: None, base_url=remote_transcription.OPENAI_URL,
                            model="gpt-transcribe", key="demo", preview=lambda _: None)
            self.assertEqual([(s["start"], s["end"]) for s in result], [(0, 1), (1, 1.5)])
            self.assertTrue(all(s["timing"] == "approximate" for s in result))

    def test_failed_cloud_speaker_job_resumes_without_repeating_the_base_api_call(self):
        from urllib.error import HTTPError
        calls = []
        def respond(request, **kwargs):
            values = fields(request)
            calls.append(values["model"][0])
            if len(calls) == 1:
                return io.BytesIO(b'{"text":"Preserved base"}')
            if len(calls) == 2:
                raise HTTPError(request.full_url, 429, "Fixture limit", {}, None)
            return io.BytesIO(b'{"segments":[{"start":0,"end":1,"text":"Speaker version","speaker":"A"}]}')
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "meeting.wav"
            audio_file(path)
            options = {"base_url": remote_transcription.OPENAI_URL, "model": "gpt-transcribe", "key": "demo"}
            with (patch.object(remote_transcription, "build_opener", return_value=Mock(open=respond)),
                  contextlib.redirect_stdout(io.StringIO())):
                with self.assertRaises(RuntimeError):
                    run(path, True, remote=options)
                paths, files = source_details(path)
                original = files.base_json.read_bytes()
                self.assertIsNone(load_result(files, paths, speakers=True))
                run(path, True, remote=options)
                self.assertEqual(files.base_json.read_bytes(), original)
                self.assertIsNotNone(load_result(files, paths, speakers=True))
            self.assertEqual(calls, [b"gpt-transcribe", b"gpt-4o-transcribe-diarize", b"gpt-4o-transcribe-diarize"])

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
