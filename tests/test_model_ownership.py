"""CPU-only tests for the opt-in model lease and replay contract."""
import queue
import threading
import unittest
from unittest.mock import Mock

from studio_backend.engine import ManagedModelLoadError, ModelOwnershipConflict, StudioEngine
from studio_backend.models import ModelLoadRequest, SynthesisPayload


class ModelOwnershipTests(unittest.TestCase):
    def setUp(self):
        self.engine = StudioEngine.__new__(StudioEngine)
        self.engine._model_operation_lock = threading.RLock()
        self.engine._runtime_lock = threading.RLock()
        self.engine._jobs_lock = threading.RLock()
        self.engine._owner_id = None
        self.engine._owner_loaded = False
        self.engine._owner_request = None
        self.engine._released_operations = set()
        self.engine._runtime = None
        self.engine._model_info = None
        self.engine._engine_name = "irodori"
        self.engine.jobs = {}
        self.engine._queue = queue.Queue()
        self.request = ModelLoadRequest(checkpoint="phasefield-audio/Irodori-TTS-v4.1-Anime", operation_id="run_test")
        def load(request):
            self.engine._runtime = object()
            self.engine._irodori_request = request
            return {"loaded": True}
        self.engine._load_model = Mock(side_effect=load)
        self.payload = SynthesisPayload(text="hello", no_ref=True, operation_id="run_test", job_id="a" * 32)

    def test_acquire_replay_conflicts_and_release(self):
        self.assertTrue(self.engine.load_model(self.request)["owned"])
        self.assertTrue(self.engine.load_model(self.request)["owned"])
        self.engine._load_model.assert_called_once()
        job = self.engine.create_job(self.payload)
        self.assertEqual(job, self.engine.create_job(self.payload))
        self.assertEqual(self.engine._queue.qsize(), 1)
        with self.assertRaises(ModelOwnershipConflict):
            self.engine.create_job(self.payload.model_copy(update={"text": "different"}))
        with self.assertRaises(ModelOwnershipConflict):
            self.engine.create_job(SynthesisPayload(text="other"))
        with self.assertRaises(ModelOwnershipConflict):
            self.engine.unload_model("run_test")
        with self.assertRaises(ModelOwnershipConflict):
            self.engine.load_model(self.request.model_copy(update={"operation_id": None}))
        self.engine.jobs[job["id"]].status = "completed"
        from unittest.mock import patch
        with patch("studio_backend.engine.clear_cached_runtime") as clear:
            self.assertTrue(self.engine.unload_model("run_test")["released"])
            self.assertTrue(self.engine.unload_model("run_test")["released"])
            clear.assert_called_once()
        with self.assertRaises(ModelOwnershipConflict):
            self.engine.load_model(self.request)

    def test_preloaded_model_is_preserved_and_mismatch_rejected(self):
        self.engine._runtime = object()
        self.engine._irodori_request = self.request.model_copy(update={"operation_id": None})
        with self.assertRaises(ModelOwnershipConflict):
            self.engine.load_model(self.request.model_copy(update={"checkpoint": "other"}))
        self.assertFalse(self.engine.load_model(self.request)["owned"])
        runtime = self.engine._runtime
        self.assertTrue(self.engine.unload_model("run_test")["released"])
        self.assertIs(self.engine._runtime, runtime)
        self.engine._load_model.assert_not_called()

    def test_managed_load_reports_only_safe_chained_import_diagnostics(self):
        try:
            try:
                raise ImportError("secret /private/path", name="transformers")
            except ImportError as inner:
                raise RuntimeError("secret /private/path") from inner
        except RuntimeError as error:
            self.engine._load_model.side_effect = error
        with self.assertRaises(ManagedModelLoadError) as caught:
            self.engine.load_model(self.request)
        self.assertEqual(caught.exception.diagnostic, {
            "code": "dependency_import_unavailable",
            "message": "dependency import unavailable",
            "module": "transformers",
        })
        self.assertEqual(self.engine._model_error, "dependency import unavailable")
        self.assertIsNone(self.engine._owner_id)

    def test_managed_load_hides_unrecognized_failure(self):
        self.engine._load_model.side_effect = RuntimeError("secret /private/path")
        with self.assertRaises(ManagedModelLoadError) as caught:
            self.engine.load_model(self.request)
        self.assertEqual(caught.exception.diagnostic, {
            "code": "model_load_failed", "message": "Model load failed",
        })
        self.assertEqual(self.engine._model_error, "Model load failed")

    def test_only_canonical_anime_source_is_accepted(self):
        for checkpoint in ("other/model", "C:/private/model.safetensors"):
            request = ModelLoadRequest(checkpoint=checkpoint, operation_id="run_test")
            with self.assertRaises(ModelOwnershipConflict):
                self.engine.load_model(request)
        self.engine._load_model.assert_not_called()

    def test_existing_job_prevents_acquisition(self):
        self.engine.create_job(SynthesisPayload(text="other"))
        with self.assertRaises(ModelOwnershipConflict):
            self.engine.load_model(self.request)
        self.engine._load_model.assert_not_called()


if __name__ == "__main__":
    unittest.main()
