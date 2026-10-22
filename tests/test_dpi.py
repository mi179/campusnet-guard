"""DPI 感知和窗口尺寸。不创建真实窗口。"""

import sys
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock, patch

import build
from campusnet_guard.dpi import enable_dpi_awareness, scaling_for_dpi
from campusnet_guard.gui import fitted_window, minimum_size, wheel_steps

ROOT = Path(__file__).resolve().parents[1]
_E_ACCESSDENIED = -2147024891


class TestScaling(TestCase):
    def test_96_and_144_dpi(self):
        self.assertAlmostEqual(scaling_for_dpi(96), 96 / 72)
        self.assertEqual(scaling_for_dpi(144), 2.0)
        self.assertEqual(scaling_for_dpi(0), 1.0)


class TestDpiAwareness(TestCase):
    def test_non_windows_is_skipped(self):
        with patch("campusnet_guard.dpi.sys.platform", "linux"):
            self.assertEqual(enable_dpi_awareness(), "skipped")

    def _windll(self, awareness):
        windll = MagicMock()
        windll.shcore.SetProcessDpiAwareness.side_effect = awareness
        windll.user32.SetProcessDPIAware.return_value = 1
        return windll

    def test_per_monitor_when_level_two_succeeds(self):
        windll = self._windll(lambda level: 0)
        with patch("campusnet_guard.dpi.sys.platform", "win32"), patch("ctypes.windll", windll, create=True):
            self.assertEqual(enable_dpi_awareness(), "per-monitor")
        windll.shcore.SetProcessDpiAwareness.assert_called_once_with(2)
        windll.user32.SetProcessDPIAware.assert_not_called()

    def test_access_denied_does_not_downgrade(self):
        calls = []

        def awareness(level):
            calls.append(level)
            return _E_ACCESSDENIED

        windll = self._windll(awareness)
        with patch("campusnet_guard.dpi.sys.platform", "win32"), patch("ctypes.windll", windll, create=True):
            self.assertEqual(enable_dpi_awareness(), "already")
        self.assertEqual(calls, [2])
        windll.user32.SetProcessDPIAware.assert_not_called()

    def test_oserror_falls_through_to_system(self):
        def awareness(level):
            if level == 2:
                raise OSError("missing")
            return 0

        windll = self._windll(awareness)
        with patch("campusnet_guard.dpi.sys.platform", "win32"), patch("ctypes.windll", windll, create=True):
            self.assertEqual(enable_dpi_awareness(), "system")

    def test_nonzero_then_legacy(self):
        windll = self._windll(lambda level: 1)
        with patch("campusnet_guard.dpi.sys.platform", "win32"), patch("ctypes.windll", windll, create=True):
            self.assertEqual(enable_dpi_awareness(), "legacy")
        self.assertEqual(
            [call.args[0] for call in windll.shcore.SetProcessDpiAwareness.call_args_list],
            [2, 1],
        )

    def test_missing_shcore_uses_user32(self):
        class Windll:
            user32 = SimpleNamespace(SetProcessDPIAware=lambda: 1)

            @property
            def shcore(self):
                raise OSError("no shcore")

        with patch("campusnet_guard.dpi.sys.platform", "win32"), patch("ctypes.windll", Windll(), create=True):
            self.assertEqual(enable_dpi_awareness(), "legacy")


class TestWindowFit(TestCase):
    def test_height_stays_within_85_percent(self):
        width, height = fitted_window(1366, 768)
        self.assertLessEqual(height, int(768 * 0.85))
        self.assertEqual(height, 652)
        self.assertEqual(width, 480)
        small_w, small_h = fitted_window(1280, 720)
        self.assertEqual(small_h, 612)
        self.assertLessEqual(small_h, int(720 * 0.85))
        self.assertEqual(small_w, 480)

    def test_minimum_never_exceeds_the_window(self):
        self.assertEqual(minimum_size(480, 612), (360, 420))
        self.assertEqual(minimum_size(300, 200), (300, 200))

    def test_wheel_steps(self):
        self.assertEqual(wheel_steps(120, "win32"), -1)
        self.assertEqual(wheel_steps(-120, "win32"), 1)
        self.assertEqual(wheel_steps(240, "win32"), -2)
        self.assertEqual(wheel_steps(1, "darwin"), -1)
        self.assertEqual(wheel_steps(-1, "darwin"), 1)
        self.assertEqual(wheel_steps(0, "linux"), 0)


class TestManifest(TestCase):
    def test_manifest_declares_per_monitor_v2(self):
        text = (ROOT / "assets" / "windows-dpi.manifest").read_text(encoding="utf-8")
        self.assertIn("true/PM", text)
        self.assertIn("PerMonitorV2", text)
        self.assertIn("Microsoft.Windows.Common-Controls", text)
        self.assertIn("{8e0f7a12-bfb3-4fe8-b9a5-48fd50a15a9a}", text)

    def test_manifest_is_windows_only(self):
        self.assertEqual(build.manifest_args("linux", ROOT), [])
        self.assertEqual(build.manifest_args("darwin", ROOT), [])
        args = build.manifest_args("win32", ROOT)
        self.assertEqual(args[0], "--manifest")
        self.assertTrue(args[1].endswith("windows-dpi.manifest"))
        if sys.platform != "win32":
            self.assertNotIn("--manifest", build._common_args())
