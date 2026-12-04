"""Run the tool with the Python environment stored in this folder."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from ethercat_check.settings import app_dir


def project_python() -> Path | None:
    if sys.platform == "win32":
        candidate = app_dir() / ".venv" / "Scripts" / "python.exe"
    else:
        candidate = app_dir() / ".venv" / "bin" / "python"
    if candidate.is_file():
        return candidate
    return None


def restart_with_project_python(script: Path) -> None:
    """Start the same script again with the project environment, then exit.

    The editor often launches the system Python. The direct-scan library is
    installed in the project environment, so the window follows that one.
    """
    if getattr(sys, "frozen", False):
        return
    python = project_python()
    if python is None:
        return
    if Path(sys.executable).resolve() == python.resolve():
        return
    completed = subprocess.run(
        [str(python), str(script.resolve()), *sys.argv[1:]],
        cwd=str(app_dir()),
    )
    raise SystemExit(completed.returncode)
