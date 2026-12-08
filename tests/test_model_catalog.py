from __future__ import annotations

import ast
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from studio_backend.model_catalog import (
    QUANTIZATION_METADATA_KEY,
    build_model_catalog,
    find_cached_checkpoint,
    inspect_checkpoint,
    standard_checkpoint,
)
from studio_backend.studio_config import resolve_checkpoint_from_selection


def write_fake_safetensors(path: Path, quantization_type: str | None = None) -> None:
    metadata: dict[str, str] = {"config_json": "{}"}
    if quantization_type:
        metadata[QUANTIZATION_METADATA_KEY] = json.dumps(
            {
                "format_version": 1,
                "backend": "torchao",
                "quantization_type": quantization_type,
                "profile": "core",
            }
        )
    header = json.dumps({"__metadata__": metadata}, separators=(",", ":")).encode()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(len(header).to_bytes(8, "little") + header)


class ModelCatalogTests(unittest.TestCase):
    def _symlink(self, path: Path, target: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            path.symlink_to(target)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"File symlinks unavailable: {exc}")

    def test_real_hf_snapshot_symlinks_keep_all_large_variants_loadable(self) -> None:
        try:
            import huggingface_hub
        except ImportError:
            self.skipTest("Hugging Face cache helper is not installed")
        variants = {
            "int8-weight-only": "int8_weight_only",
            "int8-dynamic": "int8_dynamic_activation_int8_weight",
            "int4-weight-only": "int4_weight_only",
            "float8-weight-only": "float8_weight_only",
            "float8-dynamic": "float8_dynamic_activation_float8_weight",
        }
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            cache = root / "hub"
            storage = cache / "models--Aratako--Irodori-TTS-v4-Large-Quantized"
            revision = "a" * 40
            (storage / "refs").mkdir(parents=True)
            (storage / "refs" / "main").write_text(revision)
            for index, (subfolder, kind) in enumerate(variants.items()):
                blob = storage / "blobs" / f"{index:064x}"
                write_fake_safetensors(blob, kind)
                logical = storage / "snapshots" / revision / subfolder / "model.safetensors"
                self._symlink(logical, blob)
                source = f"Aratako/Irodori-TTS-v4-Large-Quantized/{subfolder}"
                self.assertEqual(find_cached_checkpoint(source, cache_dir=cache), logical)
                self.assertEqual(inspect_checkpoint(logical)["quantization"]["quantization_type"], kind)
            with patch.dict("os.environ", {"HF_HUB_CACHE": str(cache)}):
                with patch.object(huggingface_hub, "snapshot_download") as download:
                    entries = {entry["id"]: entry for entry in build_model_catalog(
                        root / "studio", torchao_available=True, cuda_capability=(8, 9)
                    )}
                    download.assert_not_called()
            for subfolder, kind in variants.items():
                with self.subTest(subfolder=subfolder):
                    logical = storage / "snapshots" / revision / subfolder / "model.safetensors"
                    entry = entries[f"irodori-v4-large-{subfolder}"]
                    self.assertTrue(entry["cached"])
                    self.assertTrue(entry["supported"])
                    self.assertEqual(entry["path"], str(logical))
                    self.assertEqual(entry["cache_path"], str(logical))
                    self.assertEqual(entry["source"], f"Aratako/Irodori-TTS-v4-Large-Quantized/{subfolder}")
                    self.assertEqual(entry["quantization"]["quantization_type"], kind)

    def test_standard_symlink_keeps_filename_and_checks_target_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            blob = root / "blobs" / "extensionless"
            write_fake_safetensors(blob)
            logical = root / "models" / "Irodori-TTS-v4.1-Small" / "model.safetensors"
            self._symlink(logical, blob)
            self.assertEqual(standard_checkpoint(root), str(logical))
            write_fake_safetensors(blob, "int8_weight_only")
            self.assertEqual(standard_checkpoint(root), "Aratako/Irodori-TTS-v4.1-Small")

    def test_server_checkpoint_scan_and_fallback_preserve_symlink_sources(self) -> None:
        tree = ast.parse((Path(__file__).parents[1] / "server.py").read_text(encoding="utf-8"))
        functions = [node for node in tree.body if isinstance(node, ast.FunctionDef)
                     and node.name in {"_default_checkpoint", "_asset_scan"}]
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            blob = root / "blobs" / "extensionless"
            write_fake_safetensors(blob)
            logical = root / "models" / "Irodori-TTS-v4.1-Small" / "model.safetensors"
            self._symlink(logical, blob)
            environment = {
                "STUDIO_ROOT": root, "IRODORI_ROOT": root, "MODEL_DIR": root / "workspace-models",
                "load_config": lambda _: {"modelSelection": {"source": "local", "checkpointPath": ""}},
                "resolve_checkpoint_from_selection": resolve_checkpoint_from_selection,
                "standard_checkpoint": standard_checkpoint,
            }
            exec(compile(ast.Module(body=functions, type_ignores=[]), "server.py", "exec"), environment)
            self.assertEqual(environment["_default_checkpoint"](), str(logical))
            self.assertEqual(environment["_asset_scan"]()["checkpoints"], [str(logical)])

    def test_custom_symlinks_preserve_loader_path_but_deduplicate_real_identity(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            blob = root / "blobs" / "extensionless"
            write_fake_safetensors(blob, "int8_weight_only")
            first = root / "models" / "alias-a" / "model.safetensors"
            self._symlink(first, blob)
            self._symlink(root / "models" / "alias-b" / "model.safetensors", blob)
            entries = [entry for entry in build_model_catalog(
                root, torchao_available=True, cuda_capability=(8, 9)
            ) if entry["tier"] == "custom"]
            self.assertEqual(len(entries), 1)
            self.assertEqual(entries[0]["source"], str(first))
            self.assertTrue(entries[0]["supported"])
            self.assertEqual(entries[0]["quantization"]["quantization_type"], "int8_weight_only")

    def test_catalog_contains_stable_v3_and_v4_model_ids(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            catalog = build_model_catalog(
                Path(temporary), torchao_available=True, cuda_capability=(8, 9)
            )
            entries = {item["id"]: item for item in catalog}
            self.assertIn("irodori-v3-500m", entries)
            self.assertIn("irodori-v3-600m-voice-design", entries)
            self.assertIn("irodori-v4.1-small-standard", entries)
            self.assertIn("irodori-v4-large-standard", entries)
            self.assertIn("irodori-v4.1-small-int8-weight-only", entries)
            self.assertIn("irodori-v4.1-small-int4-weight-only", entries)
            self.assertEqual(entries["irodori-v3-500m"]["source"], "Aratako/Irodori-TTS-500M-v3")
            self.assertEqual(entries["irodori-v3-500m"]["hf_source"], "Aratako/Irodori-TTS-500M-v3")
            self.assertEqual(
                entries["irodori-v3-600m-voice-design"]["source"],
                "Aratako/Irodori-TTS-600M-v3-VoiceDesign",
            )
            self.assertEqual(
                entries["irodori-v4-large-standard"]["source"],
                "Aratako/Irodori-TTS-v4-Large",
            )
            self.assertEqual(
                entries["irodori-v4-large-standard"]["hf_source"],
                "Aratako/Irodori-TTS-v4-Large",
            )
            self.assertTrue(entries["irodori-v4-large-standard"]["official"])
            self.assertTrue(entries["irodori-v4-large-standard"]["supported"])

    def test_catalog_contains_full_precision_anime_root_as_community_model(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            catalog = build_model_catalog(
                Path(temporary), torchao_available=True, cuda_capability=(8, 9)
            )
            entry = next(item for item in catalog if item["id"] == "irodori-v4.1-anime")

            self.assertEqual(
                entry["source"], "phasefield-audio/Irodori-TTS-v4.1-Anime"
            )
            self.assertEqual(
                entry["hf_source"], "phasefield-audio/Irodori-TTS-v4.1-Anime"
            )
            self.assertFalse(entry["official"])
            self.assertIsNone(entry["quantization"])
            self.assertTrue(entry["supported"])
            self.assertNotIn("int8", entry["source"])
            self.assertNotIn("int4", entry["source"])
            self.assertNotIn("float8", entry["source"])

    def test_anime_root_cached_checkpoint_keeps_root_repo_source(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            cached = (
                root
                / "hub"
                / "models--phasefield-audio--Irodori-TTS-v4.1-Anime"
                / "snapshots"
                / "revision"
                / "model.safetensors"
            )
            write_fake_safetensors(cached)

            def fake_cached(source: str, *, cache_dir: Path | None = None) -> Path | None:
                if source == "phasefield-audio/Irodori-TTS-v4.1-Anime":
                    return cached
                return None

            with patch(
                "studio_backend.model_catalog.find_cached_checkpoint",
                side_effect=fake_cached,
            ):
                catalog = build_model_catalog(
                    root / "studio",
                    torchao_available=True,
                    cuda_capability=(8, 9),
                )

            entry = next(item for item in catalog if item["id"] == "irodori-v4.1-anime")
            self.assertFalse(entry["official"])
            self.assertFalse(entry["installed"])
            self.assertTrue(entry["cached"])
            self.assertEqual(
                entry["source"], "phasefield-audio/Irodori-TTS-v4.1-Anime"
            )
            self.assertEqual(entry["path"], str(cached.resolve()))

    def test_installed_v3_checkpoint_uses_official_stable_id(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = root / "models" / "Irodori-TTS-500M-v3" / "model.safetensors"
            write_fake_safetensors(path)
            catalog = build_model_catalog(root, torchao_available=True, cuda_capability=(8, 9))
            entry = next(item for item in catalog if item["id"] == "irodori-v3-500m")
            self.assertTrue(entry["official"])
            self.assertTrue(entry["installed"])
            self.assertEqual(entry["path"], str(path.resolve()))

    def test_hugging_face_cached_checkpoint_keeps_repo_id_as_loader_source(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            cached = (
                root
                / "hub"
                / "models--Aratako--Irodori-TTS-v4.1-Small"
                / "snapshots"
                / "revision"
                / "model.safetensors"
            )
            write_fake_safetensors(cached)

            def fake_cached(source: str, *, cache_dir: Path | None = None) -> Path | None:
                if source == "Aratako/Irodori-TTS-v4.1-Small":
                    return cached
                return None

            with patch(
                "studio_backend.model_catalog.find_cached_checkpoint",
                side_effect=fake_cached,
            ):
                catalog = build_model_catalog(
                    root / "studio",
                    torchao_available=True,
                    cuda_capability=(8, 9),
                )

            entry = next(item for item in catalog if item["id"] == "irodori-v4.1-small-standard")
            self.assertFalse(entry["installed"])
            self.assertTrue(entry["cached"])
            self.assertEqual(entry["source"], "Aratako/Irodori-TTS-v4.1-Small")
            self.assertEqual(entry["path"], str(cached.resolve()))

    def test_standard_checkpoint_never_falls_back_to_quantized_local_model(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fake_safetensors(
                root
                / "models"
                / "Irodori-TTS-v4.1-Small-Quantized"
                / "int8-weight-only"
                / "model.safetensors",
                "int8_weight_only",
            )
            self.assertEqual(
                standard_checkpoint(root), "Aratako/Irodori-TTS-v4.1-Small"
            )

    def test_training_standard_rejects_quantized_checkpoint_in_standard_location(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fake_safetensors(
                root
                / "models"
                / "Irodori-TTS-v4.1-Small"
                / "model.safetensors",
                "int8_weight_only",
            )
            self.assertEqual(
                standard_checkpoint(root), "Aratako/Irodori-TTS-v4.1-Small"
            )

    def test_catalog_detects_quantization_from_metadata_not_folder_name(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = root / "models" / "renamed-by-user" / "model.safetensors"
            write_fake_safetensors(path, "int8_weight_only")
            catalog = build_model_catalog(
                root, torchao_available=True, cuda_capability=(8, 9)
            )
            entry = next(item for item in catalog if item.get("path") == str(path.resolve()))
            self.assertEqual(entry["quantization"]["label"], "INT8 Weight-only")
            self.assertTrue(entry["supported"])

    def test_official_int8_install_is_detected_with_stable_id(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = (
                root
                / "models"
                / "Irodori-TTS-v4.1-Small-Quantized"
                / "int8-weight-only"
                / "model.safetensors"
            )
            write_fake_safetensors(path, "int8_weight_only")
            catalog = build_model_catalog(
                root, torchao_available=True, cuda_capability=(8, 9)
            )
            entry = next(
                item
                for item in catalog
                if item["id"] == "irodori-v4.1-small-int8-weight-only"
            )
            self.assertTrue(entry["installed"])
            self.assertEqual(entry["source"], str(path.resolve()))

    def test_int4_is_rejected_on_unsupported_cuda_capability(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            catalog = build_model_catalog(
                Path(temporary), torchao_available=True, cuda_capability=(7, 5)
            )
            entry = next(
                item
                for item in catalog
                if item["id"] == "irodori-v4.1-small-int4-weight-only"
            )
            self.assertFalse(entry["supported"])
            self.assertIn("8.0", entry["compatibility_message"])

    def test_incomplete_staged_download_is_never_discovered(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            staged = (
                root
                / "models"
                / ".studio-downloads"
                / "interrupted"
                / "download"
                / "custom"
                / "model.safetensors"
            )
            write_fake_safetensors(staged, "int8_weight_only")
            catalog = build_model_catalog(
                root, torchao_available=True, cuda_capability=(8, 9)
            )
            self.assertNotIn(str(staged.resolve()), {item.get("path") for item in catalog})

    def test_inspection_reports_malformed_header_without_loading_tensors(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "model.safetensors"
            path.write_bytes(b"broken")
            inspected = inspect_checkpoint(path)
            self.assertIsNotNone(inspected["metadata_error"])


if __name__ == "__main__":
    unittest.main()


class LargeQuantizationCatalogTests(unittest.TestCase):
    def test_large_variant_sources_and_metadata_match_official_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            entries = {item["id"]: item for item in build_model_catalog(
                Path(temporary), torchao_available=True, cuda_capability=(8, 9)
            )}
            variants = {
                "int8-weight-only": "int8_weight_only",
                "int8-dynamic": "int8_dynamic_activation_int8_weight",
                "int4-weight-only": "int4_weight_only",
                "float8-weight-only": "float8_weight_only",
                "float8-dynamic": "float8_dynamic_activation_float8_weight",
            }
            for subfolder, kind in variants.items():
                entry = entries[f"irodori-v4-large-{subfolder}"]
                self.assertEqual(entry["source"], f"Aratako/Irodori-TTS-v4-Large-Quantized/{subfolder}")
                self.assertEqual(entry["quantization"]["quantization_type"], kind)
                self.assertTrue(entry["supported"])
                self.assertTrue(entry["official"])

    def test_fp8_hardware_gate_applies_to_uncached_and_renamed_local_files(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = root / "models" / "custom-fp8" / "model.safetensors"
            write_fake_safetensors(path, "float8_dynamic_activation_float8_weight")
            for capability, supported in ((None, False), ((8, 6), False), ((8, 9), True)):
                catalog = build_model_catalog(root, torchao_available=True, cuda_capability=capability)
                fp8 = [entry for entry in catalog if (entry.get("quantization") or {}).get("quantization_type", "").startswith("float8_")]
                self.assertEqual(len(fp8), 3)
                self.assertTrue(all(entry["supported"] == supported for entry in fp8))

    def test_cached_fp8_uses_real_variant_type_and_hf_source(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            cached = root / "hf" / "model.safetensors"
            write_fake_safetensors(cached, "float8_weight_only")
            source = "Aratako/Irodori-TTS-v4-Large-Quantized/float8-weight-only"
            with patch("studio_backend.model_catalog.find_cached_checkpoint", side_effect=lambda value, **kwargs: cached if value == source else None):
                entry = next(item for item in build_model_catalog(root, torchao_available=True, cuda_capability=(8, 9)) if item["hf_source"] == source)
            self.assertTrue(entry["cached"])
            self.assertTrue(entry["supported"])
            self.assertEqual(entry["source"], source)

    def test_invalid_quantization_protocol_is_not_advertised_as_supported(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "model.safetensors"
            for payload in (
                {"format_version": 999, "backend": "torchao", "quantization_type": "int8_weight_only"},
                {"format_version": 1, "backend": "other", "quantization_type": "int8_weight_only"},
                {"format_version": 1, "backend": "torchao", "quantization_type": "unknown"},
            ):
                header = json.dumps({"__metadata__": {QUANTIZATION_METADATA_KEY: json.dumps(payload)}}).encode()
                path.write_bytes(len(header).to_bytes(8, "little") + header)
                self.assertIsNotNone(inspect_checkpoint(path)["metadata_error"])
