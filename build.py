"""Build the portable Windows folder from a prepared virtual environment."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import comtypes.client
from PySide6.QtWidgets import QApplication

from windfall.art import logo

if __name__ == "__main__":
    os.chdir(Path(__file__).parent)
    subprocess.run([sys.executable, "-m", "pytest", "-q"], check=True)
    comtypes.client.GetModule("UIAutomationCore.dll")
    app = QApplication([])
    if not logo().pixmap(128, 128).save("Windfall.ico"):
        raise RuntimeError("Could not save icon.")
    subprocess.run(
        [
            sys.executable,
            "-m",
            "PyInstaller",
            "--noconfirm",
            "--windowed",
            "--onedir",
            "--name",
            "Windfall",
            "--icon",
            "Windfall.ico",
            "--collect-submodules",
            "comtypes.gen",
            "--collect-binaries",
            "uiautomation",
            "--add-data",
            "windfall/freefall/LICENSE;windfall/freefall",
            "--exclude-module",
            "PySide6.QtQml",
            "--exclude-module",
            "PySide6.QtQuick",
            "--log-level",
            "WARN",
            "start.py",
        ],
        check=True,
    )
    shutil.copyfile("README.md", "dist/Windfall/README.md")
    print(Path("dist/Windfall/Windfall.exe").resolve())
