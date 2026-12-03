"""Verify Qwen byte totals, resumed transfers and integrity checking."""
import hashlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import model_download
from model_cache import REDACTION_REVISION, model_locations


class ModelDownloadTest(unittest.TestCase):
    def test_completed_and_partial_bytes_are_not_counted_as_network_traffic(self):
        blob = b"example model"
        with tempfile.TemporaryDirectory() as directory:
            cache = Path(directory)
            snapshot = model_locations(cache)["redaction"] / "snapshots" / REDACTION_REVISION
            snapshot.mkdir(parents=True)
            (snapshot / "config.json").write_bytes(b"{}")
            partial = snapshot / "model.safetensors.part"
            partial.write_bytes(blob[:4])
            digest = hashlib.sha256(blob).hexdigest()
            hub = Mock(get_hf_file_metadata=Mock(return_value=Mock(size=len(blob), etag=digest)),
                       hf_hub_url=Mock(return_value="https://huggingface.co/example"))
            response = io.BytesIO(blob[4:])
            response.status = 206
            response.headers = {"Content-Range": f"bytes 4-{len(blob) - 1}/{len(blob)}"}
            report = Mock()
            with (patch.dict(sys.modules, {"huggingface_hub": hub}),
                  patch.object(model_download, "REDACTION_FILES", ("config.json", "model.safetensors")),
                  patch.object(model_download, "urlopen", return_value=response) as http):
                model_download.download_qwen(cache, report)
            self.assertEqual(http.call_args.args[0].get_header("Range"), "bytes=4-")
            self.assertEqual(report.call_args_list[0].kwargs,
                             {"stage": "downloading", "ready": 2, "total": len(blob) + 2, "received": 0})
            self.assertEqual(report.call_args.kwargs,
                             {"stage": "checking", "ready": len(blob) + 2,
                              "total": len(blob) + 2, "received": len(blob) - 4})
            self.assertEqual((snapshot / "model.safetensors").read_bytes(), blob)
            self.assertFalse(partial.exists())
