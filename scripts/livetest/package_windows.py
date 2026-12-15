"""Assemble an offline x64 Windows test kit from an existing portable runtime."""

import argparse
from hashlib import sha256
from pathlib import Path, PurePosixPath
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
START = "1-自动监控并启动.bat"
BATCH = r"""@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
if not exist "python\python.exe" goto missing
if not exist "scripts\livetest\trace_gui.py" goto missing
"python\python.exe" -I -X utf8 -B -u "scripts\livetest\monitor.py" --launch-source --no-prompt --wait-gateway
pause
exit /b
:missing
echo Please extract the complete ZIP before starting.
pause
exit /b 1
"""
GUIDE = r"""校园网守护  |  Windows x64 自动监控测试版

1. 右键 ZIP 选“全部解压缩”。保持解压目录结构，无需安装 Python。
2. 双击“1-自动监控并启动.bat”，再接入校园网。已接入也可以直接打开。
   检测到物理网卡有网关且识别到校园门户，程序会开始记录并打开守护窗口。
   若一直等待，确认已接入校园网后按回车可立即启动。等待时按 Ctrl+C 可退出。
3. 记录本次代理和 TUN 是否开启。在“高级”选中账号，点一次“测试登录”。
   首次用可点“添加账号”，在 GUI 里输入账号密码，“保存并验证”会登录并保存配置。
   仅检测网络不会登录。已在线时若缺少认证参数，请等下次需要认证再测。
   经共享路由器上网时切勿点“注销下线”。监控不会主动登录、注销或改系统网络设置。
4. 显示结果后关闭守护窗口，保留监控窗口直到提示已生成 ZIP。
   程序会尝试选中 CampusNet-实测结果-日期-时间.zip。也可按 Win+R 输入
   %USERPROFILE%\campusnet-livetest 查找。不要把本程序包当成结果。
   如果窗口意外关闭，保留时间文件夹里的记录即可。请勿公开网络信息。

测试入口使用随包的 Python 3.12、Tk 和新版程序，自动记录实际认证连接。
9-CampusNet-Guard.exe 仅为备用原版 GUI，不含此次增强监控。测试请用第一项。
如果 Windows 报错，请提供错误提示，截图前遮住账号。本次等待与结果定位改动尚待实机复测。
"""


def assemble(runtime: Path, original: Path, dest: Path) -> None:
    for path in (runtime, original):
        expected = Path(str(path) + ".sha256").read_text().split()[0]
        if sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError(f"Checksum mismatch: {path.name}")
    with ZipFile(runtime) as source, ZipFile(original) as backup, ZipFile(dest, "x", ZIP_DEFLATED) as out:
        out.writestr(START, BATCH.replace("\n", "\r\n").encode("ascii"))
        out.writestr("0-先看我.txt", GUIDE.replace("\n", "\r\n").encode("utf-8-sig"))
        out.writestr("9-CampusNet-Guard.exe", backup.read("CampusNet-Guard.exe"))
        out.writestr("9-免责声明.md", backup.read("9-免责声明.md"))
        for entry in source.infolist():
            path = PurePosixPath(entry.filename)
            if entry.is_dir() or path.is_absolute() or path.parts[1:2] != ("python",):
                continue
            if ".." in path.parts or "\\" in entry.filename or ":" in entry.filename:
                raise ValueError("Invalid runtime path")
            if path.suffix.lower() in {".pdb", ".pyc"} or any(
                part in {"__pycache__", "pip", "ensurepip", "test", "tests"} or part.startswith("pip-")
                for part in path.parts
            ):
                continue
            out.writestr("/".join(path.parts[1:]), source.read(entry))
        for path in sorted((ROOT / "src/cyber_lobster").glob("*.py")):
            out.write(path, path.relative_to(ROOT).as_posix())
        for name in ("monitor.py", "trace_gui.py"):
            out.write(HERE / name, "scripts/livetest/" + name)
    with ZipFile(dest) as check:
        required = {START, "python/python.exe", "python/python312.dll", "python/DLLs/_tkinter.pyd",
                    "python/tcl/tk8.6/tk.tcl", "python/tcl/tcl8.6/init.tcl", "python/Lib/tkinter/__init__.py",
                    "python/Lib/site-packages/requests/__init__.py", "python/Lib/site-packages/urllib3/__init__.py",
                    "src/cyber_lobster/gui.py", "src/cyber_lobster/portal_trace.py",
                    "scripts/livetest/monitor.py", "scripts/livetest/trace_gui.py"}
        missing = required.difference(check.namelist())
        if missing or check.testzip() is not None:
            raise ValueError(f"Invalid test kit: {missing}")
    digest = sha256(dest.read_bytes()).hexdigest()
    Path(str(dest) + ".sha256").write_text(f"{digest}  {dest.name}\n", encoding="ascii")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("runtime", type=Path, help="Existing Windows aging kit with python/ under its root")
    parser.add_argument("original", type=Path, help="Windows v2 kit with the original standalone GUI")
    parser.add_argument("dest", type=Path)
    args = parser.parse_args()
    assemble(args.runtime, args.original, args.dest)
