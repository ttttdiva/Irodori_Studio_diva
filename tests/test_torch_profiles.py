"""Tests for platform torch backend profiles."""

from __future__ import annotations

import sys
import unittest

from studio_backend.torch_profiles import supported_torch_backends, validate_torch_backend_profile


class TorchProfileTests(unittest.TestCase):
    def test_windows_limits_profiles(self) -> None:
        if sys.platform != "win32":
            self.skipTest("Windows-only test")
        self.assertEqual(supported_torch_backends(), ["cpu", "cu128"])
        with self.assertRaises(ValueError):
            validate_torch_backend_profile("rocm")


if __name__ == "__main__":
    unittest.main()
