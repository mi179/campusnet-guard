"""系统浅色/深色的判断。不打开窗口，也不去读这台机器的真实设置。"""

from unittest import TestCase

from campusnet_guard.theme import (
    appearance_from_linux,
    appearance_from_macos,
    appearance_from_windows,
    palette_for,
)


class TestAppearance(TestCase):
    def test_windows_registry_value(self):
        self.assertEqual(appearance_from_windows(0), "dark")
        self.assertEqual(appearance_from_windows(1), "light")
        self.assertEqual(appearance_from_windows(None), "light")

    def test_macos_interface_style(self):
        self.assertEqual(appearance_from_macos("Dark"), "dark")
        self.assertEqual(appearance_from_macos(""), "light")

    def test_linux_desktop_settings(self):
        self.assertEqual(appearance_from_linux(color_scheme="prefer-dark"), "dark")
        self.assertEqual(appearance_from_linux(gtk_theme="Yaru-dark"), "dark")
        self.assertEqual(appearance_from_linux(kde_scheme="BreezeDark"), "dark")
        self.assertEqual(
            appearance_from_linux(color_scheme="default", gtk_theme="Adwaita", kde_scheme="Breeze"),
            "light",
        )
        self.assertEqual(appearance_from_linux(color_scheme="'prefer-dark'"), "dark")

    def test_unknown_name_stays_on_the_light_palette(self):
        self.assertEqual(palette_for("light").name, "light")
        self.assertEqual(palette_for("dark").bg, palette_for("DARK").bg)
        self.assertEqual(palette_for(None).name, "light")
        self.assertEqual(palette_for("dark").tone("online"), palette_for("dark").online)
