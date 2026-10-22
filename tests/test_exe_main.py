"""Interactive EXE entry point behavior tests."""

import importlib
import io
import sys
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock
from unittest.mock import patch


def import_exe_main():
    sys.modules.pop("exe_main", None)
    fake_network_login = SimpleNamespace(
        PortalCredentials=object,
        login_with_session_retry=lambda *args, **kwargs: None,
        parse_login_response=lambda *args, **kwargs: {},
        DEFAULT_HOST="172.16.54.18",
    )
    with patch.dict(sys.modules, {"campusnet_guard.network_login": fake_network_login}):
        return importlib.import_module("exe_main")


class TestExeEntryPoint(TestCase):
    def test_no_args_opens_menu_instead_of_direct_watch(self):
        exe_main = import_exe_main()
        menu = Mock(return_value=23)
        watch = Mock(return_value=0)

        with patch.object(exe_main.sys, "argv", ["cyber-lobster-cli.exe"]):
            with patch.object(exe_main, "main", menu):
                with patch.object(exe_main, "run_watch_loop", watch):
                    code = exe_main.entry_point()

        self.assertEqual(code, 23)
        menu.assert_called_once_with()
        watch.assert_not_called()


class TestStdioEncoding(TestCase):
    def test_configure_stdio_does_not_crash_on_legacy_code_page(self):
        from campusnet_guard.logger import configure_stdio

        buffer = io.BytesIO()
        text = io.TextIOWrapper(buffer, encoding="cp1252", errors="strict")
        with patch.object(sys, "stdout", text), patch.object(sys, "stderr", text):
            configure_stdio()
            text.write("校园网")
            text.flush()
        self.assertIn(b"\\u", buffer.getvalue())
