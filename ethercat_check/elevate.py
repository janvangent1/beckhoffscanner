"""Ask Windows to run one command as administrator.

The password is entered in the Windows prompt. It is not passed on the command
line and this module never reads it.
"""

from __future__ import annotations

import ctypes
import subprocess
import sys
from ctypes import wintypes
from pathlib import Path

_SEE_MASK_NOCLOSEPROCESS = 0x00000040
_SW_SHOWNORMAL = 1
_ERROR_CANCELLED = 1223
_INFINITE = 0xFFFFFFFF


class _ShellExecuteInfo(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("fMask", wintypes.ULONG),
        ("hwnd", wintypes.HWND),
        ("lpVerb", wintypes.LPCWSTR),
        ("lpFile", wintypes.LPCWSTR),
        ("lpParameters", wintypes.LPCWSTR),
        ("lpDirectory", wintypes.LPCWSTR),
        ("nShow", ctypes.c_int),
        ("hInstApp", wintypes.HINSTANCE),
        ("lpIDList", ctypes.c_void_p),
        ("lpClass", wintypes.LPCWSTR),
        ("hkeyClass", wintypes.HKEY),
        ("dwHotKey", wintypes.DWORD),
        ("hIconOrMonitor", wintypes.HANDLE),
        ("hProcess", wintypes.HANDLE),
    ]


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except OSError:
        return False


def command_line(args: list[str]) -> str:
    return subprocess.list2cmdline(args)


def run_elevated(parameters: str, directory: Path) -> tuple[str, int | None]:
    """Show the Windows administrator prompt and start this Python with parameters.

    Returns ("started", process handle) or ("cancelled", None). The caller
    closes the handle, either by waiting or by close_handle.
    """
    return _shell_execute("runas", sys.executable, parameters, directory)


def open_program(path: Path, parameters: str = "") -> tuple[str, int | None]:
    """Start a program. Windows asks for an administrator when the program requires it."""
    return _shell_execute("open", str(path), parameters, path.parent)


def _shell_execute(verb: str, file: str, parameters: str, directory: Path) -> tuple[str, int | None]:
    info = _ShellExecuteInfo()
    info.cbSize = ctypes.sizeof(info)
    info.fMask = _SEE_MASK_NOCLOSEPROCESS
    info.lpVerb = verb
    info.lpFile = file
    info.lpParameters = parameters or None
    info.lpDirectory = str(directory)
    info.nShow = _SW_SHOWNORMAL
    shell32 = ctypes.windll.shell32
    shell32.ShellExecuteExW.argtypes = [ctypes.POINTER(_ShellExecuteInfo)]
    shell32.ShellExecuteExW.restype = wintypes.BOOL
    if not shell32.ShellExecuteExW(ctypes.byref(info)):
        error = ctypes.GetLastError()
        if error == _ERROR_CANCELLED:
            return "cancelled", None
        raise OSError(f"Windows could not start {Path(file).name} (error {error}).")
    handle = int(info.hProcess) if info.hProcess else None
    return "started", handle


def wait_handle(handle: int) -> int:
    kernel = ctypes.windll.kernel32
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel.GetExitCodeProcess.restype = wintypes.BOOL
    raw = wintypes.HANDLE(handle)
    kernel.WaitForSingleObject(raw, _INFINITE)
    code = wintypes.DWORD()
    kernel.GetExitCodeProcess(raw, ctypes.byref(code))
    close_handle(handle)
    return int(code.value)


def close_handle(handle: int) -> None:
    kernel = ctypes.windll.kernel32
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    kernel.CloseHandle(wintypes.HANDLE(handle))
