"""Focused server contracts that run without loading a model."""

from __future__ import annotations

import ast
import sys
import tempfile
import threading
import unittest
import wave
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch

from studio_backend.generated_audio import delete_generated_audio_files
from studio_backend.models import (
    AudioReleaseRequest,
    ProjectSaveRequest,
    SynthesisPayload,
    SynthesisPlanRequest,
)
from studio_backend.project_store import ProjectStore, project_audio_files
from studio_backend.reading_annotations import apply_readings
from studio_backend.text_segmentation import SYNTHESIS_CHUNK_MAX_CHARACTERS, split_synthesis_text

SERVER_SOURCE = Path(__file__).parents[1] / "server.py"


def server_functions(*names: str, environment: dict):
    tree = ast.parse(SERVER_SOURCE.read_text(encoding="utf-8"))
    selected = [
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name in names
    ]
    for node in selected:
        node.decorator_list = []
    module = ast.Module(
        body=[
            ast.ImportFrom(
                module="__future__", names=[ast.alias(name="annotations")], level=0
            ),
            *selected,
        ],
        type_ignores=[],
    )
    ast.fix_missing_locations(module)
    exec(compile(module, str(SERVER_SOURCE), "exec"), environment)
    return environment


class CpuHealthModeTests(unittest.TestCase):
    def test_health_only_requires_both_startup_workers_disabled(self) -> None:
        environment = server_functions("_validate_cpu_health_only_args", environment={})
        validate = environment["_validate_cpu_health_only_args"]

        validate(cpu_health_only=True, autoload_model=False, voicevox_api=False)
        validate(cpu_health_only=False, autoload_model=True, voicevox_api=True)
        for options in (
            {"cpu_health_only": True, "autoload_model": True, "voicevox_api": False},
            {"cpu_health_only": True, "autoload_model": False, "voicevox_api": True},
        ):
            with self.subTest(options=options), self.assertRaisesRegex(
                ValueError, "--no-autoload-model and --no-voicevox-api"
            ):
                validate(**options)

    def test_workbench_prewarm_requires_isolated_loopback_launch(self) -> None:
        validate = server_functions("_validate_workbench_prewarm_args", environment={})[
            "_validate_workbench_prewarm_args"
        ]
        valid = {"enabled": True, "host": "127.0.0.1", "no_open": True, "autoload_model": False, "voicevox_api": False}
        validate(**valid)
        for change in ({"host": "0.0.0.0"}, {"no_open": False}, {"autoload_model": True}, {"voicevox_api": True}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate(**(valid | change))
        validate(**(valid | {"enabled": False, "host": "0.0.0.0", "no_open": False, "autoload_model": True, "voicevox_api": True}))

    def test_workbench_prewarm_imports_and_hides_failures(self) -> None:
        prewarm = server_functions("_workbench_prewarm_anime", environment={})["_workbench_prewarm_anime"]
        module = ModuleType("transformers")
        module.AutoConfig, module.AutoModel = object(), object()
        init = ModuleType("transformers.initialization")
        init.no_init_weights = object()
        with patch.dict(sys.modules, {"transformers": module, "transformers.initialization": init}):
            prewarm()
            del init.no_init_weights
            with self.assertRaises(SystemExit) as caught:
                prewarm()
            self.assertEqual(str(caught.exception), "[studio] Workbench Anime prewarm failed")
            self.assertTrue(caught.exception.__suppress_context__)

    def test_workbench_prewarm_precedes_listener(self) -> None:
        source = SERVER_SOURCE.read_text(encoding="utf-8")
        main = source.split("def main() -> None:", 1)[1]
        self.assertLess(main.index("_workbench_prewarm_anime()"), main.index("uvicorn.run("))
        launcher = (SERVER_SOURCE.parent / "start-studio.ps1").read_text(encoding="utf-8")
        self.assertIn('if ($WorkbenchPrewarmAnime) { $pythonArguments += "--workbench-prewarm-anime" }', launcher)

    def test_health_response_keeps_cuda_null_from_engine_status(self) -> None:
        engine = SimpleNamespace(status=Mock(return_value={"loaded": False, "cuda": None}))
        environment = server_functions(
            "_model_status",
            "health",
            environment={
                "engine": engine,
                "IRODORI_ROOT": Path(__file__).parents[1],
                "model_notice_lock": threading.RLock(),
                "model_runtime_notice": None,
                "voicevox_runtime": {"ready": True},
            },
        )

        response = environment["health"]()

        self.assertTrue(response["ok"])
        self.assertTrue(response["ready"])
        self.assertIsNone(response["model"]["cuda"])
        engine.status.assert_called_once_with()


class SynthesisRouteTests(unittest.TestCase):
    def test_plan_splits_expanded_readings_without_applying_the_source_limit_to_spoken_text(self) -> None:
        route = server_functions(
            "plan_synthesis",
            environment={"apply_readings": apply_readings, "split_synthesis_text": split_synthesis_text},
        )["plan_synthesis"]
        prefix = "😀" + "あ" * 61
        surface = "12,345円"
        reading = "いちまんにせんさんびゃくよんじゅうごえん"
        suffix = "い" * (4000 - len(prefix) - len(surface))
        request = SynthesisPlanRequest(
            text=prefix + surface + suffix,
            readings=[{"start": len(prefix), "end": len(prefix + surface), "surface": surface, "reading": reading}],
        )

        plan = route(request)

        self.assertEqual("".join(plan["segments"]), prefix + reading + suffix)
        self.assertEqual(plan["segment_count"], len(plan["segments"]))
        self.assertTrue(all(0 < len(segment) <= SYNTHESIS_CHUNK_MAX_CHARACTERS for segment in plan["segments"]))

    def test_saved_audio_survives_draft_cleanup_and_is_collected_only_after_save(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = ProjectStore(root / "projects")
            wav_path = root / "keep.wav"
            with wave.open(str(wav_path), "wb") as wav:
                wav.setparams((1, 2, 8000, 0, "NONE", ""))
                wav.writeframes(b"\0\0" * 80)
            wav_path.with_suffix(".json").write_text("{}", encoding="utf-8")
            first = {"lines": [{"takes": [{"audioFile": wav_path.name}]}]}
            store.create("saved", first)
            store.create("other", first)
            routes = server_functions(
                "release_generated_audio", "release_audio", "save_project",
                environment={
                    "project_audio_lock": threading.RLock(),
                    "project_store": store,
                    "delete_generated_audio_files": delete_generated_audio_files,
                    "project_audio_files": project_audio_files,
                    "AUDIO_DIR": root,
                },
            )
            self.assertEqual(routes["release_audio"](AudioReleaseRequest(
                audio_files=[wav_path.name], project_name="saved",
            ))["audio_deleted"], 0)
            routes["save_project"](ProjectSaveRequest(name="other", project={"lines": []}))
            self.assertTrue(wav_path.is_file())
            self.assertEqual(routes["release_audio"](AudioReleaseRequest(
                audio_files=[wav_path.name], project_name="saved",
            ))["audio_deleted"], 0)
            saved = routes["save_project"](ProjectSaveRequest(name="saved", project={"lines": []}))
            self.assertEqual((saved["audio_deleted"], saved["metadata_deleted"]), (1, 1))
            self.assertFalse(wav_path.exists())

    def test_direct_drama_submission_does_not_require_a_resident_irodori_model(self) -> None:
        engine = SimpleNamespace(status=Mock(return_value={"loaded": False}), create_job=Mock())
        route = server_functions("synthesize", environment={"engine": engine})["synthesize"]
        payload = SynthesisPayload(text="本文", engine="drama3")
        route(payload)
        engine.create_job.assert_called_once_with(payload)


if __name__ == "__main__":
    unittest.main()
