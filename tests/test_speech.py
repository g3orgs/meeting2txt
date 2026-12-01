"""Regression tests for handling word alignment at speaker boundaries."""
import sys
import unittest
from contextlib import redirect_stdout
from copy import deepcopy
from io import StringIO
from pathlib import Path
from unittest.mock import Mock, patch

import speech


class LivePreviewTest(unittest.TestCase):
    def test_verbose_output_emits_completed_segments_and_keeps_other_logs_out_of_preview(self):
        output, segments = StringIO(), []
        with redirect_stdout(output):
            with redirect_stdout(speech._WhisperPreview(1, "Gespräch", segments.append)):
                print("Modellstatus")
                print("Transcript: [2.25 --> 3.9]  Grüße\nzusammen.")
                self.assertEqual(segments, [
                    {"start": 2.25, "end": 3.9, "text": "Grüße zusammen.", "track": 1, "speaker": "Gespräch"},
                ])
                print("Transcript: [4 --> 5.01] ")
                self.assertEqual(len(segments), 1)
        self.assertIn("Modellstatus", output.getvalue())
        self.assertNotIn("Grüße", output.getvalue())


class SpeakerTurnsTest(unittest.TestCase):
    def test_remote_speaker_change_keeps_untimed_words_and_original_microphone(self):
        mic = {"track": 0, "speaker": "Ich", "text": "Okay.", "start": 1.0, "end": 1.2, "words": []}
        remote = {"track": 1, "speaker": "Gespräch", "start": 0.1, "end": 3.1,
                  "text": "Hallo zusammen. Guten Abend!",
                  "words": [{"word": "Hallo", "start": 0.1, "end": 0.6},
                            {"word": "zusammen.", "start": None, "end": None},
                            {"word": "Guten", "start": 1.5, "end": 2.3},
                            {"word": "Abend!", "start": 2.4, "end": 3.1}]}
        base = [remote, mic]
        original = deepcopy(base)

        def assign_words(intervals, transcript):
            segment, = transcript["segments"]
            segment["speaker"] = "B"
            for word in segment["words"]:
                if "start" in word:
                    word["speaker"] = "B" if word["start"] < 1.5 else "A"

        intervals = Mock()
        intervals.sort_values.return_value = {"speaker": Mock(unique=lambda: ["B", "A"])}
        def distinguish(audio, *, progress_callback):
            for value in (0, 25.3, 25.9, 75.0, 100):
                progress_callback(value)
            return intervals

        pipeline = Mock(side_effect=distinguish)
        wrapper = Mock(DiarizationPipeline=Mock(return_value=pipeline))
        percent = Mock()
        with patch.dict(sys.modules, {"whisperx.diarize": wrapper}), \
             patch.object(speech, "_cached_model", return_value="/local"), \
             patch.object(speech, "_runtime", return_value=Mock(assign_word_speakers=assign_words)):
            result = speech.diarize([Path("mic.opus"), Path("remote.opus")], base, lambda _: None,
                                    percent=percent)

        self.assertEqual(pipeline.call_args.args, ("remote.opus",))
        self.assertEqual([call.args for call in percent.call_args_list],
                         [("Sprecher erkennen", value) for value in (25, 75, 100)])
        self.assertEqual(base, original)
        self.assertEqual(result[1], mic)
        self.assertEqual([(s["speaker"], s["text"], s["start"]) for s in result], [
            ("Sprecher 1", "Hallo zusammen.", 0.1),
            ("Ich", "Okay.", 1.0),
            ("Sprecher 2", "Guten Abend!", 1.5),
        ])

    def test_partial_word_list_preserves_full_sentence(self):
        segment = {"track": 0, "speaker": "A", "start": 2.0, "end": 4.0, "text": "Treffen am Freitag.",
                   "words": [{"word": "Treffen", "start": 2.0, "end": 2.5, "speaker": "A"},
                             {"word": "Freitag.", "start": 3.0, "end": 4.0, "speaker": "B"}]}
        row, = speech._speaker_turns(segment, {"A": "Sprecher 1", "B": "Sprecher 2"}, "")
        self.assertEqual((row["speaker"], row["text"]), ("Sprecher 1", "Treffen am Freitag."))
        self.assertEqual((row["start"], row["end"]), (2.0, 4.0))

    def test_alignment_that_drops_text_falls_back_to_asr_chunk(self):
        raw = {"start": 0.5, "end": 3.3, "text": "Zwei vollständige Sätze. Ja."}
        whisperx = Mock()
        whisperx.align.return_value = {"segments": [{"start": 1., "end": 3., "text": "Ja."}]}
        self.assertEqual(speech._aligned_parts(whisperx, raw, None, None, None), [raw])
