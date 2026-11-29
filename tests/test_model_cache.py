"""Model caches selected in settings must also work in the offline worker."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import model_cache
import speech


class ModelCacheTest(unittest.TestCase):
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
