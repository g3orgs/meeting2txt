"""Model caches selected in settings must also work in the offline worker."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import model_cache
import speech


class ModelCacheTest(unittest.TestCase):
    def test_model_sizes_and_individual_deletion(self):
        with tempfile.TemporaryDirectory() as directory:
            cache = Path(directory) / "hub"
            with patch.dict(os.environ, {"TORCH_HOME": str(Path(directory) / "torch")}):
                locations = model_cache.model_locations(cache)
                for key, path in locations.items():
                    file = path if key == "alignment" else path / "partial"
                    file.parent.mkdir(parents=True)
                    file.write_bytes(b"weights")
                details = model_cache.scan(cache)["model_storage"]
                self.assertEqual(set(details), set(locations))
                self.assertTrue(all(entry["bytes"] > 0 for entry in details.values()))
                model_cache.delete_model(cache, "redaction")
                self.assertFalse(locations["redaction"].exists())
                self.assertTrue(all(path.exists() for key, path in locations.items() if key != "redaction"))
                model_cache.delete_model(cache, "alignment")
                self.assertFalse(locations["alignment"].exists())

    def test_storage_counts_blobs_once_and_excludes_other_repositories(self):
        with tempfile.TemporaryDirectory() as directory:
            cache = Path(directory)
            repository = cache / "models--Systran--faster-whisper-small"
            repository.mkdir()
            blob = repository / "model"
            blob.write_bytes(b"model")
            (repository / "snapshot-link").symlink_to(blob)
            unrelated = cache / "models--Other--Model"
            unrelated.mkdir()
            (unrelated / "weights").write_bytes(b"unrelated")
            with patch.object(Path, "home", return_value=cache), patch.dict(os.environ, {"NLTK_DATA": ""}):
                self.assertEqual(model_cache.model_storage_bytes(cache, None), blob.stat().st_blocks * 512)

    def test_scan_parent_and_use_selected_cache(self):
        with tempfile.TemporaryDirectory() as directory:
            cache = Path(directory) / "elsewhere" / "huggingface" / "hub"
            for key, (repository, required) in model_cache.MODELS.items():
                snapshot = cache / ("models--" + repository.replace("/", "--")) / "snapshots" / "revision"
                for filename in required:
                    target = snapshot / filename
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(b"model")
            result = model_cache.scan(Path(directory) / "elsewhere")
            self.assertEqual(result["cache"], str(cache))
            self.assertTrue(all(result["models"].values()))
            with patch.dict(os.environ, {"HF_HUB_CACHE": str(cache)}):
                for repository, required in model_cache.MODELS.values():
                    self.assertEqual(speech._cached_model(repository, required),
                                     model_cache.model_in_cache(cache, repository, required))


if __name__ == "__main__":
    unittest.main()
