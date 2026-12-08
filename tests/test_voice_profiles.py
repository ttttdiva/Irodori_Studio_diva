from __future__ import annotations

import base64
import json
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

STUDIO_ROOT = Path(__file__).resolve().parents[1]
if str(STUDIO_ROOT) not in sys.path:
    sys.path.insert(0, str(STUDIO_ROOT))

from studio_backend.models import VoiceProfileRequest  # noqa: E402
from studio_backend.profile_synthesis import build_profile_synthesis_payload  # noqa: E402
from studio_backend.voice_profiles import (  # noqa: E402
    VoiceProfileStore,
    migrate_voice_profile_store,
)


class VoiceProfileStoreTests(unittest.TestCase):
    def test_drama_reference_transcripts_follow_their_wavs_through_import_and_migration(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            sources = [root / name for name in ("one.wav", "duplicate.wav", "two.wav")]
            for path, sample in zip(sources, (100, 100, 200), strict=True):
                with wave.open(str(path), "wb") as wav:
                    wav.setparams((1, 2, 8000, 0, "NONE", ""))
                    wav.writeframes(sample.to_bytes(2, "little") * 80)

            ref_wavs = [str(path) for path in sources]
            transcripts = ["一番", "重複", "二番"]
            store = VoiceProfileStore(root / "voices" / "profiles.json")
            profile = store.upsert(VoiceProfileRequest(
                name="テスト", engine="drama3", ref_wavs=ref_wavs, reference_transcripts=transcripts,
            ))

            def check(profile: dict) -> None:
                payload = build_profile_synthesis_payload(profile, "本文")
                self.assertEqual([item["transcript"] for item in payload.drama_references], ["一番", "二番"])
                for item, source in zip(payload.drama_references, (sources[0], sources[2]), strict=True):
                    managed = Path(item["path"])
                    self.assertNotEqual(managed, source)
                    self.assertEqual(managed.read_bytes(), source.read_bytes())

            check(profile)
            with patch.object(store, "_stage_reference_assets", side_effect=AssertionError("unexpected copy")):
                updated = store.upsert(VoiceProfileRequest.model_validate({**profile, "name": "改名"}))
            check(updated)

            # Populate the legacy shape with external paths and only paired
            # transcript metadata. Opening the profile must use managed files.
            data = store._read()
            data["profiles"][0].update(
                ref_wavs=ref_wavs,
                reference_transcripts=[],
                drama_references=[
                    {"path": path, "transcript": transcript}
                    for path, transcript in zip(ref_wavs, transcripts, strict=True)
                ],
            )
            store._write(data)
            self.assertTrue(store.migrate_legacy_references())
            check(store.get(profile["profile_id"]))
            self.assertFalse(store.migrate_legacy_references())

    def test_legacy_voicevox_store_is_migrated_without_overwriting_current_library(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            legacy = root / "voicevox" / "profiles.json"
            current = root / "voices" / "profiles.json"
            legacy.parent.mkdir(parents=True)
            legacy.write_text('{"schema_version": 1, "profiles": [{"name": "Legacy"}]}', encoding="utf-8")

            self.assertTrue(migrate_voice_profile_store(legacy, current))
            self.assertIn("Legacy", current.read_text(encoding="utf-8"))
            self.assertFalse(current.with_suffix(".migration.tmp").exists())
            current.write_text("current", encoding="utf-8")
            self.assertFalse(migrate_voice_profile_store(legacy, current))
            self.assertEqual(current.read_text(encoding="utf-8"), "current")

    def test_ids_are_stable_across_updates_and_reload(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "profiles.json"
            store = VoiceProfileStore(path)
            first = store.upsert(
                VoiceProfileRequest(name="Main", enabled=True, source_type="none")
            )
            updated = store.upsert(
                VoiceProfileRequest(
                    profile_id=first["profile_id"],
                    name="Main renamed",
                    style_name="配信",
                    enabled=True,
                    source_type="none",
                )
            )

            self.assertEqual(updated["style_id"], first["style_id"])
            self.assertEqual(updated["speaker_uuid"], first["speaker_uuid"])
            reloaded = VoiceProfileStore(path).get(first["profile_id"])
            self.assertEqual(reloaded["style_id"], first["style_id"])

            second = store.upsert(
                VoiceProfileRequest(name="Second", enabled=False, source_type="none")
            )
            self.assertEqual(second["style_id"], first["style_id"] + 1)
            self.assertEqual(len(store.list(enabled_only=True)), 1)

            store.upsert(
                VoiceProfileRequest(
                    profile_id=second["profile_id"],
                    display_order=0,
                    name="Second",
                    enabled=False,
                    source_type="none",
                )
            )
            store.upsert(
                VoiceProfileRequest(
                    profile_id=first["profile_id"],
                    display_order=1,
                    name="Main renamed",
                    style_name="配信",
                    enabled=True,
                    source_type="none",
                )
            )
            self.assertEqual(
                [profile["profile_id"] for profile in VoiceProfileStore(path).list()],
                [second["profile_id"], first["profile_id"]],
            )

    def test_publishing_missing_speaker_asset_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = VoiceProfileStore(Path(directory) / "profiles.json")
            with self.assertRaises(ValueError):
                store.upsert(
                    VoiceProfileRequest(
                        name="Missing",
                        enabled=True,
                        source_type="speaker",
                        ref_embed=str(Path(directory) / "missing.safetensors"),
                    )
                )

    def test_reference_is_copied_for_disabled_profile_and_source_is_untouched(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "voices" / "profiles.json"
            source = root / "Downloads" / "My voice.wav"
            source.parent.mkdir(parents=True)
            source.write_bytes(b"reference-bytes")

            profile = VoiceProfileStore(path).upsert(
                VoiceProfileRequest(
                    name="Reference",
                    enabled=False,
                    source_type="reference",
                    ref_wavs=[str(source)],
                )
            )

            managed_root = path.parent / "assets" / profile["profile_id"] / "references"
            managed = Path(profile["ref_wavs"][0])
            # Windows may spell the same user directory with its 8.3 alias;
            # containment is checked on resolved paths, while the persisted path
            # itself remains the server's canonical managed path.
            self.assertTrue(managed.resolve().is_relative_to(managed_root.resolve()))
            self.assertEqual(managed.read_bytes(), source.read_bytes())
            self.assertTrue(source.exists())

    def test_managed_reference_survives_source_removal_and_reload(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "voices" / "profiles.json"
            source = root / "input.wav"
            source.write_bytes(b"stable-reference")
            store = VoiceProfileStore(path)
            profile = store.upsert(
                VoiceProfileRequest(name="Reference", source_type="reference", ref_wavs=[str(source)])
            )
            managed = Path(profile["ref_wavs"][0])
            source.unlink()

            reloaded = VoiceProfileStore(path)
            loaded = reloaded.get(profile["profile_id"])
            self.assertTrue(managed.exists())
            payload = build_profile_synthesis_payload(loaded, "テスト")
            self.assertEqual(payload.ref_wavs, [str(managed)])

    def test_reference_replacement_removes_stale_managed_asset_after_success(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "voices" / "profiles.json"
            old_source = root / "old.wav"
            new_source = root / "new.wav"
            old_source.write_bytes(b"old")
            new_source.write_bytes(b"new")
            store = VoiceProfileStore(path)
            profile = store.upsert(
                VoiceProfileRequest(name="Reference", source_type="reference", ref_wavs=[str(old_source)])
            )
            old_managed = Path(profile["ref_wavs"][0])
            replacement = store.upsert(
                VoiceProfileRequest(
                    profile_id=profile["profile_id"],
                    name="Reference",
                    source_type="reference",
                    ref_wavs=[str(new_source)],
                )
            )
            self.assertTrue(Path(replacement["ref_wavs"][0]).exists())
            self.assertFalse(old_managed.exists())

    def test_missing_reference_replacement_preserves_json_assets_and_staging(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "voices" / "profiles.json"
            source = root / "old.wav"
            source.write_bytes(b"old")
            store = VoiceProfileStore(path)
            profile = store.upsert(
                VoiceProfileRequest(name="Reference", source_type="reference", ref_wavs=[str(source)])
            )
            old_managed = Path(profile["ref_wavs"][0])
            before_json = path.read_bytes()
            with self.assertRaises(ValueError):
                store.upsert(
                    VoiceProfileRequest(
                        profile_id=profile["profile_id"],
                        name="Reference",
                        source_type="reference",
                        ref_wavs=[str(root / "missing.wav")],
                    )
                )
            self.assertEqual(path.read_bytes(), before_json)
            self.assertTrue(old_managed.exists())
            profile_root = path.parent / "assets" / profile["profile_id"]
            self.assertEqual(list(profile_root.glob(".references-staging-*.tmp")), [])

    def test_delete_removes_profile_assets_but_not_import_source(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "voices" / "profiles.json"
            source = root / "Desktop" / "voice.ogg"
            source.parent.mkdir(parents=True)
            source.write_bytes(b"owned-by-user")
            store = VoiceProfileStore(path)
            profile = store.upsert(
                VoiceProfileRequest(name="Reference", source_type="reference", ref_wavs=[str(source)])
            )
            profile_root = path.parent / "assets" / profile["profile_id"]
            self.assertTrue(profile_root.exists())
            store.delete(profile["profile_id"])
            self.assertFalse(profile_root.exists())
            self.assertTrue(source.exists())

    def test_legacy_external_reference_migration_is_stable_idempotent_and_preserves_missing(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "voices" / "profiles.json"
            source = root / "legacy.wav"
            source.write_bytes(b"legacy")
            legacy_id = "legacy-profile"
            base = {
                "schema_version": 1,
                "next_style_id": 1001,
                "profiles": [
                    {
                        "profile_id": legacy_id,
                        "speaker_uuid": "legacy-speaker",
                        "style_id": 1000,
                        "display_order": 0,
                        "name": "Legacy",
                        "enabled": False,
                        "source_type": "reference",
                        "ref_wavs": [str(source)],
                    }
                ],
            }
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps(base), encoding="utf-8")

            first = VoiceProfileStore(path).get(legacy_id)
            managed = Path(first["ref_wavs"][0])
            self.assertTrue(managed.exists())
            self.assertEqual(first["profile_id"], legacy_id)
            second = VoiceProfileStore(path).get(legacy_id)
            self.assertEqual(second["ref_wavs"], [str(managed)])
            self.assertEqual(managed.read_bytes(), b"legacy")

            missing = root / "missing.wav"
            missing_id = "broken-profile"
            broken = dict(base)
            broken["profiles"] = [
                {
                    **base["profiles"][0],
                    "profile_id": missing_id,
                    "ref_wavs": [str(missing)],
                }
            ]
            broken["next_style_id"] = 1002
            path.write_text(json.dumps(broken), encoding="utf-8")
            broken_profile = VoiceProfileStore(path).get(missing_id)
            self.assertEqual(broken_profile["ref_wavs"], [str(missing)])
            self.assertFalse((path.parent / "assets" / missing_id).exists())


    def test_thumbnail_import_replace_clear_and_autosave_preserve(self) -> None:
        tiny_png = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO8AujkAAAAASUVORK5CYII="
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = VoiceProfileStore(root / "voices" / "profiles.json")
            profile = store.upsert(VoiceProfileRequest(name="Illustrated", source_type="none"))
            profile_id = profile["profile_id"]
            original = root / "Downloads" / "face.png"
            original.parent.mkdir()
            original.write_bytes(tiny_png)
            saved = store.set_thumbnail(profile_id, str(original))
            first = Path(saved["thumbnail_path"])
            self.assertTrue(first.is_file())
            self.assertEqual(first.read_bytes(), tiny_png)
            self.assertEqual(original.read_bytes(), tiny_png)
            self.assertEqual(store.thumbnail_file(profile_id), first)

            # A routine voice save must not erase thumbnail metadata.
            changed = store.upsert(VoiceProfileRequest(
                profile_id=profile_id, name="Illustrated renamed", source_type="none"
            ))
            self.assertEqual(changed["thumbnail_path"], str(first))
            self.assertEqual(VoiceProfileStore(store.path).thumbnail_file(profile_id), first)

            # Copy with content digest: replacing the image removes only old owned bytes.
            next_source = root / "Downloads" / "new.webp"
            next_source.write_bytes(b"RIFF" + (4).to_bytes(4, "little") + b"WEBP" + b"VP8 ")
            updated = store.set_thumbnail(profile_id, str(next_source))
            second = Path(updated["thumbnail_path"])
            self.assertNotEqual(first, second)
            self.assertFalse(first.exists())
            self.assertTrue(second.is_file())
            self.assertTrue(next_source.is_file())
            self.assertEqual(store.set_thumbnail(profile_id, str(next_source))["thumbnail_path"], str(second))

            cleared = store.clear_thumbnail(profile_id)
            self.assertIsNone(cleared["thumbnail_path"])
            self.assertFalse(second.exists())
            self.assertTrue(next_source.exists())
            with self.assertRaises(FileNotFoundError):
                store.thumbnail_file(profile_id)

    def test_thumbnail_validation_and_failed_write_preserve_previous_image(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = VoiceProfileStore(root / "voices" / "profiles.json")
            profile = store.upsert(VoiceProfileRequest(name="Photo", source_type="none"))
            p_id = profile["profile_id"]
            source = root / "portrait.png"
            source.write_bytes(b"\x89PNG\r\n\x1a\n" + b"example")
            original = store.set_thumbnail(p_id, str(source))
            index_before = store.path.read_bytes()

            bad = root / "bad.png"
            bad.write_bytes(b"<script>not a png</script>")
            with self.assertRaises(ValueError):
                store.set_thumbnail(p_id, str(bad))
            with self.assertRaises(ValueError):
                store.set_thumbnail(p_id, str(root / "missing.png"))
            with self.assertRaises(KeyError):
                store.set_thumbnail("unknown-id", str(source))
            self.assertEqual(store.path.read_bytes(), index_before)

            second = root / "alternate.jpg"
            second.write_bytes(b"\xff\xd8\xff" + b"alternate")
            with patch.object(store, "_write", side_effect=OSError("simulated disk error")):
                with self.assertRaises(OSError):
                    store.set_thumbnail(p_id, str(second))
            self.assertEqual(store.path.read_bytes(), index_before)
            self.assertTrue(Path(original["thumbnail_path"]).is_file())
            self.assertEqual(
                list((store.assets_root / p_id).glob(".thumbnail-staging-*")), []
            )
            self.assertEqual(
                [p.name for p in (store.assets_root / p_id).glob("thumbnail-*")],
                [Path(original["thumbnail_path"]).name],
            )

if __name__ == "__main__":
    unittest.main()
