"""配置与密码迁移测试。"""

import json
import os
from tempfile import TemporaryDirectory
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from campusnet_guard import config
from campusnet_guard.config import AccountConfig, GlobalConfig
from campusnet_guard.credential_store import _local_key_protect, protect_password, unprotect_password


def fake_protect(user_id: str, password: str) -> dict[str, str]:
    return {
        "password_scheme": "test",
        "password_protected": f"{user_id}:{password}",
    }


def fake_unprotect(user_id: str, raw: dict) -> str:
    if raw.get("password"):
        return raw["password"]
    return raw["password_protected"].split(":", 1)[1]


class TestConfigPasswordStorage(TestCase):
    def test_upsert_account_does_not_keep_plaintext_password(self):
        cfg = GlobalConfig()
        with patch("campusnet_guard.config.protect_password", side_effect=fake_protect):
            cfg.upsert_account(AccountConfig(user_id="u1", password="secret"))

        raw = cfg.accounts["u1"]
        self.assertNotIn("password", raw)
        self.assertEqual(raw["password_scheme"], "test")
        self.assertEqual(raw["password_protected"], "u1:secret")

    def test_load_migrates_legacy_plaintext_password(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text(
                json.dumps({
                    "current_user_id": "u1",
                    "accounts": {
                        "u1": {
                            "password": "secret",
                            "service": "DX",
                            "host": "172.16.54.18",
                        }
                    },
                }),
                encoding="utf-8",
            )

            with patch.object(config, "CONFIG_PATH", path):
                with patch("campusnet_guard.config.protect_password", side_effect=fake_protect):
                    with patch("campusnet_guard.config.unprotect_password", side_effect=fake_unprotect):
                        cfg = config.load()
                        self.assertEqual(cfg.get_current_account().password, "secret")

            raw = json.loads(path.read_text(encoding="utf-8"))
            self.assertNotIn("password", raw["accounts"]["u1"])
            self.assertEqual(raw["accounts"]["u1"]["password_scheme"], "test")


class TestConfigPath(TestCase):
    def test_default_config_path_uses_appdata_on_windows(self):
        with TemporaryDirectory() as tmp:
            with patch.object(config, "CONFIG_PATH", None):
                with patch.object(config.sys, "platform", "win32"):
                    with patch.dict(os.environ, {"APPDATA": tmp}, clear=False):
                        path = config.default_config_path()

        self.assertEqual(path, Path(tmp) / "campusnet-guard" / "config.json")

    def test_set_config_path_writes_pointer_and_creates_config(self):
        with TemporaryDirectory() as appdata, TemporaryDirectory() as custom:
            target_dir = Path(custom) / "my-config"
            with patch.object(config, "CONFIG_PATH", None):
                with patch.object(config.sys, "platform", "win32"):
                    with patch.dict(os.environ, {"APPDATA": appdata}, clear=False):
                        target = config.set_config_path(target_dir, copy_existing=False)
                        resolved = Path(config.config_path())

                        self.assertEqual(target, target_dir / "config.json")
                        self.assertEqual(resolved, target)
                        self.assertTrue(target.is_file())
                        self.assertEqual(
                            (Path(appdata) / "campusnet-guard" / "config-location.txt").read_text(encoding="utf-8"),
                            str(target),
                        )

    def test_legacy_directory_and_key_are_migrated(self):
        with TemporaryDirectory() as home:
            home_path = Path(home)
            xdg = home_path / "xdg"
            old = xdg / "cyber-lobster"
            old.mkdir(parents=True)
            key = b"\x22" * 32
            (home_path / ".cyber_lobster_key").write_text(
                __import__("base64").b64encode(key).decode("ascii"),
                encoding="ascii",
            )
            env = {
                "HOME": home,
                "XDG_CONFIG_HOME": str(xdg),
                "CAMPUSNET_GUARD_CONFIG": "",
                "CYBER_LOBSTER_CONFIG": "",
            }
            with patch.dict(os.environ, env, clear=False):
                token = _local_key_protect(b"secret", b"cyber-lobster:u1")
                (old / "config.json").write_text(json.dumps({
                    "current_user_id": "u1",
                    "accounts": {
                        "u1": {
                            "password_scheme": "local-key-v1",
                            "password_protected": token,
                            "service": "DX",
                            "host": "172.16.54.18",
                        }
                    },
                }), encoding="utf-8")
                with patch.object(config, "CONFIG_PATH", None):
                    loaded = config.load()
                    account = loaded.get_current_account()
                    self.assertIsNotNone(account)
                    self.assertEqual(account.password, "secret")
                new_file = xdg / "campusnet-guard" / "config.json"
                self.assertTrue(new_file.is_file())
                self.assertTrue((xdg / "campusnet-guard" / "key").is_file())
                saved = json.loads(new_file.read_text(encoding="utf-8"))
                self.assertEqual(unprotect_password("u1", saved["accounts"]["u1"]), "secret")
                self.assertTrue(protect_password("u1", "secret")["password_scheme"])
