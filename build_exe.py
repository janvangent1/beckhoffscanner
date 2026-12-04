"""Build one Windows executable for EtherCAT check.

The result is dist/EtherCAT-check.exe. Settings and the address log stay
beside that file. Npcap and the TwinCAT router are not inside the executable.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path


def main() -> None:
    root = Path(__file__).resolve().parent
    static = root / "ethercat_check" / "static"
    subprocess.run(
        [
            sys.executable,
            "-m",
            "PyInstaller",
            "--noconfirm",
            "--clean",
            "--onefile",
            "--windowed",
            "--name",
            "EtherCAT-check",
            "--icon",
            str(static / "favicon.ico"),
            "--distpath",
            str(root / "dist"),
            "--workpath",
            str(root / "build"),
            "--specpath",
            str(root / "build"),
            "--add-data",
            f"{static}{';'}ethercat_check/static",
            "--collect-all",
            "pysoem",
            "--collect-all",
            "pyads",
            "--collect-submodules",
            "uvicorn",
            "--collect-submodules",
            "fastapi",
            "--hidden-import",
            "openpyxl",
            str(root / "launcher.py"),
        ],
        cwd=root,
        check=True,
    )


if __name__ == "__main__":
    main()
