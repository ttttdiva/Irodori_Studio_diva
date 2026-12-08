"""Exercise actual endpoint bodies without importing GPU runtime/server globals."""
from __future__ import annotations

import ast
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from fastapi import HTTPException


def endpoint(name: str, environment: dict):
    tree = ast.parse((Path(__file__).parents[1] / "server.py").read_text(encoding="utf-8"))
    node = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == name)
    node.decorator_list = []
    module = ast.Module(body=[ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0), node], type_ignores=[])
    ast.fix_missing_locations(module)
    exec(compile(module, "server.py", "exec"), environment)
    return environment[name]


class TrainingPreflightApiTests(unittest.TestCase):
    def test_incompatible_create_does_not_unload_or_create_job(self) -> None:
        engine = Mock()
        manager = Mock()
        manager.validate_checkpoint.side_effect = ValueError("Small required")
        store = Mock()
        store.load.return_value = {"accepted": 1}
        imports = Mock()
        imports.has_active_job.return_value = False
        create = endpoint("create_training_job", {
            "gpu_job_launch_lock": threading.Lock(), "audio_import_job_manager": imports,
            "recording_dataset_store": store, "training_job_manager": manager,
            "engine": engine, "HTTPException": HTTPException,
        })
        with self.assertRaises(HTTPException) as caught:
            create(SimpleNamespace(dataset_id="test", checkpoint="Aratako/Irodori-TTS-v4-Large", method="lora"))
        self.assertEqual(caught.exception.status_code, 400)
        engine.unload_model.assert_not_called()
        manager.create.assert_not_called()

    def test_incompatible_resume_preserves_model_and_existing_job(self) -> None:
        engine = Mock()
        manager = Mock()
        manager.load.return_value = {"checkpoint": "Aratako/Irodori-TTS-v4-Large", "method": "lora"}
        manager.validate_checkpoint.side_effect = ValueError("Small required")
        imports = Mock()
        imports.has_active_job.return_value = False
        resume = endpoint("resume_training_job", {
            "gpu_job_launch_lock": threading.Lock(), "audio_import_job_manager": imports,
            "training_job_manager": manager, "engine": engine, "HTTPException": HTTPException,
        })
        with self.assertRaises(HTTPException) as caught:
            resume("job", SimpleNamespace(overwrite_existing=True))
        self.assertEqual(caught.exception.status_code, 409)
        engine.unload_model.assert_not_called()
        manager.resume.assert_not_called()
