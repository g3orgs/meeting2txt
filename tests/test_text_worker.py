"""Contract tests for the two text API formats."""
import io
import json
import unittest
from unittest.mock import Mock, patch

from text_worker import api, generate, run


class TextWorkerTest(unittest.TestCase):
    def test_server_discovery_and_generation_send_optional_bearer_token(self):
        for key in ("", "server-secret"):
            with self.subTest(key=bool(key)):
                config = {"backend": "server", "url": "https://server.example/v1", "key": key}
                opener = Mock()
                opener.open.side_effect = lambda *args, **kwargs: io.BytesIO(json.dumps({"data": []}).encode())
                with patch("text_worker.build_opener", return_value=opener):
                    api(config, "/models")
                    api(config, "/chat/completions", {"model": "custom-model", "messages": []})
                for call, method in zip(opener.open.call_args_list, ("GET", "POST")):
                    request = call.args[0]
                    self.assertEqual(request.get_method(), method)
                    self.assertEqual(request.get_header("Authorization"), f"Bearer {key}" if key else None)

    def test_openai_responses(self):
        config = {"backend": "openai", "model": "gpt-6-luna"}
        messages = [{"role": "user", "content": "Protokoll"}]
        with patch("text_worker.api", return_value={
            "status": "completed", "output": [
                {"type": "reasoning"},
                {"type": "message", "content": [{"type": "output_text", "text": "Entwurf"}]},
            ],
        }) as api:
            self.assertEqual(generate(config, messages), "Entwurf")
            api.assert_called_once_with(config, "/responses", {
                "model": "gpt-6-luna", "input": messages, "store": False,
            })

    def test_own_server_chat_completion_and_truncated_reply(self):
        config = {"backend": "server", "model": "qwen"}
        messages = [{"role": "user", "content": "Protokoll"}]
        choice = {"message": {"content": "Entwurf"}, "finish_reason": "stop"}
        with patch("text_worker.api", return_value={"choices": [choice]}) as api:
            self.assertEqual(generate(config, messages), "Entwurf")
            api.assert_called_once_with(config, "/chat/completions", {"model": "qwen", "messages": messages})
            choice["finish_reason"] = "length"
            with self.assertRaisesRegex(ValueError, "Längenlimit"):
                generate(config, messages)

    def test_model_discovery_filters_openai_audio_and_image_models(self):
        config = {"backend": "openai", "model": ""}
        with patch("text_worker.api", return_value={"data": [
            {"id": "gpt-6-luna"}, {"id": "gpt-6.2-sol"}, {"id": "gpt-4o-transcribe"}, {"id": "gpt-image-2"},
        ]}) as api, patch("text_worker.event") as event:
            run({"operation": "models", "config": config})
            api.assert_called_once_with(config, "/models")
            event.assert_called_once_with(models=["gpt-6-luna", "gpt-6.2-sol"])

    def test_remote_redaction_returns_only_known_segment_ids(self):
        config = {"backend": "server", "model": "qwen"}
        with patch("text_worker.generate", return_value="[2]"), patch("text_worker.event") as event:
            with patch("redact_worker.event", event):
                run({"operation": "redact", "config": config, "rule": "Adressen",
                     "texts": ["Beschluss", "Private Adresse"]})
            event.assert_called_with(ids=[2], skipped=0)
