from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import numpy as np
import soundfile as sf

STUDIO_ROOT = Path(__file__).resolve().parents[1]
if str(STUDIO_ROOT) not in sys.path:
    sys.path.insert(0, str(STUDIO_ROOT))

from studio_backend.exporter import create_production_zip  # noqa: E402
from studio_backend.models import ProductionExportRequest  # noqa: E402


class ExporterTests(unittest.TestCase):
    def test_production_zip_contains_master_subtitles_and_timeline(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            audio_dir = root / "audio"
            export_dir = root / "exports"
            audio_dir.mkdir()
            sf.write(audio_dir / "one.wav", np.zeros(12_000), 24_000, subtype="PCM_16")
            sf.write(audio_dir / "two.wav", np.zeros(12_000), 48_000, subtype="PCM_16")

            request = ProductionExportRequest.model_validate(
                {
                    "project_name": "番組テスト",
                    "gap_ms": 250,
                    "segments": [
                        {
                            "id": "line-one",
                            "text": "最初の文章です。\n\n段落の続きです。",
                            "audio_file": "one.wav",
                        },
                        {
                            "id": "line-two",
                            "text": "次の文章です。",
                            "audio_file": "two.wav",
                        },
                    ],
                    "project": {"title": "番組テスト"},
                }
            )
            result = create_production_zip(
                request,
                audio_dir=audio_dir,
                export_dir=export_dir,
            )

            with zipfile.ZipFile(result) as archive:
                names = set(archive.namelist())
                self.assertIn("master.wav", names)
                self.assertIn("lines/001_line-one.wav", names)
                self.assertIn("lines/002_line-two.wav", names)
                self.assertIn("subtitles.srt", names)
                self.assertIn("subtitles.vtt", names)
                self.assertIn("timeline.csv", names)
                self.assertIn("ffconcat.txt", names)
                srt = archive.read("subtitles.srt").decode("utf-8-sig")
                self.assertIn("00:00:00,000 --> 00:00:00,500", srt)
                self.assertIn("00:00:00,750 --> 00:00:01,000", srt)
                self.assertIn("最初の文章です。\n段落の続きです。", srt)
                project = json.loads(archive.read("project.json"))
                self.assertEqual(project["title"], "番組テスト")
                master, sample_rate = sf.read(io.BytesIO(archive.read("master.wav")))
                self.assertEqual(sample_rate, 24_000)
                self.assertAlmostEqual(len(master) / sample_rate, 1.0, places=3)

    def test_failed_write_leaves_no_zip_and_immediate_retry_gets_its_own_archive(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            exports = root / "exports"
            sf.write(root / "one.wav", np.zeros(100), 24_000, subtype="PCM_16")
            request = ProductionExportRequest(
                project_name="番組テスト", segments=[{"id": "a", "text": "本文", "audio_file": "one.wav"}],
            )
            with patch.object(zipfile.ZipFile, "writestr", side_effect=OSError("disk error")):
                with self.assertRaisesRegex(OSError, "disk error"):
                    create_production_zip(request, audio_dir=root, export_dir=exports)
            self.assertEqual(list(exports.iterdir()), [])
            first = create_production_zip(request, audio_dir=root, export_dir=exports)
            second = create_production_zip(request, audio_dir=root, export_dir=exports)
            self.assertNotEqual(first, second)
            self.assertEqual(set(exports.iterdir()), {first, second})
            for path in (first, second):
                with zipfile.ZipFile(path) as archive:
                    self.assertIsNone(archive.testzip())

if __name__ == "__main__":
    unittest.main()
