"""Per-user Windows startup registration for the desktop companion."""

import subprocess
import sys
from pathlib import Path

import winreg

RUN_KEY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "RonlabDisplayCompanion"


def registry_path() -> str:
    """Return the absolute HKCU registry location used for autostart."""
    return rf"HKCU\{RUN_KEY_PATH}"


def build_autostart_command(
    script_path: str | Path | None = None,
    *,
    executable: str | Path | None = None,
    frozen: bool | None = None,
) -> str:
    """Build the quoted per-user startup command without touching the registry."""
    is_frozen = bool(getattr(sys, "frozen", False)) if frozen is None else frozen
    python_executable = Path(executable or sys.executable)

    if not is_frozen and python_executable.name.lower() == "python.exe":
        pythonw_executable = python_executable.with_name("pythonw.exe")
        if pythonw_executable.is_file():
            python_executable = pythonw_executable

    command = [str(python_executable)]
    if not is_frozen:
        script = (
            Path(script_path)
            if script_path is not None
            else Path(__file__).with_name("tray_app.py")
        )
        command.append(str(script.resolve()))
    return subprocess.list2cmdline(command)


def is_autostart_enabled() -> bool:
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            RUN_KEY_PATH,
            0,
            winreg.KEY_QUERY_VALUE,
        ) as key:
            winreg.QueryValueEx(key, VALUE_NAME)
            return True
    except FileNotFoundError:
        return False


def set_autostart(enabled: bool) -> None:
    if enabled:
        with winreg.CreateKeyEx(
            winreg.HKEY_CURRENT_USER,
            RUN_KEY_PATH,
            0,
            winreg.KEY_SET_VALUE,
        ) as key:
            winreg.SetValueEx(
                key,
                VALUE_NAME,
                0,
                winreg.REG_SZ,
                build_autostart_command(),
            )
        return

    try:
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            RUN_KEY_PATH,
            0,
            winreg.KEY_SET_VALUE,
        )
    except FileNotFoundError:
        return

    with key:
        try:
            winreg.DeleteValue(key, VALUE_NAME)
        except FileNotFoundError:
            pass
