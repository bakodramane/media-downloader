from __future__ import annotations

import os
import sys
from pathlib import Path

from backend.paths import get_app_dir, is_frozen

RUN_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
APP_REG_NAME = "StreamFetch"


def is_autostart_supported() -> bool:
    return os.name == "nt"


def get_autostart_command(port: int = 8765) -> str:
    if is_frozen():
        exe = Path(sys.executable).resolve()
        return f'"{exe}" --background --port {port}'

    py_exe = Path(sys.executable).resolve()
    pythonw = py_exe.with_name("pythonw.exe")
    runner = pythonw if pythonw.exists() else py_exe
    launcher = get_app_dir() / "launcher.py"
    return f'"{runner}" "{launcher}" --background --port {port}'


def is_autostart_enabled() -> bool:
    if not is_autostart_supported():
        return False
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_REG_PATH, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, APP_REG_NAME)
            return bool(str(val).strip())
    except FileNotFoundError:
        return False
    except OSError:
        return False


def set_autostart(enabled: bool, port: int = 8765) -> bool:
    if not is_autostart_supported():
        return False
    import winreg

    with winreg.CreateKeyEx(
        winreg.HKEY_CURRENT_USER,
        RUN_REG_PATH,
        0,
        winreg.KEY_SET_VALUE | winreg.KEY_READ,
    ) as key:
        if enabled:
            cmd = get_autostart_command(port=port)
            winreg.SetValueEx(key, APP_REG_NAME, 0, winreg.REG_SZ, cmd)
            return True
        try:
            winreg.DeleteValue(key, APP_REG_NAME)
        except FileNotFoundError:
            pass
        return False
