"""守护重连判定和配置写入。"""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from cyber_lobster import cli, config


class TestWatchRecovery(TestCase):
    def _watch(self, probes):
        account = SimpleNamespace(user_id="u1", password="pw", service="DX")
        cfg = SimpleNamespace(get_current_account=lambda: account)
        sleeps = []

        def sleep(seconds):
            sleeps.append(seconds)
            if seconds == 99:  # 一轮结束
                raise KeyboardInterrupt

        with patch.object(cli, "load_config", return_value=cfg), \
             patch.object(cli, "check_connectivity", side_effect=probes), \
             patch.object(cli, "login_account", return_value=SimpleNamespace(success=True)), \
             patch.object(cli, "notify_win32") as notify, \
             patch.object(cli.time, "sleep", sleep):
            cli.cmd_watch(SimpleNamespace(interval=99, timeout=0.1))
        return notify

    def test_auth_success_while_still_offline_is_not_recovery(self):
        self._watch([False, False, False, False]).assert_not_called()

    def test_recovery_after_delayed_gateway_release(self):
        self._watch([False, False, True]).assert_called_once()


class TestAtomicSave(TestCase):
    def test_interrupted_save_keeps_previous_file(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            with patch.object(config, "CONFIG_PATH", path):
                self.assertTrue(config.save(config.GlobalConfig(current_user_id="old")))
                before = path.read_bytes()
                with patch.object(config.os, "replace", side_effect=OSError("disk full")):
                    self.assertFalse(config.save(config.GlobalConfig(current_user_id="new")))
            self.assertEqual(path.read_bytes(), before)
            self.assertEqual(os.listdir(tmp), ["config.json"])
